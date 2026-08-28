"""
Query Router Engine — reads config.yaml, routes questions to optimal params.

Architecture:
  1. Pattern rules (config.yaml → rules) — language-structure-based, 0ms
  2. KNN fallback (config.yaml → knn_examples) — embedding similarity, ~200ms
  3. Safe default — if both fail, route to "standard"

The ONLY file you maintain is config.yaml. This file you never touch.

Usage:
    from query_router.router import QueryRouter

    router = QueryRouter("path/to/config.yaml")
    params = router.route("连锁企业的发展分为几个阶段")
    # params is a dict ready for LightRAG /query endpoint
"""

import os
import re
import yaml
import numpy as np
from typing import Literal


class QueryRouter:
    """Load routing rules from YAML config, route questions to optimal params."""

    def __init__(self, config_path: str):
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)

        self.presets: dict = self.config["presets"]
        self.rules: list[dict] = self.config["rules"]
        self.knn_examples: dict[str, list[str]] = self.config.get("knn_examples", {})

        # Compile regex patterns
        self._compiled = [
            (re.compile(r["pattern"]), r["preset"]) for r in self.rules
        ]

        # KNN state (lazy init)
        self._example_embeddings: np.ndarray | None = None
        self._example_labels: list[str] | None = None
        self._embed_fn = None

        print(f"QueryRouter loaded: {len(self.rules)} rules, "
              f"{sum(len(v) for v in self.knn_examples.values())} KNN examples")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def classify(self, question: str) -> str:
        """
        Classify a question into one of the preset levels.
        Returns: "fast" | "standard" | "deep"
        """
        # Layer 1: Pattern rules (fast, deterministic)
        for pattern, preset in self._compiled:
            if pattern.search(question):
                return preset

        # Layer 2: KNN (for unclassified questions — rare)
        if self.knn_examples and any(self.knn_examples.values()):
            return self._knn_classify(question)

        # Layer 3: Default
        return "fast"

    def route(self, question: str) -> dict:
        """
        Route a question and return the full LightRAG query params dict.
        Ready to merge into /query POST body.
        """
        level = self.classify(question)
        params = dict(self.presets[level])
        params["_route"] = level
        return params

    def explain(self, question: str) -> dict:
        """
        Return routing decision with explanation.
        Useful for debugging and observability.
        """
        # Check which rule matched
        matched_rule = None
        for i, (pattern, preset) in enumerate(self._compiled):
            if pattern.search(question):
                matched_rule = {
                    "index": i,
                    "pattern": self.rules[i]["pattern"],
                    "preset": preset,
                    "note": self.rules[i].get("note", ""),
                }
                break

        level = matched_rule["preset"] if matched_rule else self.classify(question)

        return {
            "question": question,
            "level": level,
            "method": "rule" if matched_rule else "knn",
            "matched_rule": matched_rule,
            "params": dict(self.presets[level]),
        }

    def reload(self):
        """Reload config without restarting."""
        self.__init__(self.config.get("_config_path", ""))

    # ------------------------------------------------------------------
    # KNN internals
    # ------------------------------------------------------------------

    def _get_embed_fn(self):
        if self._embed_fn is None:
            from dotenv import load_dotenv
            load_dotenv(dotenv_path=r"D:\百果园\lightrag-server\.env", override=False)
            from openai import OpenAI
            client = OpenAI(
                base_url=os.getenv("EMBEDDING_BINDING_HOST"),
                api_key=os.getenv("EMBEDDING_BINDING_API_KEY"),
            )
            model = os.getenv("EMBEDDING_MODEL", "qwen3-embedding:latest")
            dim = int(os.getenv("EMBEDDING_DIM", "1024"))

            def _embed(texts):
                resp = client.embeddings.create(
                    model=model, input=texts, dimensions=dim
                )
                return np.array([d.embedding for d in resp.data], dtype=np.float32)

            self._embed_fn = _embed
        return self._embed_fn

    def _init_knn(self):
        if self._example_embeddings is not None:
            return
        embed_fn = self._get_embed_fn()
        labels, texts = [], []
        for preset, examples in self.knn_examples.items():
            for text in examples:
                labels.append(preset)
                texts.append(text)
        if texts:
            self._example_embeddings = embed_fn(texts)
            self._example_labels = labels

    def _knn_classify(self, question: str) -> str:
        self._init_knn()
        if self._example_embeddings is None:
            return "fast"

        embed_fn = self._get_embed_fn()
        q_emb = embed_fn([question])[0]

        norms = np.linalg.norm(self._example_embeddings, axis=1)
        norms[norms == 0] = 1e-10
        sims = np.dot(self._example_embeddings, q_emb) / (
            norms * np.linalg.norm(q_emb)
        )

        top_k = min(5, len(self._example_labels))
        top_indices = np.argsort(sims)[-top_k:]

        scores = {"fast": 0.0, "standard": 0.0, "deep": 0.0}
        for i in top_indices:
            label = self._example_labels[i]
            scores[label] += float(sims[i])

        best = max(scores, key=scores.get)
        return best


