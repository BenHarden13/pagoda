#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the 30-question recall sample across several Dify retrieval configs.

The API key is read from the DIFY_API_KEY environment variable and is never
written to disk. Responses are saved under recall_results/param_experiments/.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
INPUT = BASE_DIR / "benchmark_sample_dify_5per.csv"
OUTPUT_DIR = BASE_DIR / "recall_results" / "param_experiments"
DIFY_URL = (
    "https://dify.diep-dify.tencent-test.pagoda.com.cn/v1/datasets/"
    "0687506f-9995-4b24-8429-f79d88683af3/retrieve"
)


def build_payload(question: str, cfg: dict[str, Any]) -> dict[str, Any]:
    retrieval: dict[str, Any] = {
        "search_method": cfg["search_method"],
        "reranking_enable": cfg["reranking_enable"],
        "top_k": cfg["top_k"],
        "score_threshold_enabled": False,
        "score_threshold": 0.0,
    }
    if cfg.get("reranking_enable"):
        retrieval["reranking_mode"] = "weighted_score"
        if cfg["search_method"] == "hybrid_search":
            retrieval["weights"] = {
                "semantic_weight": cfg.get("semantic_weight", 0.7),
                "keyword_weight": cfg.get("keyword_weight", 0.3),
            }
    return {"query": question, "retrieval_model": retrieval}


CONFIGS: dict[str, dict[str, Any]] = {
    "base": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 10,
        "semantic_weight": 0.7,
        "keyword_weight": 0.3,
    },
    "top5": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 5,
        "semantic_weight": 0.7,
        "keyword_weight": 0.3,
    },
    "top15": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 15,
        "semantic_weight": 0.7,
        "keyword_weight": 0.3,
    },
    "top20": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 20,
        "semantic_weight": 0.7,
        "keyword_weight": 0.3,
    },
    "w50": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 10,
        "semantic_weight": 0.5,
        "keyword_weight": 0.5,
    },
    "w30": {
        "search_method": "hybrid_search",
        "reranking_enable": True,
        "top_k": 10,
        "semantic_weight": 0.3,
        "keyword_weight": 0.7,
    },
    "no_rerank": {
        "search_method": "hybrid_search",
        "reranking_enable": False,
        "top_k": 10,
    },
    "semantic": {
        "search_method": "semantic_search",
        "reranking_enable": False,
        "top_k": 10,
    },
    "fulltext": {
        "search_method": "full_text_search",
        "reranking_enable": False,
        "top_k": 10,
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configs", nargs="*", default=sorted(CONFIGS))
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--generate-only",
        action="store_true",
        help="Only write payload JSON files, do not call the Dify API.",
    )
    parser.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Read the Dify API key from this local file instead of DIFY_API_KEY.",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Pass the Dify API key directly for a one-off local run.",
    )
    args = parser.parse_args()

    with INPUT.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    questions = {
        str(row.get("benchmark_index") or "").strip(): (row.get("question") or "").strip()
        for row in rows
        if row.get("benchmark_index", "").strip()
    }

    tasks: list[tuple[str, str, Path, Path]] = []
    for config_id in args.configs:
        if config_id not in CONFIGS:
            print(f"unknown config: {config_id}", file=sys.stderr)
            return 2
        for index in sorted(questions):
            payload_path = OUTPUT_DIR / config_id / "payloads" / f"q{index}.json"
            response_path = OUTPUT_DIR / config_id / "responses" / f"q{index}.json"
            payload_path.parent.mkdir(parents=True, exist_ok=True)
            response_path.parent.mkdir(parents=True, exist_ok=True)
            payload = build_payload(questions[index], CONFIGS[config_id])
            payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            if response_path.exists() and not args.overwrite:
                continue
            tasks.append((config_id, index, payload_path, response_path))

    if args.generate_only:
        print(f"generated payloads={sum(len(questions) for _ in args.configs)} configs={len(args.configs)}")
        print(f"output={OUTPUT_DIR}")
        return 0

    api_key = os.getenv("DIFY_API_KEY", "").strip()
    if not api_key and args.api_key is not None:
        api_key = args.api_key.strip()
    if not api_key and args.api_key_file is not None:
        api_key = args.api_key_file.read_text(encoding="utf-8").strip()
    if not api_key:
        print("DIFY_API_KEY is not set", file=sys.stderr)
        return 2

    if not tasks:
        print("all responses already exist; pass --overwrite to rerun")
        return 0

    print(f"tasks={len(tasks)} configs={len(args.configs)} workers={args.max_workers}")

    def run(task: tuple[str, str, Path, Path]) -> tuple[str, str, str]:
        config_id, index, payload_path, response_path = task
        command = [
            "curl.exe",
            "-sS",
            "-X",
            "POST",
            DIFY_URL,
            "-H",
            f"Authorization: Bearer {api_key}",
            "-H",
            "Content-Type: application/json",
            "-d",
            f"@{payload_path}",
            "-o",
            str(response_path),
            "-w",
            "%{http_code}",
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            code = result.stdout.strip() or str(result.returncode)
            if code == "200":
                return config_id, index, "ok"
            return config_id, index, f"http={code} {result.stderr[:200]}"
        except Exception as exc:
            return config_id, index, f"error={exc}"

    failures: list[tuple[str, str, str]] = []
    done = 0
    with ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        futures = [pool.submit(run, task) for task in tasks]
        for future in as_completed(futures):
            config_id, index, status = future.result()
            done += 1
            if status != "ok":
                failures.append((config_id, index, status))
            if done % 30 == 0 or done == len(tasks):
                print(f"progress={done}/{len(tasks)} failures={len(failures)}")

    print(f"done={done} failures={len(failures)}")
    for config_id, index, status in failures[:40]:
        print(f"  {config_id} q{index}: {status}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
