import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "charts/autonomyguard/app"), str(ROOT / "scripts")]
import engine
import fixture
import guard
import inventory
import server


def serve(srv):
    threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
    return srv


def close(srv):
    srv.shutdown()
    srv.server_close()


def profile(host="app.ag-test.svc.cluster.local"):
    prefix = "http://" + host
    return dict(
        id="external",
        name="Staging",
        dependency="Origin",
        interval=1,
        duration=3,
        target=3,
        grace=2,
        timeout=1,
        witness=dict(name="Control", url=prefix + "/witness"),
        checks=[
            dict(name="Fresh", url=prefix + "/fresh"),
            dict(name="Cache", url=prefix + "/cached"),
            dict(name="Health", url=prefix + "/live", contains="available"),
        ],
    )


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        os.environ.pop("AG_SECRET_DIR", None)

    def test_validation(self):
        self.assertEqual(len(engine.validate_profiles([profile()])), 1)
        for host in [
            "example.org",
            "127.0.0.1",
            "1.2.3.4",
            "foo:pw@service.ns.svc.cluster.local",
            "svc.ns.svc.cluster.local?secret=1",
            "169.254.169.254",
        ]:
            with self.assertRaises(ValueError):
                engine.validate_profiles([profile(host)])
        for k, v in [
            ("id", "lab-root"),
            ("duration", 1),
            ("interval", 0),
            ("checks", []),
            ("target", 5),
        ]:
            p = profile()
            p[k] = v
            with self.assertRaises(ValueError):
                engine.validate_profiles([p])
        with self.assertRaises(ValueError):
            engine.validate_profiles([profile(), profile()])

    def test_inventory(self):
        workload = {
            "metadata": {"name": "api"},
            "spec": {
                "template": {
                    "spec": {
                        "containers": [
                            {
                                "image": "registry.test:5443/team/api",
                                "env": [
                                    {
                                        "value": "https://name:hidden@service.test/path?q=hidden"
                                    },
                                    {
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "mapping",
                                                "key": "hidden",
                                            }
                                        }
                                    },
                                ],
                            }
                        ],
                        "volumes": [{"configMap": {"name": "settings"}}],
                    }
                }
            },
        }

        def reader(path):
            if "daemonsets" in path:
                raise PermissionError()
            if "deployments" in path:
                return {"items": [workload]}
            return {"items": []}

        data = inventory.discover("stage", reader)
        self.assertEqual(data["state"], "partial")
        self.assertNotIn("hidden", json.dumps(data))
        self.assertEqual(
            {x["name"] for x in data["workloads"][0]["targets"]},
            {"registry.test:5443", "service.test", "mapping", "settings", "default"},
        )
        self.assertEqual(inventory.discover()["state"], "disabled")

    def test_regression(self):
        p = {"interval": 1}

        def result(a, b):
            return {
                "profile": p,
                "results": [{"name": "x", "outcome": a, "firstFailure": b}],
            }

        self.assertEqual(
            server.compare(result("fail", 0), result("pass", None))[0]["change"],
            "regression",
        )
        self.assertEqual(
            server.compare(result("fail", 1), result("fail", 4))[0]["change"], "earlier"
        )

    def test_http_and_lab(self):
        app = server.Journal(self.home, engine.lab_profiles(3, 1))
        self.addCleanup(app.db.close)
        srv = serve(server.Service(("127.0.0.1", 0), partial(server.Handler, app)))
        self.addCleanup(close, srv)

        def request(path, body=None, token=True):
            c = http.client.HTTPConnection(*srv.server_address, timeout=5)
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + app.token.decode()
            c.request(
                "POST" if body is not None else "GET",
                path,
                json.dumps(body) if body is not None else None,
                headers,
            )
            res = c.getresponse()
            data = res.read()
            c.close()
            return res.status, data

        self.assertEqual(request("/healthz", token=False)[0], 200)
        for path in ("/api/inventory", "/api/overview", "/metrics"):
            self.assertEqual(request(path, token=False)[0], 401)
        self.assertEqual(request("/api/runs", {"profile": "missing"})[0], 404)
        self.assertEqual(request("/api/runs", {"url": "http://example.org"})[0], 404)
        rid = json.loads(request("/api/runs", {"profile": "lab-identity"})[1])["id"]
        self.assertEqual(request("/api/runs", {"profile": "lab-artifact"})[0], 409)
        self.assertEqual(request("/api/runs/" + rid + "/evidence")[0], 409)
        app.worker.join(10)
        doc = json.loads(request("/api/runs/" + rid + "/evidence")[1])
        self.assertTrue(doc["verified"])
        self.assertTrue(guard.verify(doc, app.key))
        self.assertFalse(guard.verify(doc, b"invalid"))
        self.assertEqual(doc["report"]["phase"], "complete")
        self.assertEqual(
            [x["outcome"] for x in doc["report"]["results"]], ["fail", "fail", "pass"]
        )
        self.assertEqual(doc["report"]["results"][0]["reason"], "Lease expired")
        doc["report"]["samples"][0]["checks"][0]["ok"] = False
        self.assertFalse(guard.verify(doc, app.key))
        self.assertIn(b"autonomyguard_first_failure_seconds", request("/metrics")[1])
        with app.db:
            app.db.execute(
                "UPDATE samples SET point=replace(point,'Lease expired','changed') WHERE id=?",
                (rid,),
            )
        self.assertFalse(app.detail(rid)["verified"])

    def test_artifact_repeated_and_cli(self):
        app = server.Journal(self.home, engine.lab_profiles(3, 2))
        self.addCleanup(app.db.close)
        srv = serve(server.Service(("127.0.0.1", 0), partial(server.Handler, app)))
        self.addCleanup(close, srv)
        for i in [0, 1]:
            output = self.home / f"{i}.json"
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/guard.py"),
                    "--port",
                    str(srv.server_address[1]),
                    "run",
                    "lab-artifact",
                    "--gate",
                    "regression",
                    "--out",
                    str(output),
                ],
                env={**os.environ, "AG_TOKEN": app.token.decode()},
                timeout=12,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2 if i == 0 else 0, result.stderr)
            doc = json.loads(output.read_text())
            self.assertEqual(
                [r["outcome"] for r in doc["report"]["results"]],
                ["pass", "fail", "pass"],
            )
            self.assertTrue(guard.verify(doc, app.key))
            if i:
                self.assertEqual(len(doc["report"]["comparison"]), 3)

    def test_restart_and_cancel(self):
        app = server.Journal(self.home, engine.lab_profiles(4, 2))
        rid = app.start("lab-identity")
        app.stop(rid)
        app.worker.join(5)
        self.assertEqual(app.detail(rid)["report"]["status"], "cancelled")
        with app.db:
            app.db.execute("UPDATE runs SET mac=NULL")
        app.db.close()
        again = server.Journal(self.home, engine.lab_profiles())
        self.addCleanup(again.db.close)
        self.assertEqual(again.token, app.token)
        self.assertEqual(again.detail(rid)["report"]["phase"], "interrupted")
        self.assertEqual(again.detail(rid)["report"]["status"], "unknown")

    def test_no_outage(self):
        p = profile()
        p["grace"] = 1
        rec = {"profile": engine.public_profile(p), "samples": []}
        with patch.object(
            engine, "http_check", return_value={"ok": True, "status": 200}
        ):
            engine.execute(p, rec, threading.Event(), lambda rec: None)
        self.assertEqual(rec["status"], "unknown")
        self.assertIn("No verified isolation", rec["message"])

    def test_bad_baseline(self):
        p = profile()
        rec = {"profile": engine.public_profile(p), "samples": []}
        with patch.object(engine, "http_check", side_effect=TimeoutError):
            engine.execute(p, rec, threading.Event(), lambda rec: None)
        self.assertEqual(rec["status"], "unknown")
        self.assertIn("Baseline failed", rec["message"])

    def test_staging_real_http(self):
        origin = serve(fixture.service("127.0.0.1", 0, None))
        port = origin.server_port
        client = serve(fixture.service("127.0.0.1", 0, "127.0.0.1", port, ttl=1))
        self.addCleanup(close, client)
        p = profile("127.0.0.1:" + str(client.server_port))
        rec = {"profile": engine.public_profile(p), "samples": []}
        stopped = False

        def stage(current):
            nonlocal stopped, origin
            if current["phase"] == "await_isolation" and not stopped:
                close(origin)
                stopped = True
            if current["phase"] == "await_recovery" and stopped:
                origin = serve(fixture.service("127.0.0.1", port, None))
                stopped = False

        try:
            engine.execute(p, rec, threading.Event(), stage)
            self.assertEqual(rec["status"], "fail")
            self.assertEqual(rec["phase"], "complete")
            self.assertEqual(
                [r["outcome"] for r in rec["results"]], ["fail", "fail", "pass"]
            )
            self.assertTrue(all(c["ok"] for c in rec["latest"]["checks"]))
        finally:
            if not stopped:
                close(origin)

    def test_fixture_selector(self):
        from argparse import Namespace

        with self.assertRaises(ValueError):
            guard.Fixture(Namespace(namespace="default", context="a", release="guard"))
        test = guard.Fixture(
            Namespace(namespace="ag-lab-demo", context="a", release="guard")
        )
        with patch.object(test, "kubectl") as cmd:
            test.isolate("abcdef")
            manifest = json.loads(cmd.call_args.kwargs["body"])
            self.assertEqual(
                manifest["spec"]["podSelector"]["matchLabels"][
                    "autonomyguard.io/fixture"
                ],
                "guard-ag-client",
            )
            self.assertEqual(manifest["spec"]["policyTypes"], ["Egress"])
            test.restore()
            self.assertIn("ag-drill-abcdef", cmd.call_args.args)
            self.assertIsNone(test.policy)


if __name__ == "__main__":
    unittest.main()
