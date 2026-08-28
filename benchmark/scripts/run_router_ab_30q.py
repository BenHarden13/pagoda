"""
A/B test: full default LightRAG query vs query_router presets.

Metrics collected per question:
- wall time, answer length, refs
- exact evidence-term hits in the answer
- optional prompt-only token estimate (second pass, no final LLM)
"""
import csv
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import tiktoken

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "01_Benchmark" / "benchmark_retrieval_evidence_30.json"
GOLD_CSV = ROOT / "01_Benchmark" / "benchmark_qa_revised.csv"
OUT = ROOT / "01_Benchmark" / "recall_results" / "router_ab_30q_20260817.jsonl"
PROMPT_OUT = ROOT / "01_Benchmark" / "recall_results" / "router_ab_prompts_20260817.jsonl"
URL = "http://127.0.0.1:9621/query"
LIMIT = int(os.environ.get("ROUTER_AB_LIMIT", "0") or 0)
SKIP_PROMPTS = os.environ.get("ROUTER_AB_SKIP_PROMPTS", "0") == "1"

sys.path.insert(0, str(ROOT / "01_Benchmark"))
from query_router.router import QueryRouter  # noqa: E402

router = QueryRouter(str(ROOT / "01_Benchmark" / "query_router" / "config.yaml"))

enc = tiktoken.get_encoding("cl100k_base")


def log(msg: str):
    print(msg, flush=True)


def call(payload: dict, timeout: int = 240):
    req = urllib.request.Request(
        URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data, time.time() - t0


def evidence_hits(question: dict, answer: str) -> tuple[int, int]:
    terms = question.get("evidence_terms", [])
    if not terms:
        return 0, 0
    return sum(1 for t in terms if t and t in answer), len(terms)


def token_count(text: str) -> int:
    try:
        return len(enc.encode(text))
    except Exception:
        return len(text)


def main():
    questions = json.loads(BENCH.read_text(encoding="utf-8"))
    if LIMIT:
        questions = questions[:LIMIT]

    gold = {}
    with GOLD_CSV.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            gold[row["question"]] = row.get("answer", "")

    done = set()
    if OUT.exists():
        with OUT.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        r = json.loads(line)
                        done.add((r["benchmark_index"], r["run"]))
                    except Exception:
                        pass

    log(f"Questions={len(questions)} AlreadyDone={len(done)} Output={OUT}")

    t0 = time.time()
    for i, q in enumerate(questions, 1):
        idx = q["benchmark_index"]
        question = q["question"]
        category = q.get("category", "")
        routed_params = router.route(question)
        level = routed_params.pop("_route", "fast")
        routed_payload = dict(routed_params)
        routed_payload["query"] = question
        routed_payload["include_references"] = True

        full_payload = {"query": question, "mode": "mix", "include_references": True}

        runs = [("full", full_payload, "full")]
        if (idx, "full") in done and (idx, "routed") in done:
            continue
        runs.append(("routed", routed_payload, level))

        for run, payload, route_level in runs:
            if (idx, run) in done:
                continue
            try:
                data, elapsed = call(payload)
                answer = data.get("response", "")
                refs = data.get("references", [])
                eh, et = evidence_hits(q, answer)
                rec = {
                    "benchmark_index": idx,
                    "category": category,
                    "run": run,
                    "route_level": route_level,
                    "question": question,
                    "answer": answer,
                    "answer_len": len(answer),
                    "ref_count": len(refs),
                    "ref_files": [r.get("file_path", "") for r in refs],
                    "time": round(elapsed, 2),
                    "status": "ok" if len(answer) >= 20 else "empty",
                    "evidence_hits": eh,
                    "evidence_total": et,
                    "gold_len": len(gold.get(question, "")),
                    "payload": payload,
                }
                log(f"[{i}/{len(questions)}] {run:6s} level={route_level:8s} {elapsed:5.1f}s "
                    f"len={len(answer):5d} refs={len(refs)} ev={eh}/{et} {question[:40]}")
            except Exception as exc:
                rec = {
                    "benchmark_index": idx,
                    "category": category,
                    "run": run,
                    "route_level": route_level,
                    "question": question,
                    "answer": "",
                    "answer_len": 0,
                    "ref_count": 0,
                    "ref_files": [],
                    "time": 0,
                    "status": f"err:{str(exc)[:120]}",
                    "evidence_hits": 0,
                    "evidence_total": 0,
                    "gold_len": len(gold.get(question, "")),
                    "payload": payload,
                }
                log(f"[{i}/{len(questions)}] {run:6s} ERROR {exc}")
            with OUT.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    if SKIP_PROMPTS:
        log("Skip prompt-only token pass (ROUTER_AB_SKIP_PROMPTS=1)")
        log(f"ALL DONE in {(time.time()-t0)/60:.1f} min")
        return

    # Second pass: prompt-only token estimate for every run present
    log("Second pass: prompt-only token estimate")
    rows = []
    if OUT.exists():
        with OUT.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rows.append(json.loads(line))

    prompt_done = set()
    if PROMPT_OUT.exists():
        with PROMPT_OUT.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        p = json.loads(line)
                        prompt_done.add((p["benchmark_index"], p["run"]))
                    except Exception:
                        pass

    for r in rows:
        key = (r["benchmark_index"], r["run"])
        if key in prompt_done or r["status"].startswith("err"):
            continue
        payload = dict(r.get("payload", {}))
        payload["only_need_prompt"] = True
        payload.pop("include_references", None)
        try:
            data, elapsed = call(payload, timeout=120)
            prompt = data.get("response", "")
            ntok = token_count(prompt)
            prec = {
                "benchmark_index": r["benchmark_index"],
                "run": r["run"],
                "prompt_chars": len(prompt),
                "prompt_tokens_cl100k": ntok,
                "prompt_only_time": round(elapsed, 2),
            }
            with PROMPT_OUT.open("a", encoding="utf-8") as f:
                f.write(json.dumps(prec, ensure_ascii=False) + "\n")
            log(f"  prompt {r['benchmark_index']:>2s} {r['run']:6s} chars={len(prompt):6d} "
                f"tok~{ntok:5d} {elapsed:.1f}s")
        except Exception as exc:
            log(f"  prompt {r['benchmark_index']} {r['run']} ERROR {exc}")

    log(f"ALL DONE in {(time.time()-t0)/60:.1f} min")


if __name__ == "__main__":
    main()
