"""Run a disposable loopback demo. No cluster, Helm, network services or third-party packages required."""

import argparse
import os
import signal
import sys
import tempfile
import threading
from functools import partial
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "charts/autonomyguard/app")
)
import engine
import continuity
import server


def pilot(app):
    # Change the disposable client, keeping the probe contract and timings fixed.
    for pid, cache, expected in [
        ("lab-identity", True, ["fail", "fail", "pass"]),
        ("lab-artifact", True, ["pass", "fail", "pass"]),
        ("lab-config", False, ["fail", "pass"]),
        ("lab-config", True, ["pass", "pass"]),
    ]:
        title = app.profiles[pid]["name"]
        if pid == "lab-config":
            title += " · " + ("with local copy" if cache else "live lookup only")
        print("Running", title, flush=True)
        rid = app.start(pid, config_cache=cache)
        app.worker.join()
        doc = app.detail(rid)
        r = doc["report"]
        if (not doc["verified"] or r["phase"] != "complete"
                or [x["outcome"] for x in r["results"]] != expected):
            raise RuntimeError(f"{title} did not match the lab scenario. {r['message']}")
        if pid == "lab-config" and cache and (
            not r["comparison"] or r["comparison"][0]["change"] != "improvement"
        ):
            raise RuntimeError("The configuration retest did not show an improvement")
        print("  " + " · ".join(f"{c['name']} {c['outcome']}" for c in r["results"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="Run the three local scenarios and a configuration retest")
    parser.add_argument("--out", type=Path, help="Run the pilot, write a new offline HTML report and exit")
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error("Choose a new report filename")
    run_pilot = args.pilot or args.out is not None
    os.umask(0o077)
    for name in list(os.environ):
        if name.startswith("AG_"):
            del os.environ[name]
    with tempfile.TemporaryDirectory(prefix="ag-demo-") as directory:
        profiles = engine.lab_profiles(6, 3) if run_pilot else engine.lab_profiles()
        app = server.Journal(Path(directory), profiles)
        if run_pilot:
            try:
                pilot(app)
                if args.out:
                    body = continuity.render(continuity.assess(app))
                    with args.out.open("xb") as file:
                        file.write(body)
                    print("Saved", args.out.resolve())
                    app.db.close()
                    return
            except BaseException:
                if app.active:
                    app.active[1].set()
                if app.worker:
                    app.worker.join()
                app.db.close()
                raise
        with server.Service(("127.0.0.1", 0), partial(server.Handler, app)) as srv:

            def stop(*_):
                app.stopping = True
                if app.active:
                    app.active[1].set()
                threading.Thread(target=srv.shutdown, daemon=True).start()

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            print("AutonomyGuard", server.VERSION, "· Disposable local demo")
            page = "continuity" if run_pilot else "guide"
            print(f"Open http://127.0.0.1:{srv.server_address[1]}/#{page}")
            if sys.stdout.isatty():
                print("Private sign-in token (hide your terminal while presenting)")
                print(app.token.decode())
            else:
                print("Private token file", Path(directory) / "access-token")
            if not run_pilot:
                print("Choose Identity outage, review the plan and start the drill.")
            print(
                "Save your report before pressing Ctrl+C. Session data will be removed.",
                flush=True,
            )
            srv.serve_forever()
            if app.worker:
                app.worker.join(12)
            app.discovery.stop.set()
            app.db.close()


if __name__ == "__main__":
    main()
