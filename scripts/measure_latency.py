"""Start the API on port 8030, call each endpoint N times, report p50 / p95 in ms.

    python scripts/measure_latency.py
"""
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8030"
N = 50

CALLS = {
    "GET /forecast": ("get", "/forecast", {"params": {"store_id": "PUN03", "sku_id": "SKU004"}}),
    "GET /risk?city=Pune": ("get", "/risk", {"params": {"city": "Pune", "limit": 20}}),
    "POST /ask": ("post", "/ask", {"json": {"question": "Which Pune stores stock out first?"}}),
    "POST /voice": ("post", "/voice", {"json": {"transcript": "how many SKUs are at high risk in Mumbai"}}),
}


def main():
    env = {"ASKDATA_TRANSLATOR": "rules"}
    import os
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api:app", "--port", "8030"],
                              cwd=ROOT, env={**os.environ, **env},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                if requests.get(BASE + "/health", timeout=2).ok:
                    break
            except requests.ConnectionError:
                time.sleep(0.5)
        results = {}
        for name, (method, path, kw) in CALLS.items():
            for _ in range(3):  # warm up (first /ask builds the translator)
                getattr(requests, method)(BASE + path, timeout=30, **kw).raise_for_status()
            times = []
            for _ in range(N):
                t0 = time.perf_counter()
                getattr(requests, method)(BASE + path, timeout=30, **kw).raise_for_status()
                times.append((time.perf_counter() - t0) * 1000)
            times.sort()
            results[name] = {"p50_ms": round(statistics.median(times), 1),
                             "p95_ms": round(times[int(0.95 * len(times)) - 1], 1), "n": N}
            print(f"{name:22s} p50 {results[name]['p50_ms']:7.1f} ms   p95 {results[name]['p95_ms']:7.1f} ms")
        out = ROOT / "metrics" / "api_latency.json"
        out.write_text(json.dumps({"machine": "Intel i3-6100U, Windows 10, local HTTP", **results}, indent=2))
        print("wrote", out)
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
