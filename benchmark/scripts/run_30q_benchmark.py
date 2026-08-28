"""Run 30-question evaluation benchmark against local LightRAG with full answer capture."""
import json, urllib.request, time, os, sys

OUT = r"D:\百果园\01_Benchmark\recall_results\lightrag_30q_full.jsonl"
BENCH = r"D:\百果园\01_Benchmark\benchmark_retrieval_evidence_30.json"
URL = "http://127.0.0.1:9621/query"

# Load benchmark
with open(BENCH, "r", encoding="utf-8") as f:
    questions = json.load(f)

print(f"Loaded {len(questions)} questions")
print(f"URL: {URL}")
print()

# Resume
done = set()
if os.path.exists(OUT):
    with open(OUT, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try: done.add(json.loads(line)["benchmark_index"])
                except: pass

pending = [q for q in questions if q["benchmark_index"] not in done]
print(f"Done: {len(done)}, Pending: {len(pending)}")

if not pending:
    print("ALL DONE!")
    sys.exit(0)

ok_count = 0
empty_count = 0
err_count = 0
t0 = time.time()

for i, q in enumerate(pending):
    query = q["question"]

    # Build payload with mix mode for best results
    payload = json.dumps({
        "query": query,
        "mode": "mix",
    }).encode("utf-8")

    req = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})

    try:
        ts = time.time()
        with urllib.request.urlopen(req, timeout=180) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        elapsed = time.time() - ts

        answer = d.get("response", "")
        refs = d.get("references", [])
        ref_files = [r.get("file_path", "") for r in refs]

        # Check evidence coverage
        evidence_terms = q.get("evidence_terms", [])
        evidence_hits = sum(1 for t in evidence_terms if t in answer) if evidence_terms else 0
        evidence_total = len(evidence_terms) if evidence_terms else 0

        status = "ok" if len(answer) > 20 else "empty"
        if status == "ok": ok_count += 1
        else: empty_count += 1

        r = {
            "benchmark_index": q["benchmark_index"],
            "category": q.get("category", ""),
            "question": query,
            "answer": answer,
            "answer_len": len(answer),
            "ref_count": len(refs),
            "ref_files": ref_files,
            "time": round(elapsed, 1),
            "status": status,
            "evidence_total": evidence_total,
            "evidence_hits": evidence_hits,
            "evidence_rate": f"{evidence_hits}/{evidence_total}" if evidence_total else "N/A",
            "expected_no_evidence": q.get("expected_no_evidence", False),
        }
    except Exception as e:
        err_count += 1
        r = {
            "benchmark_index": q["benchmark_index"],
            "category": q.get("category", ""),
            "question": query,
            "answer": "",
            "answer_len": 0,
            "ref_count": 0,
            "ref_files": [],
            "time": 0,
            "status": f"err:{str(e)[:100]}",
            "evidence_total": 0,
            "evidence_hits": 0,
            "evidence_rate": "N/A",
            "expected_no_evidence": q.get("expected_no_evidence", False),
        }

    # Write immediately
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

    done_count = len(done) + i + 1
    elapsed_total = (time.time() - t0) / 60
    eta = elapsed_total / (i + 1) * (len(pending) - i - 1) if i > 0 else 0
    print(f"[{done_count:2d}/30] {r['category']:8s} {r.get('time',0):5.1f}s | "
          f"ok={ok_count} empty={empty_count} err={err_count} | "
          f"ev={r['evidence_rate']} | eta {eta:.0f}m | {query[:45]}")

# Final stats
elapsed_total = (time.time() - t0) / 60
with open(OUT, "r", encoding="utf-8") as f:
    all_r = [json.loads(l) for l in f if l.strip()]

ok = sum(1 for r in all_r if r["status"] == "ok")
empty = sum(1 for r in all_r if r["status"] == "empty")
err = sum(1 for r in all_r if r["status"].startswith("err"))

print(f"\n{'='*60}")
print(f"DONE in {elapsed_total:.1f} min")
print(f"Total: {len(all_r)} OK={ok} Empty={empty} Err={err}")

# Evidence coverage
ev_total = sum(r.get("evidence_hits", 0) for r in all_r if r.get("evidence_total", 0) > 0)
ev_max = sum(r.get("evidence_total", 0) for r in all_r if r.get("evidence_total", 0) > 0)
if ev_max > 0:
    print(f"Evidence coverage: {ev_total}/{ev_max} ({100*ev_total/ev_max:.1f}%)")

# Category breakdown
cats = {}
for r in all_r:
    c = r["category"]
    if c not in cats:
        cats[c] = {"total": 0, "ok": 0, "empty": 0, "err": 0}
    cats[c]["total"] += 1
    if r["status"] == "ok": cats[c]["ok"] += 1
    elif r["status"] == "empty": cats[c]["empty"] += 1
    else: cats[c]["err"] += 1

print("\nCategory breakdown:")
for c in sorted(cats):
    d = cats[c]
    print(f"  {c:12s}: {d['ok']:2d}/{d['total']:2d} OK  ({d['empty']} empty, {d['err']} err)")

print(f"\nOutput: {OUT}")
