"""Run from the repository root with Playwright and Chrome installed."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright


def verify(url, token, folder):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page(viewport={"width": 1360, "height": 940})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.fill("#token", token)
        page.click("#login button")
        page.get_by_text("Continuity review", exact=True).wait_for()
        assert page.locator(".review").count() == 3
        assert "Improved" in page.locator("main").inner_text()
        with page.expect_download() as exported:
            page.get_by_role("button", name="Internal report").click()
        report = folder / "pilot.html"
        exported.value.save_as(report)
        for width in (1360, 1225, 1090, 820, 390, 340):
            page.set_viewport_size({"width": width, "height": 840})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        page.get_by_role("button", name="Open drill").last.click()
        page.get_by_text("Before and after", exact=True).wait_for()
        page.get_by_role("button", name="Previous run").click()
        page.get_by_text("Live lookup only", exact=True).wait_for()
        page.goto(report.as_uri())
        assert "Previous drill" in page.locator("main").inner_text()
        for width in (390, 1100):
            page.set_viewport_size({"width": width, "height": 820})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        assert not errors, errors
        browser.close()


def main():
    demo = subprocess.Popen([sys.executable, "-B", "scripts/demo.py", "--pilot"],
                            stdout=subprocess.PIPE, text=True)
    try:
        log = ""
        for line in demo.stdout:
            log += line
            if line.startswith("Private token file "):
                break
        url = re.search(r"Open (http://127[.]0[.]0[.]1:\d+/#continuity)", log)
        assert url, "Local pilot did not complete"
        token = Path(line.removeprefix("Private token file ").strip()).read_text()
        with tempfile.TemporaryDirectory() as tmp:
            verify(url[1], token, Path(tmp))
    finally:
        demo.terminate()
        demo.wait(timeout=20)


if __name__ == "__main__":
    main()
