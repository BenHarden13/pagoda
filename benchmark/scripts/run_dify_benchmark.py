#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run a benchmark CSV against a published Dify app API.

Supports Dify Chat App and Workflow App endpoints:

  chat     -> POST /v1/chat-messages
  workflow -> POST /v1/workflows/run

Required environment variables:

  DIFY_BASE_URL  e.g. http://127.0.0.1/v1
  DIFY_API_KEY   e.g. app-xxxxxxxx

Optional environment variables:

  DIFY_MODE          chat | workflow
  DIFY_QUERY_KEY     workflow input key that receives the question
  DIFY_CONCURRENCY   number of parallel requests
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = BASE_DIR / "benchmark_sample_dify_5per.csv"
DEFAULT_OUTPUT_DIR = BASE_DIR / "dify_results"
MAX_RETRIES = 3


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_payload(mode: str, query_key: str, question: str, inputs: dict[str, Any]) -> dict[str, Any]:
    if mode == "workflow":
        workflow_inputs = dict(inputs)
        workflow_inputs[query_key] = question
        return {
            "inputs": workflow_inputs,
            "response_mode": "blocking",
            "user": "benchmark",
        }
    return {
        "inputs": inputs,
        "query": question,
        "response_mode": "blocking",
        "user": "benchmark",
        "auto_generate_name": False,
    }


def endpoint(base_url: str, mode: str) -> str:
    path = "/workflows/run" if mode == "workflow" else "/chat-messages"
    return f"{base_url.rstrip('/')}{path}"


