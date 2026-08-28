#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run benchmark questions through a retrieval-only endpoint and inspect recall.

Engines:

  dify  -> Dify dataset retrieve API:
           POST {DIFY_BASE_URL}/datasets/{dataset_id}/retrieve

  yima  -> Yima LightGraph v1 retrieve API:
           POST {YIMA_BASE_URL}/api/v1/retrieve

Required environment variables:

  dify  DIFY_BASE_URL, DIFY_API_KEY, DIFY_DATASET_ID
  yima  YIMA_BASE_URL (optional, defaults to http://127.0.0.1:8765)

Outputs:

  recall_results_<timestamp>.jsonl       one line per question
  recall_records_<timestamp>.jsonl       one line per retrieved record/chunk
  recall_summary_<timestamp>.csv         question-level summary
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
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
DEFAULT_EVIDENCE = BASE_DIR / "benchmark_retrieval_evidence_30.json"
DEFAULT_OUTPUT_DIR = BASE_DIR / "recall_results"
MAX_RETRIES = 3


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _request_json(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8")
    except Exception:
        body = str(exc)
    return f"HTTP {exc.code}: {body[:800]}"


def call_retrieval(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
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


def build_payload(engine: str, args: argparse.Namespace, question: str) -> dict[str, Any]:
    if engine == "yima":
        return {
            "query": question,
            "mode": args.mode,
            "max_events": args.top_k,
            "include_context": False,
        }

    retrieval_model: dict[str, Any] = {
        "search_method": args.search_method,
        "reranking_enable": args.reranking_enable,
        "top_k": args.top_k,
        "score_threshold_enabled": args.score_threshold_enabled,
        "score_threshold": args.score_threshold,
    }
    if args.reranking_enable:
        retrieval_model["reranking_mode"] = args.reranking_mode
    if args.reranking_enable and args.reranking_mode == "weighted_score":
        retrieval_model["weights"] = {
            "semantic_weight": args.semantic_weight,
            "keyword_weight": args.keyword_weight,
        }
    return {"query": question, "retrieval_model": retrieval_model}


def endpoint(engine: str, args: argparse.Namespace) -> str:
    base = (args.base_url or "").rstrip("/")
    if engine == "dify":
        return f"{base}/datasets/{args.dataset_id}/retrieve"
    return f"{base}/api/v1/retrieve"


def _nested_value(value: Any, key: str, depth: int = 0) -> Any:
    if depth > 8:
        return None
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for child in value.values():
            found = _nested_value(child, key, depth + 1)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _nested_value(child, key, depth + 1)
            if found is not None:
                return found
    return None


def _dify_records(response: dict[str, Any]) -> list[dict[str, Any]]:
    records = response.get("records")
    if not isinstance(records, list):
        return []
    normalized: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        segment = record.get("segment")
        if not isinstance(segment, dict):
            segment = {}
        parent_content = segment.get("content") or record.get("content") or ""
        child_chunks = record.get("child_chunks")
        if child_chunks is None:
            child_chunks = segment.get("child_chunks")
        child_contents: list[str] = []
        if isinstance(child_chunks, list):
            for child in child_chunks:
                if not isinstance(child, dict):
                    continue
                child_content = child.get("content") or ""
                if isinstance(child_content, str) and child_content.strip():
                    child_contents.append(child_content)
        content = " ".join(part for part in (parent_content, " ".join(child_contents)) if part)
        if not isinstance(content, str) or not content.strip():
            continue
        score = record.get("score", "")
        normalized.append(
            {
                "score": score if isinstance(score, (int, float)) else None,
                "content": _clean_text(content),
                "record_id": segment.get("id") or record.get("id") or "",
                "document_id": segment.get("document_id") or record.get("document_id") or "",
                "position": segment.get("position") or record.get("position") or "",
                "metadata": segment.get("metadata") or record.get("metadata") or {},
            }
        )
    return normalized


def _yima_records(response: dict[str, Any]) -> list[dict[str, Any]]:
    events = response.get("events")
    if not isinstance(events, list):
        return []
    event_scores = response.get("event_scores") or {}
    normalized: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("event_id") or "")
        title = _clean_text(event.get("title") or "")
        summary = _clean_text(event.get("summary") or "")
        excerpt = _clean_text(event.get("content_excerpt") or "")
        content = " ".join(part for part in (title, summary, excerpt) if part)
        if not content:
            continue
        score = event_scores.get(event_id) if isinstance(event_scores, dict) else None
        normalized.append(
            {
                "score": score if isinstance(score, (int, float)) else None,
                "content": content,
                "record_id": event_id,
                "document_id": str(event.get("document_id") or ""),
                "position": "",
                "metadata": {},
            }
        )
    return normalized


def extract_records(engine: str, response: dict[str, Any]) -> list[dict[str, Any]]:
    if engine == "dify":
        return _dify_records(response)
    return _yima_records(response)


def _load_evidence(path: str | None) -> dict[str, dict[str, Any]]:
    if not path:
        return {}
    evidence_path = Path(path)
    if not evidence_path.exists():
        print(f"Evidence file not found, continuing without evidence check: {evidence_path}", file=sys.stderr)
        return {}
    with evidence_path.open("r", encoding="utf-8") as fh:
        rows = json.load(fh)
    mapping: dict[str, dict[str, Any]] = {}
    for row in rows:
        if isinstance(row, dict):
            mapping[str(row.get("benchmark_index"))] = row
    return mapping


def _check_evidence(terms: list[str], records: list[dict[str, Any]]) -> tuple[list[str], list[str], dict[str, list[str]]]:
    hit_terms: list[str] = []
    missed_terms: list[str] = []
    term_record_map: dict[str, list[str]] = {}
    for term in terms:
        term = _clean_text(term)
        if not term:
            continue
        matched = [str(record.get("record_id") or "") for record in records if term in record.get("content", "")]
        if matched:
            hit_terms.append(term)
            term_record_map[term] = matched
        else:
            missed_terms.append(term)
    return hit_terms, missed_terms, term_record_map


def run_one(row: dict[str, str], cfg: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> dict[str, Any]:
    question = (row.get("question") or "").strip()
    payload = build_payload(cfg["engine"], cfg["args"], question)
    result = call_retrieval(cfg["url"], payload, cfg["api_key"], cfg["timeout"])
    response = result.get("response") or {}
    records = extract_records(cfg["engine"], response) if response else []

    index = (row.get("benchmark_index") or "").strip()
    evidence_row = evidence.get(index) or {}
    terms = [str(item) for item in evidence_row.get("evidence_terms", []) if item]
    expected_no_evidence = bool(evidence_row.get("expected_no_evidence", False))
    hit_terms, missed_terms, term_record_map = _check_evidence(terms, records)

    return {
        "benchmark_index": index,
        "category": (row.get("category") or "").strip(),
        "question": question,
        "gold_answer": (row.get("answer") or "").strip(),
        "source": (row.get("source") or "").strip(),
        "status": result["status"],
        "records": records,
        "raw_response": response if cfg["save_raw"] else None,
        "expected_no_evidence": expected_no_evidence,
        "evidence_total": len(terms),
        "evidence_hit_terms": hit_terms,
        "evidence_missed_terms": missed_terms,
        "evidence_term_record_map": term_record_map,
        "elapsed_sec": round(result["elapsed"], 3),
        "attempts": result["attempts"],
        "error": result["error"],
        "run_at": _utc_now(),
    }


def _summary_row(item: dict[str, Any]) -> dict[str, Any]:
    records = item["records"]
    top = records[0] if records else {}
    evidence_total = item["evidence_total"]
    evidence_hits = len(item["evidence_hit_terms"])
    return {
        "benchmark_index": item["benchmark_index"],
        "category": item["category"],
        "question": item["question"],
        "source": item["source"],
        "status": item["status"],
        "records_count": len(records),
        "top1_score": top.get("score") if top else "",
        "top1_content_preview": _clean_text(top.get("content", ""))[:160] if top else "",
        "expected_no_evidence": "yes" if item["expected_no_evidence"] else "",
        "evidence_total": evidence_total,
        "evidence_hit_count": evidence_hits,
        "evidence_recall": round(evidence_hits / evidence_total, 3) if evidence_total else "",
        "evidence_hit_terms": " | ".join(item["evidence_hit_terms"]),
        "evidence_missed_terms": " | ".join(item["evidence_missed_terms"]),
        "elapsed_sec": item["elapsed_sec"],
        "attempts": item["attempts"],
        "error": item["error"],
        "run_at": item["run_at"],
    }


def write_outputs(results: list[dict[str, Any]], output_dir: Path) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    results_path = output_dir / f"recall_results_{stamp}.jsonl"
    records_path = output_dir / f"recall_records_{stamp}.jsonl"
    summary_path = output_dir / f"recall_summary_{stamp}.csv"

    with results_path.open("w", encoding="utf-8") as fh:
        for item in results:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    with records_path.open("w", encoding="utf-8") as fh:
        for item in results:
            term_map = item["evidence_term_record_map"]
            for rank, record in enumerate(item["records"], start=1):
                record_id = str(record.get("record_id") or "")
                hit_terms = [term for term, ids in term_map.items() if record_id in ids]
                fh.write(
                    json.dumps(
                        {
                            "benchmark_index": item["benchmark_index"],
                            "category": item["category"],
                            "question": item["question"],
                            "rank": rank,
                            "score": record.get("score"),
                            "record_id": record_id,
                            "document_id": record.get("document_id", ""),
                            "position": record.get("position", ""),
                            "content": record.get("content", ""),
                            "evidence_hit_terms": hit_terms,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

    columns = list(_summary_row(results[0]).keys()) if results else []
    with summary_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for item in results:
            writer.writerow(_summary_row(item))
    return results_path, records_path, summary_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run retrieval-only recall tests.")
    parser.add_argument("--engine", choices=["dify", "yima"], default=_env("RECALL_ENGINE", "dify"))
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--evidence-file", default=str(DEFAULT_EVIDENCE))
    parser.add_argument("--base-url", default=_env("DIFY_BASE_URL", _env("YIMA_BASE_URL", "")))
    parser.add_argument("--api-key", default=_env("DIFY_API_KEY", ""))
    parser.add_argument("--dataset-id", default=_env("DIFY_DATASET_ID", ""))
    parser.add_argument("--search-method", choices=["semantic_search", "full_text_search", "hybrid_search"], default="hybrid_search")
    parser.add_argument("--reranking-enable", dest="reranking_enable", action="store_true", default=True)
    parser.add_argument("--reranking-disable", dest="reranking_enable", action="store_false")
    parser.add_argument("--reranking-mode", choices=["reranking_model", "weighted_score"], default="weighted_score")
    parser.add_argument("--semantic-weight", type=float, default=0.7)
    parser.add_argument("--keyword-weight", type=float, default=0.3)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--score-threshold", type=float, default=0.0)
    parser.add_argument("--score-threshold-enabled", dest="score_threshold_enabled", action="store_true", default=False)
    parser.add_argument("--score-threshold-disable", dest="score_threshold_enabled", action="store_false")
    parser.add_argument("--mode", choices=["low", "high", "hybrid"], default="hybrid")
    parser.add_argument("--concurrency", type=int, default=int(_env("RECALL_CONCURRENCY", "3")))
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-questions", type=int, default=0)
    parser.add_argument("--no-raw", action="store_true")
    args = parser.parse_args()

    if args.engine == "dify":
        if not args.base_url or not args.api_key or not args.dataset_id:
            print("Dify engine requires DIFY_BASE_URL, DIFY_API_KEY and DIFY_DATASET_ID.", file=sys.stderr)
            return 2
    elif not args.base_url:
        args.base_url = "http://127.0.0.1:8765"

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

    evidence = _load_evidence(args.evidence_file)
    cfg = {
        "engine": args.engine,
        "args": args,
        "url": endpoint(args.engine, args),
        "api_key": args.api_key if args.engine == "dify" else "",
        "timeout": args.timeout,
        "save_raw": not args.no_raw,
    }

    print(f"Engine     : {args.engine}")
    print(f"Endpoint   : {cfg['url']}")
    print(f"Rows       : {len(rows)}")
    print(f"Top K      : {args.top_k}")
    print(f"Concurrency: {args.concurrency}")
    print(f"Evidence   : {args.evidence_file if Path(args.evidence_file).exists() else 'not loaded'}")
    print()

    results: list[dict[str, Any] | None] = [None] * len(rows)
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futures = {pool.submit(run_one, row, cfg, evidence): index for index, row in enumerate(rows)}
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
                    "records": [],
                    "raw_response": None,
                    "expected_no_evidence": False,
                    "evidence_total": 0,
                    "evidence_hit_terms": [],
                    "evidence_missed_terms": [],
                    "evidence_term_record_map": {},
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
                    f"{item.get('status', '')} records={len(item.get('records', []))} "
                    f"evidence={len(item.get('evidence_hit_terms', []))}/{item.get('evidence_total', 0)}"
                )

    valid = [item for item in results if item is not None]
    results_path, records_path, summary_path = write_outputs(valid, Path(args.output_dir))
    ok_count = sum(1 for item in valid if item["status"] == "ok")
    total_records = sum(len(item["records"]) for item in valid)
    evidence_total = sum(item["evidence_total"] for item in valid)
    evidence_hits = sum(len(item["evidence_hit_terms"]) for item in valid)
    print()
    print(f"OK            : {ok_count}/{len(valid)}")
    print(f"Records       : {total_records}")
    print(f"Evidence hits : {evidence_hits}/{evidence_total}")
    print(f"JSONL results : {results_path}")
    print(f"JSONL records : {records_path}")
    print(f"CSV summary   : {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
