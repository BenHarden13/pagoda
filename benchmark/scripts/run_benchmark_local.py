"""Local benchmark: 300 questions against localhost LightRAG with full answer capture."""
import json, urllib.request, time, os, sys

OUT_DIR = r"D:\百果园\01_Benchmark\recall_results"
OUT = os.path.join(OUT_DIR, "lightrag_local_full.jsonl")
BENCH = r"D:\百果园\01_Benchmark\benchmark题库\benchmark题库_300题.json"
URL = "http://127.0.0.1:9621/query"

# Load benchmark
with open(BENCH, "r", encoding="utf-8") as f:
    cases = json.load(f)["cases"]

# Resume: load already-done IDs
done = set()
if os.path.exists(OUT):
    with open(OUT, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try: done.add(json.loads(line)["case_id"])
                except: pass

pending = [c for c in cases if c["case_id"] not in done]
print(f"Total: {len(cases)}, Done: {len(done)}, Pending: {len(pending)}")
print(f"URL: {URL}")
print(f"Output: {OUT}")
print()

if not pending:
    print("ALL DONE! Nothing to run.")
    sys.exit(0)

t0 = time.time()
ok_count = 0
empty_count = 0
err_count = 0

for i, case in enumerate(pending):
    q = case["query"]
    payload = json.dumps({"query": q, "mode": "mix"}).encode("utf-8")
    req = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})

    try:
        ts = time.time()
        with urllib.request.urlopen(req, timeout=180) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        elapsed = time.time() - ts

        answer = d.get("response", "")
        refs = d.get("references", [])
        ref_files = [r.get("file_path", "") for r in refs]

        status = "ok" if len(answer) > 20 else "empty"
        if status == "ok": ok_count += 1
        else: empty_count += 1

        r = {
            "case_id": case["case_id"],
            "category": case["category"],
            "query": q,
            "answer": answer,
            "answer_len": len(answer),
            "ref_count": len(refs),
            "ref_files": ref_files,
            "time": round(elapsed, 1),
            "status": status,
        }
    except Exception as e:
        err_count += 1
        r = {
            "case_id": case["case_id"],
            "category": case["category"],
            "query": q,
            "answer": "",
            "answer_len": 0,
            "ref_count": 0,
            "ref_files": [],
            "time": 0,
            "status": f"err:{str(e)[:100]}",
        }

    # WRITE IMMEDIATELY
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

    done_count = len(done) + i + 1
    elapsed_total = (time.time() - t0) / 60
    eta = elapsed_total / (i + 1) * (len(pending) - i - 1) if i > 0 else 0
    print(f"[{done_count:3d}/300] {r['category']:10s} {r.get('time',0):5.1f}s | ok={ok_count} empty={empty_count} err={err_count} | eta {eta:.0f}m | {q[:50]}")

# Final stats
elapsed_total = (time.time() - t0) / 60
print(f"\n{'='*60}")
print(f"DONE in {elapsed_total:.1f} min")
print(f"Total: {len(pending)} run, OK={ok_count} Empty={empty_count} Err={err_count}")
print(f"Output: {OUT}")

# Category breakdown
cats = {}
with open(OUT, "r", encoding="utf-8") as f:
    all_r = [json.loads(l) for l in f if l.strip()]
for r in all_r:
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
