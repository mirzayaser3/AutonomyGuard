"""Run a disposable loopback demo. No cluster, Helm, network services or third-party packages required."""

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
import server


def main():
    os.umask(0o077)
    for name in list(os.environ):
        if name.startswith("AG_"):
            del os.environ[name]
    with tempfile.TemporaryDirectory(prefix="ag-demo-") as directory:
        app = server.Journal(Path(directory), engine.lab_profiles())
        with server.Service(("127.0.0.1", 0), partial(server.Handler, app)) as srv:

            def stop(*_):
                app.stopping = True
                if app.active:
                    app.active[1].set()
                threading.Thread(target=srv.shutdown, daemon=True).start()

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            print("AutonomyGuard", server.VERSION, "· Disposable local demo")
            print("Open http://127.0.0.1:" + str(srv.server_address[1]) + "/#guide")
            if sys.stdout.isatty():
                print("Private sign-in token (hide your terminal while presenting)")
                print(app.token.decode())
            else:
                print("Private token file", Path(directory) / "access-token")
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
