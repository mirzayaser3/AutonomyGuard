"""Browser integration for the real console API, synthetic Kubernetes inventory."""
import json
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
import time
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "charts/autonomyguard-console/app"))
import hub
from console_demo import build


def snapshot():
    start = int(time.time()) - 6
    sites = []
    for i in range(300):
        rows = [["shop" if n%2==0 else "payments", "Deployment", "service-%03d"%n, "%032x"%n,
                 "degraded" if i==1 and n==2 else "ready"] for n in range(500)]
        sites.append(dict(id="%032x"%i,name="site-%03d"%i,at=start,rows=rows,error=""))
    return dict(version=1,started=start,sites=sites)


def verify():
    store = hub.Store()
    doc = snapshot()
    store.replace(json.dumps(doc).encode())
    viewer = secrets.token_hex(24)
    with hub.HTTP(("127.0.0.1",0),store,viewer,secrets.token_hex(24),300) as server, \
            tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        browser = pw.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
        page = browser.new_page(viewport={"width":1350,"height":920})
        errors = []
        page.on("pageerror",lambda e: errors.append(str(e)))
        page.goto("http://127.0.0.1:"+str(server.server_port))
        page.fill("#key",viewer)
        page.click("#gate button")
        page.wait_for_selector("#workspace")
        page.check("#allSites")
        assert "150,000" in page.inner_text("#appMatches")
        page.check("#allApps")
        assert "150,000" in page.inner_text("#summary")
        page.click("#review")
        page.wait_for_selector("#report[open]")
        assert "Degraded" in page.inner_text("#outcome")
        page.click("#close")
        page.click("#clearSites")
        page.fill("#siteSearch","site-00")
        page.check("#allSites")
        page.fill("#query","service-002")
        page.check("#allApps")
        assert "10 applications" in page.inner_text("#summary")
        page.click("#nextApp")
        assert "site-009" in page.inner_text("#apps")
        page.uncheck("#apps input")
        page.fill("#query","service-014")
        page.locator("#apps input").first.check()
        assert "10 applications" in page.inner_text("#summary")
        with page.expect_download() as save:
            page.click("#save")
        path = Path(tmp)/"scope.json"
        save.value.save_as(path)
        page.click("#clearSites")
        page.set_input_files("#file",path)
        page.locator('#summary').filter(has_text='10 applications').wait_for()
        page.click("#review")
        page.wait_for_selector("#report[open]")
        assert "incomplete" in page.inner_text("#outcome")
        page.click("#close")
        page.fill("#siteSearch","site-009")
        page.locator("#sites input").first.uncheck()
        page.click("#review")
        page.wait_for_selector("#report[open]")
        assert "Degraded" in page.inner_text("#outcome")
        page.click("#close")
        doc["started"]+=1
        for site in doc["sites"]:
            site["at"]+=1
        doc["sites"][1]["rows"][2][3]="f"*32
        store.replace(json.dumps(doc).encode())
        page.click("#review")
        page.wait_for_selector("#report[open]")
        assert "incomplete" in page.inner_text("#outcome")
        with page.expect_download() as result:
            page.click("#download")
        result.value.save_as(path)
        report = json.loads(path.read_text())
        assert report["stats"]==dict(ready=9,unknown=1,degraded=0),report["stats"]
        assert viewer not in path.read_text()
        page.click("#close")
        page.set_viewport_size({"width":375,"height":812})
        assert page.evaluate("document.documentElement.scrollWidth")<=375
        page.click("#leave")
        page.wait_for_selector("#gate")
        demo = Path(tmp)/"demo.html"
        build(demo)
        page.goto(demo.as_uri())
        page.wait_for_selector("#workspace")
        assert "1,500" in page.inner_text("#appMatches")
        page.check("#allSites")
        page.fill("#query","checkout-api")
        page.check("#allApps")
        assert "300 applications" in page.inner_text("#summary")
        page.click("#review")
        page.wait_for_selector("#report[open]")
        assert "Synthetic" in page.inner_text("#reportTime")
        assert not errors,errors
        print("PASS 300 x 500 browser selection, paging, scope restore, replacement, export and mobile layout")
        browser.close()
        server.shutdown()


if __name__ == "__main__":
    verify()
