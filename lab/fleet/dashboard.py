"""Validate the large offline HTML report in the runner's installed browser."""
from pathlib import Path
import sys
import shutil
from playwright.sync_api import sync_playwright


def verify(path):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
        page = browser.new_page(viewport={"width":1250,"height":810})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(path.resolve().as_uri())
        counter = page.locator("#counter")
        assert counter.inner_text() == "1–40 of 300"
        page.locator("#checks").click()
        assert counter.inner_text() == "1–40 of 150000"
        page.select_option("#status","fail")
        assert page.locator("#body tr").count() == 15
        page.fill("#search","fixture-0001")
        assert page.locator("#body tr").count() == 1
        page.click("#clusters")
        page.select_option("#status","unknown")
        assert page.locator("#body tr").count() == 15
        page.select_option("#status","")
        page.click("#next")
        assert counter.inner_text() == "41–80 of 300"
        page.set_viewport_size({"width":384,"height":820})
        assert page.evaluate("document.documentElement.scrollWidth") <= 384
        assert not errors,errors
        print("PASS offline report search, filters, pagination and narrow layout")
        browser.close()


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
