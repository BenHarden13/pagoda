#!/usr/bin/env python3
"""Run 300-question benchmark against remote LightRAG server."""
import json, urllib.request, time, sys, os

BENCHMARK_PATH = r"D:\百果园\01_Benchmark\benchmark题库\benchmark题库_300题.json"
OUTPUT_PATH = r"D:\百果园\01_Benchmark\recall_results\lightrag_remote_300.jsonl"
LIGHTRAG_URL = "http://192.168.11.242:9621/query"

# Load benchmark
with open(BENCHMARK_PATH, "r", encoding="utf-8") as f:
    benchmark = json.load(f)

cases = benchmark["cases"]
total = len(cases)
print(f"Loaded {total} questions from benchmark")
print(f"Categories: {benchmark['meta']['by_category']}")
print(f"Output: {OUTPUT_PATH}")
print()

results = []
start_time = time.time()

for i, case in enumerate(cases):
    query = case["query"]
    cat = case["category"]
    diff = case.get("difficulty", "?")
    gold_ch = case.get("gold_chapter", "")
    gold_ev = case.get("gold_event_id", "")

    payload = json.dumps({
        "query": query,
        "mode": "mix",
    }).encode("utf-8")

    req = urllib.request.Request(
        LIGHTRAG_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
    )

    try:
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            elapsed = time.time() - t0

        answer = data.get("response", "")
        refs = data.get("references", [])

        result = {
            "case_id": case["case_id"],
            "query": query,
            "category": cat,
            "difficulty": diff,
            "gold_chapter": gold_ch,
            "gold_event_id": gold_ev,
            "answer": answer,
            "answer_length": len(answer),
            "ref_count": len(refs),
            "ref_files": [r.get("file_path", "") for r in refs],
            "response_time": elapsed,
            "status": "ok" if len(answer) > 20 else "empty",
        }

        elapsed_total = time.time() - start_time
        avg = elapsed_total / (i + 1)
        eta = avg * (total - i - 1)
        ans_preview = answer[:80].replace("\n", " ").replace("\r", "")
        print(f"[{i+1:3d}/{total}] [{cat:10s}] ({elapsed:4.1f}s) ETA {eta/60:.0f}m | {ans_preview}...")

    except Exception as e:
        result = {
            "case_id": case["case_id"],
            "query": query,
            "category": cat,
            "difficulty": diff,
            "gold_chapter": gold_ch,
            "gold_event_id": gold_ev,
            "answer": "",
            "answer_length": 0,
            "ref_count": 0,
            "ref_files": [],
            "response_time": 0,
            "status": f"error: {str(e)[:100]}",
        }
        print(f"[{i+1:3d}/{total}] [{cat:10s}] ERROR: {str(e)[:80]}")

    results.append(result)

    # Partial save every 10 questions
    if (i + 1) % 10 == 0:
        with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
            for r in results:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

# Final save
with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
    for r in results:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

# Summary
elapsed_total = time.time() - start_time
ok_count = sum(1 for r in results if r["status"] == "ok")
empty_count = sum(1 for r in results if r["status"] == "empty")
err_count = sum(1 for r in results if r["status"].startswith("error"))
print(f"\n===== COMPLETE =====")
print(f"Total: {total} questions in {elapsed_total/60:.1f} min")
print(f"OK: {ok_count}, Empty: {empty_count}, Errors: {err_count}")
print(f"Output: {OUTPUT_PATH}")

# Category breakdown
cats = {}
for r in results:
    c = r["category"]
    if c not in cats:
        cats[c] = {"total": 0, "ok": 0, "empty": 0, "err": 0}
    cats[c]["total"] += 1
    if r["status"] == "ok":
        cats[c]["ok"] += 1
    elif r["status"] == "empty":
        cats[c]["empty"] += 1
    else:
        cats[c]["err"] += 1

print("\nCategory breakdown:")
for c in sorted(cats):
    d = cats[c]
    print(f"  {c:12s}: {d['ok']:3d}/{d['total']:3d} OK  ({d['empty']} empty, {d['err']} err)")