def _request_json(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8")
    except Exception:
        body = str(exc)
    return f"HTTP {exc.code}: {body[:800]}"


def ask_dify(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
    start = time.time()
    last_error = ""
    attempts = 0
    for attempt in range(1, MAX_RETRIES + 1):
        attempts = attempt
        try:
            response = _request_json(url, payload, api_key, timeout)
            return {
                "status": "ok",
                "response": response,
                "error": "",
                "elapsed": time.time() - start,
                "attempts": attempts,
            }
        except urllib.error.HTTPError as exc:
            last_error = _http_error_text(exc)
            if exc.code < 500 and exc.code not in {408, 429}:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        if attempt < MAX_RETRIES:
            time.sleep(1.5 * attempt)
    return {
        "status": "error",
        "response": None,
        "error": last_error,
        "elapsed": time.time() - start,
        "attempts": attempts,
    }


def _find_value(value: Any, key: str, depth: int = 0) -> Any:
    if depth > 6:
        return None
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for child in value.values():
            found = _find_value(child, key, depth + 1)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_value(child, key, depth + 1)
            if found is not None:
                return found
    return None


def extract_answer(response: dict[str, Any]) -> str:
    for key in ("answer", "text", "content", "result"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    data = response.get("data")
    if isinstance(data, dict):
        for key in ("answer", "text", "content", "result"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        outputs = data.get("outputs")
        if isinstance(outputs, dict):
            for key in ("answer", "text", "content", "result", "output"):
                value = outputs.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def extract_ids(response: dict[str, Any]) -> dict[str, str]:
    containers = [response]
    data = response.get("data")
    if isinstance(data, dict):
        containers.append(data)
    ids: dict[str, str] = {}
    for container in containers:
        for key in ("conversation_id", "message_id", "task_id", "workflow_run_id"):
            value = container.get(key)
            if isinstance(value, str) and value.strip() and key not in ids:
                ids[key] = value.strip()
    return ids


def extract_retriever_resources(response: dict[str, Any]) -> list[Any]:
    value = _find_value(response, "retriever_resources")
    if isinstance(value, list):
        return value
    return []


def run_one(row: dict[str, str], cfg: dict[str, Any]) -> dict[str, Any]:
    question = (row.get("question") or "").strip()
    payload = build_payload(cfg["mode"], cfg["query_key"], question, cfg["inputs"])
    result = ask_dify(cfg["url"], payload, cfg["api_key"], cfg["timeout"])
    response = result.get("response") or {}
    ids = extract_ids(response) if response else {}
    resources = extract_retriever_resources(response) if response else []
    return {
        "benchmark_index": (row.get("benchmark_index") or "").strip(),
        "category": (row.get("category") or "").strip(),
        "question": question,
        "gold_answer": (row.get("answer") or "").strip(),
        "source": (row.get("source") or "").strip(),
        "status": result["status"],
        "generated_answer": extract_answer(response) if response else "",
        "conversation_id": ids.get("conversation_id", ""),
        "message_id": ids.get("message_id", ""),
        "workflow_run_id": ids.get("workflow_run_id", ""),
        "task_id": ids.get("task_id", ""),
        "retriever_resources": resources,
        "raw_response": response if cfg["save_raw"] else None,
        "elapsed_sec": round(result["elapsed"], 3),
        "attempts": result["attempts"],
        "error": result["error"],
        "run_at": _utc_now(),
    }


def write_results(results: list[dict[str, Any]], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jsonl_path = output_dir / f"dify_benchmark_results_{stamp}.jsonl"
    csv_path = output_dir / f"dify_benchmark_summary_{stamp}.csv"

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for item in results:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    columns = [
        "benchmark_index",
        "category",
        "question",
        "source",
        "status",
        "generated_answer",
        "conversation_id",
        "message_id",
        "workflow_run_id",
        "task_id",
        "retriever_resource_count",
        "elapsed_sec",
        "attempts",
        "error",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for item in results:
            writer.writerow({**item, "retriever_resource_count": len(item["retriever_resources"])})
    return jsonl_path, csv_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a benchmark CSV against Dify.")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--mode", choices=["chat", "workflow"], default=_env("DIFY_MODE", "chat"))
    parser.add_argument("--query-key", default=_env("DIFY_QUERY_KEY", "query"))
    parser.add_argument("--base-url", default=_env("DIFY_BASE_URL"))
    parser.add_argument("--api-key", default=_env("DIFY_API_KEY"))
    parser.add_argument("--inputs", default="{}")
    parser.add_argument("--concurrency", type=int, default=int(_env("DIFY_CONCURRENCY", "3")))
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--max-questions", type=int, default=0)
    parser.add_argument("--no-raw", action="store_true")
    args = parser.parse_args()

    if not args.base_url:
        print("DIFY_BASE_URL is required (env or --base-url).", file=sys.stderr)
        return 2
    if not args.api_key:
        print("DIFY_API_KEY is required (env or --api-key).", file=sys.stderr)
        return 2

    try:
        inputs = json.loads(args.inputs)
        if not isinstance(inputs, dict):
            raise ValueError("inputs must be a JSON object")
    except ValueError as exc:
        print(f"Invalid --inputs JSON: {exc}", file=sys.stderr)
        return 2

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Input CSV not found: {input_path}", file=sys.stderr)
        return 2

    with input_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        print(f"No rows found in {input_path}", file=sys.stderr)
        return 2
    if args.max_questions > 0:
        rows = rows[: args.max_questions]

    cfg = {
        "mode": args.mode,
        "query_key": args.query_key,
        "inputs": inputs,
        "url": endpoint(args.base_url, args.mode),
        "api_key": args.api_key,
        "timeout": args.timeout,
        "save_raw": not args.no_raw,
    }

    print(f"Input      : {input_path}")
    print(f"Rows       : {len(rows)}")
    print(f"Mode       : {args.mode}")
    print(f"Endpoint   : {cfg['url']}")
    print(f"Concurrency: {args.concurrency}")
    print()

    results: list[dict[str, Any] | None] = [None] * len(rows)
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futures = {pool.submit(run_one, row, cfg): index for index, row in enumerate(rows)}
        done = 0
        for future in as_completed(futures):
            index = futures[future]
            try:
                results[index] = future.result()
            except Exception as exc:  # pragma: no cover - defensive worker guard
                results[index] = {
                    "benchmark_index": (rows[index].get("benchmark_index") or "").strip(),
                    "category": (rows[index].get("category") or "").strip(),
                    "question": (rows[index].get("question") or "").strip(),
                    "gold_answer": (rows[index].get("answer") or "").strip(),
                    "source": (rows[index].get("source") or "").strip(),
                    "status": "error",
                    "generated_answer": "",
                    "retriever_resources": [],
                    "raw_response": None,
                    "elapsed_sec": 0.0,
                    "attempts": 0,
                    "error": f"unexpected worker error: {exc}",
                    "run_at": _utc_now(),
                }
            done += 1
            item = results[index]
            if item:
                print(
                    f"[{done}/{len(rows)}] {item.get('benchmark_index', '')} "
                    f"{item.get('status', '')} {(item.get('question') or '')[:50]}"
                )

    valid = [item for item in results if item is not None]
    jsonl_path, csv_path = write_results(valid, Path(args.output_dir))
    ok_count = sum(1 for item in valid if item["status"] == "ok")
    resource_count = sum(len(item["retriever_resources"]) for item in valid)
    print()
    print(f"OK       : {ok_count}/{len(valid)}")
    print(f"Evidence : {resource_count} retriever_resources entries")
    print(f"JSONL    : {jsonl_path}")
    print(f"CSV      : {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
