"""Start the dashboard on port 8531 and save screenshots to docs/images.

Uses Playwright with the Edge browser that ships with Windows (no browser download).
    python scripts/screenshots.py
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
URL = "http://localhost:8531"


def wait_up():
    for _ in range(120):
        try:
            if requests.get(URL + "/_stcore/health", timeout=2).ok:
                return
        except requests.ConnectionError:
            pass
        time.sleep(1)
    raise RuntimeError("streamlit did not start")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    server = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "app/dashboard.py",
                               "--server.port", "8531", "--server.headless", "true",
                               "--browser.gatherUsageStats", "false"],
                              cwd=ROOT, env={**os.environ, "ASKDATA_TRANSLATOR": "rules"},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_up()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1500, "height": 1900})
            page.goto(URL, wait_until="networkidle")
            page.wait_for_selector(".js-plotly-plot", timeout=90_000)
            time.sleep(6)
            page.screenshot(path=str(OUT / "dashboard.png"), clip={"x": 300, "y": 90, "width": 1200, "height": 1320})
            page.goto(URL + "/Ask_your_data", wait_until="networkidle")
            page.get_by_role("button", name="Which Pune stores stock out first?").click()
            page.wait_for_selector("[data-testid='stDataFrame']", timeout=90_000)
            time.sleep(4)
            page.screenshot(path=str(OUT / "ask_your_data.png"), clip={"x": 300, "y": 90, "width": 1200, "height": 620})
            browser.close()
        print("saved", sorted(x.name for x in OUT.glob("*.png")))
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
