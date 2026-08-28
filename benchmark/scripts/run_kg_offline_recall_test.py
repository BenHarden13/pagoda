#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline evidence-recall test against the saved knowledge-graph version.

This test loads the existing knowledge-graph JSONL files under
``yima_rag_v1/data/kg``, rebuilds the retriever indexes from those artifacts,
and runs the same evidence-substring check used by the online yima recall test.

Outputs are written under ``recall_results`` with the prefix
``kg_offline_recall_*``.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BASE_DIR.parent
YIMA_DIR = REPO_ROOT / "yima_rag_v1"
KG_DIR = YIMA_DIR / "data" / "kg"
CHUNKS_DIR = YIMA_DIR / "data" / "chunks"
DEFAULT_INPUT = BASE_DIR / "benchmark_sample_dify_5per.csv"
DEFAULT_EVIDENCE = BASE_DIR / "benchmark_retrieval_evidence_30.json"
DEFAULT_OUTPUT_DIR = BASE_DIR / "recall_results"


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _load_kg_builder(kg_dir: Path) -> Any:
    sys.path.insert(0, str(YIMA_DIR))
    import kg_only_rag_prototype as kg

    catalog = kg.EntityCatalog()
    catalog.by_id = {}
    catalog.normalized_to_id = {}
    catalog.search_items = []

    with (kg_dir / "kg_entities.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            entity_id = str(data.get("entity_id") or "")
            name = str(data.get("name") or "")
            aliases = [str(item) for item in (data.get("aliases") or []) if item]
            if name and name not in aliases:
                aliases.insert(0, name)
            entity = kg.Entity(
                entity_id=entity_id,
                name=name,
                normalized_name=str(data.get("normalized_name") or kg._norm(name)),
                type=str(data.get("type") or "Concept"),
                aliases=aliases,
                description=str(data.get("description") or ""),
            )
            catalog.by_id[entity.entity_id] = entity
            if entity.normalized_name:
                catalog.normalized_to_id[entity.normalized_name] = entity.entity_id
            for alias in entity.aliases:
                alias_norm = kg._norm(alias)
                if alias_norm:
                    catalog.normalized_to_id.setdefault(alias_norm, entity.entity_id)
                    catalog.search_items.append((alias_norm, entity.entity_id, entity.name))

    builder = kg.KnowledgeGraphBuilder(catalog, [])
    builder.entities.update(catalog.by_id)

    with (kg_dir / "kg_events.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            event = kg.Event(
                event_id=str(data.get("event_id") or ""),
                document_id=str(data.get("document_id") or ""),
                chunk_id=str(data.get("chunk_id") or ""),
                title=str(data.get("title") or ""),
                summary=str(data.get("summary") or ""),
                content=str(data.get("content") or ""),
                entities=[str(item) for item in (data.get("entities") or []) if item],
                references=dict(data.get("references") or {}),
            )
            builder.events[event.event_id] = event
            for entity_id in event.entities:
                builder.entity_events[entity_id].append(event.event_id)
                entity = catalog.by_id.get(entity_id)
                entity_name = entity.name if entity else ""
                quote = kg._snippet(event.content, entity_name) if entity_name else ""
                term_idx = max(0, event.content.find(entity_name)) if entity_name else 0
                absolute_start = int(event.references.get("start_char") or 0) + max(0, term_idx - 45)
                builder.event_entities[event.event_id].append(
                    {
                        "entity_id": entity_id,
                        "evidence_quote": quote,
                        "evidence_start_char": absolute_start,
                        "evidence_end_char": absolute_start + len(quote),
                    }
                )
                if entity is not None:
                    builder.entities[entity.entity_id] = entity

    with (kg_dir / "kg_relations.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            relation = kg.Relation(
                relation_id=str(data.get("relation_id") or ""),
                subject=str(data.get("subject") or ""),
                predicate=str(data.get("predicate") or ""),
                object=str(data.get("object") or ""),
                confidence=float(data.get("confidence") or 0.0),
                document_id=str(data.get("document_id") or ""),
                chunk_id=str(data.get("chunk_id") or ""),
                evidence_quote=str(data.get("evidence_quote") or ""),
                start_char=int(data.get("start_char") or 0),
                end_char=int(data.get("end_char") or 0),
            )
            builder.relations[relation.relation_id] = relation

    return builder


def _verify_against_chunks(builder: Any, chunks_dir: Path) -> bool | None:
    if not chunks_dir.exists():
        return None
    sys.path.insert(0, str(YIMA_DIR))
    import kg_only_rag_prototype as kg

    chunks = kg.load_chunks(chunks_dir)
    rebuilt = kg.KnowledgeGraphBuilder(kg.EntityCatalog(), chunks)
    rebuilt.build()
    return (
        len(builder.entities) == len(rebuilt.entities)
        and len(builder.events) == len(rebuilt.events)
        and len(builder.relations) == len(rebuilt.relations)
        and set(builder.events) == set(rebuilt.events)
        and set(builder.relations) == set(rebuilt.relations)
    )


def _load_questions(csv_path: Path, evidence_path: Path) -> list[dict[str, Any]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    with evidence_path.open("r", encoding="utf-8") as fh:
        evidence_rows = json.load(fh)
    evidence = {str(row.get("benchmark_index")): row for row in evidence_rows}

    questions = []
    for row in rows:
        index = str(row.get("benchmark_index") or "").strip()
        evidence_row = evidence.get(index) or {}
        questions.append(
            {
                "benchmark_index": index,
                "category": str(row.get("category") or "").strip(),
                "question": str(row.get("question") or "").strip(),
                "answer": str(row.get("answer") or "").strip(),
                "source": str(row.get("source") or "").strip(),
                "expected_no_evidence": bool(evidence_row.get("expected_no_evidence", False)),
                "evidence_terms": [
                    str(item) for item in (evidence_row.get("evidence_terms") or []) if item
                ],
            }
        )
    return questions


def _records_from_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    records = []
    event_scores = result.get("event_scores") or {}
    for event in result.get("events") or []:
        excerpt = str(event.content[:600]) if hasattr(event, "content") else ""
        content = " ".join(
            part
            for part in (
                _clean_text(event.title),
                _clean_text(event.summary),
                _clean_text(excerpt),
            )
            if part
        )
        records.append(
            {
                "score": event_scores.get(event.event_id) if hasattr(event, "event_id") else None,
                "content": content,
                "record_id": event.event_id,
                "document_id": event.document_id,
                "position": "",
                "metadata": {},
            }
        )
    return records


def _check_evidence(
    terms: list[str],
    records: list[dict[str, Any]],
) -> tuple[list[str], list[str], dict[str, list[str]]]:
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


def _write_outputs(
    results: list[dict[str, Any]],
    output_dir: Path,
    mode: str,
) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    results_path = output_dir / f"kg_offline_recall_results_{stamp}.jsonl"
    records_path = output_dir / f"kg_offline_recall_records_{stamp}.jsonl"
    summary_path = output_dir / f"kg_offline_recall_summary_{stamp}.csv"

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

    def summary_row(item: dict[str, Any]) -> dict[str, Any]:
        records = item["records"]
        top = records[0] if records else {}
        evidence_total = item["evidence_total"]
        evidence_hits = len(item["evidence_hit_terms"])
        return {
            "benchmark_index": item["benchmark_index"],
            "category": item["category"],
            "question": item["question"],
            "source": item["source"],
            "mode": mode,
            "top_k": item["top_k"],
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
            "run_at": item["run_at"],
        }

    columns = list(summary_row(results[0]).keys()) if results else []
    with summary_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for item in results:
            writer.writerow(summary_row(item))
    return results_path, records_path, summary_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline KG evidence recall.")
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--evidence-file", default=str(DEFAULT_EVIDENCE))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--kg-dir", default=str(KG_DIR))
    parser.add_argument("--mode", choices=["low", "high", "hybrid"], default="hybrid")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--verify-chunks", action="store_true", default=True)
    parser.add_argument("--no-verify-chunks", dest="verify_chunks", action="store_false")
    args = parser.parse_args()

    kg_dir = Path(args.kg_dir)
    if not (kg_dir / "kg_entities.jsonl").exists():
        print(f"KG directory not found: {kg_dir}", file=sys.stderr)
        return 2

    builder = _load_kg_builder(kg_dir)
    if args.verify_chunks:
        verified = _verify_against_chunks(builder, CHUNKS_DIR)
        print(
            "KG artifacts: "
            f"entities={len(builder.entities)} events={len(builder.events)} "
            f"relations={len(builder.relations)}"
        )
        print(f"Chunk rebuild match: {'yes' if verified else 'no' if verified is False else 'skipped'}")
        if verified is False:
            print("Warning: saved KG JSONL does not match a rebuild from current chunks.", file=sys.stderr)

    questions = _load_questions(Path(args.input), Path(args.evidence_file))
    if not questions:
        print("No benchmark questions found.", file=sys.stderr)
        return 2

    sys.path.insert(0, str(YIMA_DIR))
    from lightweight_lightrag import LightweightLightRAGRetriever

    retriever = LightweightLightRAGRetriever(builder)
    run_at = datetime.now().isoformat(timespec="seconds")

    results = []
    for row in questions:
        index = row["benchmark_index"]
        question = row["question"]
        start = time.time()
        result = retriever.retrieve(question, mode=args.mode, max_events=args.top_k)
        elapsed = time.time() - start
        records = _records_from_result(result)
        terms = row["evidence_terms"]
        hit_terms, missed_terms, term_record_map = _check_evidence(terms, records)
        item = {
            **row,
            "top_k": args.top_k,
            "records": records,
            "evidence_total": len(terms),
            "evidence_hit_terms": hit_terms,
            "evidence_missed_terms": missed_terms,
            "evidence_term_record_map": term_record_map,
            "seed_entities": result.get("seed_entities", []),
            "expanded_entities": result.get("expanded_entities", []),
            "query_mode": result.get("query_mode", ""),
            "event_scores": result.get("event_scores", {}),
            "elapsed_sec": round(elapsed, 3),
            "run_at": run_at,
        }
        results.append(item)
        print(
            f"{index:>4} records={len(records):>2} "
            f"evidence={len(hit_terms):>2}/{len(terms)} "
            f"elapsed={elapsed:.2f}s"
        )

    results_path, records_path, summary_path = _write_outputs(results, Path(args.output_dir), args.mode)

    scored = [item for item in results if not item["expected_no_evidence"] and item["evidence_total"]]
    total_terms = sum(item["evidence_total"] for item in scored)
    total_hits = sum(len(item["evidence_hit_terms"]) for item in scored)
    category_stats: dict[str, Counter[str]] = defaultdict(Counter)
    for item in scored:
        category = item["category"] or "未分类"
        category_stats[category]["terms"] += item["evidence_total"]
        category_stats[category]["hits"] += len(item["evidence_hit_terms"])
        category_stats[category]["questions"] += 1
        recall = len(item["evidence_hit_terms"]) / item["evidence_total"]
        if recall >= 1.0:
            category_stats[category]["full"] += 1
        elif recall > 0:
            category_stats[category]["partial"] += 1
        else:
            category_stats[category]["zero"] += 1

    full = sum(1 for item in scored if len(item["evidence_hit_terms"]) == item["evidence_total"])
    partial = sum(
        1
        for item in scored
        if 0 < len(item["evidence_hit_terms"]) < item["evidence_total"]
    )
    zero = sum(1 for item in scored if not item["evidence_hit_terms"])
    no_evidence_rows = [item for item in results if item["expected_no_evidence"]]
    misrecalled = [item["benchmark_index"] for item in no_evidence_rows if item["records"]]

    print()
    print(f"Mode          : {args.mode}, top_k={args.top_k}")
    print(f"Questions     : {len(results)}")
    print(f"Scored        : {len(scored)} ({total_terms} evidence terms)")
    print(f"Evidence hit  : {total_hits}/{total_terms}")
    print(f"Overall recall: {total_hits / total_terms:.4f}" if total_terms else "Overall recall: n/a")
    print(f"Full score    : {full}")
    print(f"Partial       : {partial}")
    print(f"Zero          : {zero}")
    print(f"No-evidence misrecalled: {misrecalled or 'none'}")
    print("Category:")
    for category, stats in sorted(category_stats.items()):
        recall = stats["hits"] / stats["terms"] if stats["terms"] else 0.0
        print(
            f"  {category}: {stats['hits']}/{stats['terms']} "
            f"({recall:.3f}), questions={stats['questions']}, "
            f"full={stats['full']}, partial={stats['partial']}, zero={stats['zero']}"
        )
    print(f"CSV summary   : {summary_path}")
    print(f"JSONL records : {records_path}")
    print(f"JSONL results : {results_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
