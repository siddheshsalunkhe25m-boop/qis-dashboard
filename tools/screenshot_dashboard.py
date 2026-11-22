"""Start the dashboard headless and screenshot each page (visual QA).

  python tools/screenshot_dashboard.py out_dir
"""
import os
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/shots"
os.makedirs(out, exist_ok=True)
root = os.path.join(os.path.dirname(__file__), "..")
proc = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "dashboard/app.py", "--server.port", "8765",
                         "--server.headless", "true"], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
try:
    time.sleep(6)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": int(os.environ.get("SHOT_H", "2400"))})
        for name, path in (("overview", ""), ("company", "company"), ("lenders", "lenders"),
                           ("actions", "actions"), ("method", "method")):
            pg.goto(f"http://localhost:8765/{path}", wait_until="networkidle")
            pg.wait_for_timeout(9000 if name == "overview" else 5000)
            pg.screenshot(path=os.path.join(out, f"{name}.png"), full_page=True)
            errs = pg.locator("[data-testid='stException']").count()
            print(name, "exceptions on page:", errs)
        b.close()
finally:
    proc.terminate()
    log = proc.stdout.read().decode(errors="ignore")
    tail = [l for l in log.splitlines() if "Traceback" in l or "Error" in l]
    print("server errors:", tail[:10])