# ------------------------------------------------------------------
# Convenience: singleton for the default config
# ------------------------------------------------------------------

_default_router: QueryRouter | None = None


def get_router(config_path: str | None = None) -> QueryRouter:
    global _default_router
    if _default_router is None:
        if config_path is None:
            config_path = os.path.join(os.path.dirname(__file__), "config.yaml")
        _default_router = QueryRouter(config_path)
    return _default_router


def route_query(question: str) -> dict:
    """One-liner: route a question and return LightRAG query params."""
    return get_router().route(question)


# ------------------------------------------------------------------
# Self-test
# ------------------------------------------------------------------
if __name__ == "__main__":
    import json, sys, time

    router = QueryRouter(os.path.join(os.path.dirname(__file__), "config.yaml"))

    bench_path = sys.argv[1] if len(sys.argv) > 1 else None

    if bench_path:
        with open(bench_path, "r", encoding="utf-8") as f:
            questions = json.load(f)

        t0 = time.time()
        stats = {"fast": 0, "standard": 0, "deep": 0}
        mismatches = []

        for q in questions:
            result = router.classify(q["question"])
            stats[result] = stats.get(result, 0) + 1
            cat = q["category"]

            # Expected mapping: 原文查询/问题改写/不存在答案 → fast
            #                   阶段总结 → standard
            #                   推理答案/错误假设 → deep
            expected_map = {
                "原文查询": "fast", "问题改写": "fast", "不存在答案": "fast",
                "阶段总结": "standard",
                "推理答案": "deep", "错误假设": "deep",
            }
            expected = expected_map.get(cat, "fast")
            if result != expected:
                mismatches.append(
                    f'  [{cat:8s}] expected={expected:8s} got={result:8s} | {q["question"][:60]}'
                )

        t = time.time() - t0
        print(f"QueryRouter ({t:.1f}s, {len(questions)}题):")
        print(f"  fast={stats.get('fast',0)}, standard={stats.get('standard',0)}, "
              f"deep={stats.get('deep',0)}")
        print()
        if mismatches:
            print(f"差异 ({len(mismatches)}):")
            for m in mismatches:
                print(m)
        else:
            print("全部符合预期")
    else:
        tests = [
            ("连锁企业的发展分为几个阶段", "fast"),
            ("总结逸马非凡模型的完整框架", "standard"),
            ("推导连锁企业盈利模式演进的规律", "deep"),
            ("直营和特许加盟有什么区别", "fast"),
            ("书中认为速度为第一优先级对吗", "deep"),
            ("概括标准化与数字化关系的核心论述", "standard"),
        ]
        ok = 0
        for q, expected in tests:
            result = router.classify(q)
            match = result == expected
            if match: ok += 1
            print(f'  {"OK" if match else "XX"} [{result:8s}] {q[:55]}')
        print(f"\n{ok}/{len(tests)}")

        # Show explain for one question
        exp = router.explain("推导连锁企业人才复制的底层原理")
        print(f"\nExplain example:")
        print(f"  level={exp['level']}, method={exp['method']}")
        if exp["matched_rule"]:
            print(f"  rule: /{exp['matched_rule']['pattern']}/ → {exp['matched_rule']['preset']}")
            print(f"  note: {exp['matched_rule']['note']}")
