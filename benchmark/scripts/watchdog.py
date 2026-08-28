"""Watchdog: monitor benchmark progress, auto-restart on stall or server crash."""
import os, time, subprocess, sys
from datetime import datetime

BENCH_OUT = r"D:\百果园\01_Benchmark\recall_results\lightrag_local_full.jsonl"
BENCH_SCRIPT = r"D:\百果园\01_Benchmark\run_benchmark_local.py"
SERVER_DIR = r"D:\百果园\lightrag-server"
VENV_PYTHON = r"D:\百果园\lightrag-server\.venv\Scripts\python.exe"
SERVER_LOG = r"D:\百果园\lightrag-server\lightrag.log"
MAX_STALL_MINUTES = 8  # restart benchmark if no progress for this long
CHECK_INTERVAL = 120  # seconds between checks
BENCH_TIMEOUT = 360  # seconds before killing and restarting benchmark

def count_lines():
    try:
        with open(BENCH_OUT, "r", encoding="utf-8") as f:
            return sum(1 for _ in f)
    except:
        return 0

def last_modified(path):
    try:
        return os.path.getmtime(path)
    except:
        return 0

def server_alive():
    import urllib.request
    try:
        req = urllib.request.Request("http://127.0.0.1:9621/docs")
        urllib.request.urlopen(req, timeout=5)
        return True
    except:
        return False

def restart_server():
    print(f"[{datetime.now():%H:%M:%S}] Restarting LightRAG server...")
    # Kill all existing
    subprocess.run("taskkill //F //FI \"IMAGENAME eq python.exe\" //FI \"WINDOWTITLE eq lightrag*\"", shell=True, capture_output=True)
    # Kill port 9621
    result = subprocess.run(f'for /f "tokens=5" %a in (\'netstat -ano ^| findstr :9621 ^| findstr LISTENING\') do taskkill //F //PID %a', shell=True, capture_output=True)
    time.sleep(3)
    # Start server
    subprocess.Popen(
        [VENV_PYTHON, "-m", "lightrag.api.lightrag_server"],
        cwd=SERVER_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    time.sleep(15)
    alive = server_alive()
    print(f"[{datetime.now():%H:%M:%S}] Server alive: {alive}")
    return alive

def kill_benchmark():
    # Kill python processes that look like run_benchmark_local
    subprocess.run('wmic process where "name=\'python.exe\' and commandline like \'%run_benchmark_local%\'" call terminate', shell=True, capture_output=True)
    time.sleep(2)

def start_benchmark():
    print(f"[{datetime.now():%H:%M:%S}] Starting benchmark...")
    return subprocess.Popen(
        [VENV_PYTHON, BENCH_SCRIPT],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

print(f"[{datetime.now():%H:%M:%S}] Watchdog started. Monitoring {BENCH_OUT}")
lines = count_lines()
last_count = lines
last_progress = time.time()
bench_proc = None

# Check if benchmark is done
if lines >= 300:
    print(f"[{datetime.now():%H:%M:%S}] Already done: {lines}/300!")
    sys.exit(0)

# Start initial benchmark
bench_proc = start_benchmark()
print(f"[{datetime.now():%H:%M:%S}] Initial count: {lines}/300")

while True:
    time.sleep(CHECK_INTERVAL)
    now = time.time()
    lines = count_lines()

    # Check if all done
    ok_count = 0
    empty_count = 0
    err_count = 0
    if os.path.exists(BENCH_OUT):
        import json
        with open(BENCH_OUT, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        r = json.loads(line)
                        if r.get("status") == "ok": ok_count += 1
                        elif r.get("status") == "empty": empty_count += 1
                        elif "err" in str(r.get("status", "")): err_count += 1
                    except: pass

    if lines >= 300:
        elapsed = (now - last_progress) / 60
        print(f"[{datetime.now():%H:%M:%S}] ALL DONE! {lines}/300. OK={ok_count} Empty={empty_count} Err={err_count}")
        break

    # Check for progress
    if lines > last_count:
        last_count = lines
        last_progress = now
        elapsed = 0
        eta_sec = (now - time.time() + CHECK_INTERVAL) if False else 0
        rate = lines / max(1, (now - (time.time() - CHECK_INTERVAL * max(1, lines))))
        print(f"[{datetime.now():%H:%M:%S}] Progress: {lines}/300 OK={ok_count} Empty={empty_count} Err={err_count}")
    else:
        stall_minutes = (now - last_progress) / 60
        print(f"[{datetime.now():%H:%M:%S}] STALLED {stall_minutes:.1f}min at {lines}/300")

    # Server check
    if not server_alive():
        print(f"[{datetime.now():%H:%M:%S}] SERVER DOWN! Restarting...")
        restart_server()
        last_progress = now  # reset stall timer
        continue

    # Stall recovery
    stall_minutes = (now - last_progress) / 60
    if stall_minutes > MAX_STALL_MINUTES and lines < 300:
        print(f"[{datetime.now():%H:%M:%S}] STALLED {stall_minutes:.1f}min, restarting benchmark...")
        kill_benchmark()
        time.sleep(3)
        bench_proc = start_benchmark()
        last_progress = now

    # Timeout recovery (benchmark running too long without finishing)
    bench_runtime = (now - last_progress + stall_minutes * 60)  # rough estimate
    if bench_runtime > BENCH_TIMEOUT and lines < 300:
        bench_runtime = now - (last_progress - stall_minutes * 60)
