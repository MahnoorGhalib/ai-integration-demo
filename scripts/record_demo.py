"""Record assets/screenshot.png, assets/before.png and assets/demo.gif from the REAL running helpdesk with Playwright.

It starts the app twice on fresh demo data: once with AI_ENABLED=false (the helpdesk before) and once with AI on,
then records: the ticket list before and after, a new ticket getting its AI tags, a long thread with its summary,
a reply suggestion being edited, and the admin page with AI usage and cost.

    pip install -e ".[record]"
    python -m playwright install chromium
    python scripts/record_demo.py
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"
LONG_THREAD = 7
NEW_TICKET = ("Jacket zip broke on day one", "Hi, the zip on my Rain Shell Jacket broke on the first day of my trip. "
              "This is really disappointing. Can you send a replacement? Call me on +49 0000 777888 if needed.")


def start(port: int, db: Path, ai_on: bool) -> subprocess.Popen:
    env = {**os.environ, "DB_PATH": str(db), "AI_ENABLED": "true" if ai_on else "false", "LLM_PROVIDER": "demo"}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "helpdesk.web:create_app", "--factory",
                                "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2)
            return process
        except OSError:
            time.sleep(0.5)
    process.terminate()
    raise RuntimeError("the helpdesk did not start")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    frames: list[tuple[Image.Image, int]] = []
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 860})

        def snap(ms: int) -> None:
            page.wait_for_timeout(400)
            frames.append((Image.open(io.BytesIO(page.screenshot())).convert("RGB"), ms))

        # ---- before: the helpdesk without AI ----
        before = start(8711, Path(tmp) / "before.db", ai_on=False)
        try:
            page.goto("http://127.0.0.1:8711/")
            snap(2200)
            page.goto(f"http://127.0.0.1:8711/tickets/{LONG_THREAD}")
            page.screenshot(path=str(OUT / "before.png"), full_page=True)
            snap(2200)
        finally:
            before.terminate()
            before.wait(timeout=20)

        # ---- after: the same helpdesk with the AI features on ----
        # once after switching AI on: tag the tickets that came in before (like a business would)
        subprocess.run([sys.executable, "-m", "helpdesk.cli", "--db", str(Path(tmp) / "after.db"), "tag", "--all"],
                       cwd=ROOT, env={**os.environ, "AI_ENABLED": "true", "LLM_PROVIDER": "demo"}, check=True)
        after = start(8712, Path(tmp) / "after.db", ai_on=True)
        base = "http://127.0.0.1:8712"
        try:
            page.goto(base + "/")
            snap(2600)                                            # the same list with AI tags and sentiment
            page.goto(base + "/new")
            english = page.locator("#n-customer option", has_text="(en)").first.get_attribute("value")
            page.select_option("#n-customer", value=english)
            page.fill("#n-subject", NEW_TICKET[0])
            page.locator("#n-body").type(NEW_TICKET[1], delay=8)
            snap(1500)
            page.click("text=Create ticket")
            page.wait_for_selector("#ai-tags")
            snap(2600)                                            # the new ticket with its AI tags

            page.goto(f"{base}/tickets/{LONG_THREAD}")
            page.wait_for_selector(".summary")
            page.wait_for_selector(".similar-item")
            snap(2600)                                            # summary + similar tickets
            page.click("#suggest")
            page.wait_for_function("document.getElementById('reply-body').value.length > 20")
            page.locator("#reply-body").scroll_into_view_if_needed()
            snap(2600)                                            # the draft
            box = page.locator("#reply-body")
            box.click()
            page.keyboard.press("Control+End")
            for _ in range(3):  # up from the signature to the end of the draft's last sentence
                page.keyboard.press("ArrowUp")
            page.keyboard.press("End")
            page.keyboard.type(" I've also added a 10% voucher to your account for the trouble.", delay=25)
            snap(2200)                                            # the agent edits it
            page.screenshot(path=str(OUT / "screenshot.png"), full_page=True)

            page.goto(base + "/admin/ai?digest=1&day=2026-11-30")
            snap(3200)                                            # usage, cost, digest
        finally:
            after.terminate()
            after.wait(timeout=20)
        browser.close()

    images = [f.resize((1152, int(f.height * 1152 / f.width))) for f, _ in frames]
    palette = [im.quantize(colors=128, method=Image.Quantize.MEDIANCUT) for im in images]
    palette[0].save(OUT / "demo.gif", save_all=True, append_images=palette[1:], duration=[ms for _, ms in frames],
                    loop=0, optimize=True)
    print(f"Saved before.png, screenshot.png and demo.gif ({len(frames)} frames) in {OUT}")


if __name__ == "__main__":
    main()
