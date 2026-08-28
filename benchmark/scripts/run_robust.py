"""Robust 300-question benchmark - immediate write, no data loss."""
import json, urllib.request, time, os

OUT = r"D:\百果园\01_Benchmark\recall_results\lightrag_all_300.jsonl"
BENCH = r"D:\百果园\01_Benchmark\benchmark题库\benchmark题库_300题.json"
URL = "http://192.168.11.242:9621/query"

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

# Also load from old partial files
for old in [r"D:\百果园\01_Benchmark\recall_results\lightrag_remote_300.jsonl",
            r"D:\百果园\01_Benchmark\recall_results\lightrag_relation_55.jsonl"]:
    if os.path.exists(old):
        with open(old, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        r = json.loads(line)
                        if r["case_id"] not in done:
                            done.add(r["case_id"])
                            with open(OUT, "a", encoding="utf-8") as fout:
                                fout.write(json.dumps(r, ensure_ascii=False) + "\n")
                    except: pass

pending = [c for c in cases if c["case_id"] not in done]
print(f"Total: {len(cases)}, Done: {len(done)}, Pending: {len(pending)}")

t0 = time.time()
for i, case in enumerate(pending):
    q = case["query"]
    payload = json.dumps({"query": q, "mode": "mix"}).encode("utf-8")
    req = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        ts = time.time()
        with urllib.request.urlopen(req, timeout=120) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        t = time.time() - ts
        r = {"case_id": case["case_id"], "category": case["category"], "query": q,
             "answer_len": len(d.get("response", "")), "ref_count": len(d.get("references", [])),
             "time": round(t, 1), "status": "ok" if len(d.get("response", "")) > 20 else "empty"}
    except Exception as e:
        r = {"case_id": case["case_id"], "category": case["category"], "query": q,
             "status": f"err:{str(e)[:60]}", "time": 0}

    # WRITE IMMEDIATELY
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

    done_count = len(done) + i + 1
    elapsed = (time.time() - t0) / 60
    eta = elapsed / (i + 1) * (len(pending) - i - 1) if i > 0 else 0
    print(f"[{done_count:3d}/300] {r['category']:10s} {r.get('time',0):5.1f}s | eta {eta:.0f}m | {q[:40]}")

# Final stats
with open(OUT, "r", encoding="utf-8") as f:
    all_r = [json.loads(l) for l in f if l.strip()]
ok = sum(1 for r in all_r if r["status"] == "ok")
print(f"\nDONE. {len(all_r)}/300 OK={ok} Empty={sum(1 for r in all_r if r['status']=='empty')} Err={sum(1 for r in all_r if r['status'].startswith('err'))}")
