"""
SoftRouter: 三层软路由原型

1. 规则层：config.yaml 中除 `.*` 兜底外的高置信正则
2. KNN 层：embedding 相似度匹配 knn_examples，返回置信度
3. LLM 层：置信度低时调用 deepseek-v4-flash 做轻量分类
"""
import json
import os
import re
import time
import urllib.request
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"
ENV_PATH = ROOT / "lightrag-server" / ".env"

KNN_THRESHOLD = 0.55
LLM_TIMEOUT = 30


def _read_env():
    env = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


class SoftRouter:
    def __init__(self, config_path: str = str(CONFIG_PATH)):
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)
        self.presets = self.config["presets"]
        self.knn_examples = self.config.get("knn_examples", {})

        rules = [r for r in self.config.get("rules", []) if r["pattern"] != ".*"]
        self.rules = rules
        self._compiled = [(re.compile(r["pattern"]), r["preset"]) for r in rules]

        env = _read_env()
        self.api_base = env.get("LLM_BINDING_HOST", "https://llm-gateway.pagoda.com.cn/v1")
        self.api_key = env.get("LLM_BINDING_API_KEY", "")
        self.embedding_api_key = env.get("EMBEDDING_BINDING_API_KEY", self.api_key)
        self.llm_model = "deepseek-v4-flash"
        self.embedding_model = env.get("EMBEDDING_MODEL", "qwen3-embedding:latest")
        self._example_embeddings = None
        self._example_labels = None

    # ---------------- 规则层 ----------------
    def rule_classify(self, question: str):
        for pattern, preset in self._compiled:
            if pattern.search(question):
                return preset
        return None

    # ---------------- embedding / KNN 层 ----------------
    def _embed(self, texts):
        out = []
        batch = 8
        for i in range(0, len(texts), batch):
            chunk = texts[i:i+batch]
            for attempt in range(4):
                try:
                    payload = {"model": self.embedding_model, "input": chunk}
                    req = urllib.request.Request(
                        f"{self.api_base}/embeddings",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.embedding_api_key}"},
                    )
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    vecs = sorted(data["data"], key=lambda x: x["index"])
                    out.extend([v["embedding"] for v in vecs])
                    break
                except Exception as e:
                    if attempt == 3:
                        raise
                    time.sleep(2 + attempt * 2)
        return np.array(out, dtype=np.float32)

    def _init_knn(self):
        if self._example_embeddings is not None:
            return
        labels, texts = [], []
        for preset, examples in self.knn_examples.items():
            for text in examples:
                labels.append(preset)
                texts.append(text)
        if texts:
            self._example_embeddings = self._embed(texts)
            self._example_labels = labels

    def knn_classify(self, question: str):
        self._init_knn()
        if self._example_embeddings is None:
            return None, 0.0
        q = self._embed([question])[0]
        sims = np.dot(self._example_embeddings, q) / (
            np.linalg.norm(self._example_embeddings, axis=1) * np.linalg.norm(q) + 1e-9
        )
        top_k = min(5, len(sims))
        top_idx = np.argsort(sims)[-top_k:]
        scores = {"fast": 0.0, "standard": 0.0, "deep": 0.0}
        for i in top_idx:
            scores[self._example_labels[i]] += float(sims[i])
        best = max(scores, key=scores.get)
        confidence = float(np.mean([sims[i] for i in top_idx]))
        return best, confidence

    # ---------------- LLM 层 ----------------
    def llm_classify(self, question: str):
        prompt = (
            "你是企业级 RAG 查询路由器。请把用户问题分为三档之一：\n"
            "- fast：概念定义、简单事实、判断知识库有没有某项内容。\n"
            "- standard：跨段对比、分点总结、结构化输出（表格/PPT/选址标准）。\n"
            "- deep：推理推导、行业定制分析、方案设计、排名。\n\n"
            "示例：\n"
            "『什么是连锁』 -> fast\n"
            "『书中对区块链有哪些论述』 -> fast\n"
            "『直营和加盟有什么区别』 -> fast\n"
            "『总结加盟模式的特点和场景』 -> standard\n"
            "『分析渐进镜行业十定』 -> deep\n\n"
            "注意：「书中对……有哪些……」「是否包含……内容」这类查有无的问题，一律输出 fast，不要展开。\n只输出一个词：fast 或 standard 或 deep。\n"
            f"问题：{question}\n"
        )
        payload = {
            "model": self.llm_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 50,
            "temperature": 0,
        }
        req = urllib.request.Request(
            f"{self.api_base}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.embedding_api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        msg = data["choices"][0]["message"]
        text = ((msg.get("content") or "") + " " + (msg.get("reasoning_content") or "")).strip().lower()
        for level in ("fast", "standard", "deep"):
            if level in text:
                return level
        return "standard"

    # ---------------- 主入口 ----------------
    def classify(self, question: str):
        level = self.rule_classify(question)
        if level:
            return level, "rule", 1.0, ""

        level, confidence = self.knn_classify(question)
        if level is not None and confidence >= KNN_THRESHOLD:
            return level, "knn", round(float(confidence), 3), ""

        try:
            level = self.llm_classify(question)
            return level, "llm", 0.5, ""
        except Exception:
            return "standard", "fallback", 0.0, "llm_failed"

    def route(self, question: str):
        level, source, confidence, reason = self.classify(question)
        params = dict(self.presets.get(level, self.presets.get("standard", {})))
        params["_route"] = level
        params["_route_source"] = source
        params["_route_confidence"] = confidence
        params["_route_reason"] = reason
        return params


if __name__ == "__main__":
    import sys
    router = SoftRouter()
    questions = [
        "中国连锁业经历了哪几个发展阶段？各阶段的时间范围和核心特征是什么？",
        "总结《万店赢利连锁之道》中逸马非凡模型的完整框架和内在逻辑。",
        "餐饮连锁、美业连锁、零售连锁，这三个行业的单店盈利模型的关键要素分别是什么？",
        "长沙的美妆闪电仓选址推荐并进行排名",
        "什么是连锁",
    ]
    for q in questions:
        level, source, conf, reason = router.classify(q)
        print(f"[{level:8}] src={source:7} conf={conf:.3f} | {q[:45]}")
