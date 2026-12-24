import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "charts/autonomyguard/app")
)
import engine
import guide
import reporting
import server


def request(srv, app, role, path, body=None):
    c = http.client.HTTPConnection(*srv.server_address, timeout=10)
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + app.roles[role].decode(),
    }
    c.request(
        "POST" if body is not None else "GET",
        path,
        json.dumps(body) if body is not None else None,
        headers,
    )
    res = c.getresponse()
    content = res.read()
    c.close()
    return res.status, content


class Pilot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        mockenv = patch.dict(os.environ, {}, clear=True)
        mockenv.start()
        self.addCleanup(mockenv.stop)
        self.profile = dict(
            id="issuer",
            name="Payment outage",
            dependency="issuer",
            interval=1,
            duration=3,
            target=3,
            grace=2,
            timeout=1,
            checks=[dict(name="Pay", url="http://orders.shop.svc.cluster.local/pay")],
            witness=dict(
                name="Witness", url="http://orders.shop.svc.cluster.local/witness"
            ),
        )
        self.app = server.Journal(
            self.home,
            engine.lab_profiles(3, 1) + engine.validate_profiles([self.profile]),
            "shop",
        )
        self.addCleanup(self.app.db.close)
        self.binding = dict(
            profile="issuer",
            namespace="shop",
            kind="Deployment",
            workload="orders",
            dependencyKind="Host",
            dependency="issuer.local",
        )
        self.app.planner = guide.Planner(self.app, [self.binding])
        self.plan = self.app.planner
        self.uid = "orders-v1"
        self.app.catalog.paths = ["/ready"]
        self.app.catalog.reader = self.kube
        self.app.discovery.data = dict(
            state="ready",
            namespace="shop",
            at="now",
            edges=[dict(source="orders", destination="issuer.local", requests=17)],
        )
        self.srv = server.Service(("127.0.0.1", 0), partial(server.Handler, self.app))
        threading.Thread(
            target=self.srv.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.http = partial(request, self.srv, self.app)

    def kube(self, path):
        kind = urlsplit(path).path.rsplit("/", 1)[1]
        meta = dict(name="orders", namespace="shop", uid=self.uid)
        if kind == "deployments" and self.uid:
            pod = dict(
                containers=[
                    dict(
                        image="test",
                        env=[dict(name="ORIGIN", value="https://issuer.local")],
                    )
                ]
            )
            return dict(
                items=[
                    dict(
                        metadata=meta,
                        spec=dict(
                            replicas=1,
                            template=dict(
                                metadata=dict(labels={"app": "orders"}), spec=pod
                            ),
                        ),
                        status=dict(availableReplicas=1),
                    )
                ]
            )
        if kind == "services":
            return dict(
                items=[
                    dict(
                        metadata=meta,
                        spec=dict(
                            selector={"app": "orders"},
                            clusterIP="10.0.0.1",
                            ports=[dict(name="http", port=8080)],
                        ),
                    )
                ]
            )
        return dict(items=[])

    def choice(self):
        row = next(
            a for a in self.plan.view()["applications"] if a["kind"] == "Deployment"
        )
        return dict(app=row["id"], edge=row["edges"][0]["id"], action="profile:issuer")

    def test_map_and_allowlist(self):
        a = self.plan.view()["applications"][-1]
        self.assertEqual(
            set(a["edges"][0]["evidence"]), {"Declared", "Configured", "Observed"}
        )
        self.assertEqual(len(a["services"]), 1)
        body = self.choice()
        body["action"] = "get:" + a["services"][0]["id"] + ":/ready"
        self.assertEqual(
            self.plan.prepare(body)["targets"],
            ["http://orders.shop.svc.cluster.local:8080/ready"],
        )
        for action in (
            "get:fake:/ready",
            body["action"] + "x",
            "profile:lab-identity",
            "profile:",
            "delete",
        ):
            with self.assertRaises(ValueError):
                self.plan.prepare({**body, "action": action})
        with self.assertRaises(ValueError):
            self.plan.prepare({**body, "url": "http://elsewhere"})
        self.assertEqual(
            self.plan.prepare({**body, "action": "status"})["profile"]["mode"],
            "observe",
        )

    def test_review_expiry_consent_and_replay(self):
        self.assertEqual(
            self.http("operator", "/api/runs", {"profile": "issuer"})[0], 409
        )
        token = self.plan.prepare(self.choice())["ticket"]
        with self.assertRaises(ValueError):
            self.plan.launch(dict(ticket=token, consent=False))
        with self.assertRaises(ValueError):
            self.plan.launch(dict(ticket=token, consent=True))
        token = self.plan.prepare(self.choice())["ticket"]
        with (
            patch.object(guide.time, "monotonic", return_value=float("inf")),
            self.assertRaises(ValueError),
        ):
            self.plan.launch(dict(ticket=token, consent=True))
        token = self.plan.prepare(self.choice())["ticket"]
        with patch.object(self.app, "start", return_value="started") as start:
            self.assertEqual(
                self.plan.launch(dict(ticket=token, consent=True)), "started"
            )
            self.assertEqual(start.call_args.args[2]["dependency"], "issuer.local")
            with self.assertRaises(ValueError):
                self.plan.launch(dict(ticket=token, consent=True))
            start.assert_called_once()

    def test_replaced_and_missing_target(self):
        token = self.plan.prepare(self.choice())["ticket"]
        self.uid = "orders-v2"
        with self.assertRaises(ValueError):
            self.plan.launch(dict(ticket=token, consent=True))
        self.uid = None
        summary = self.plan.view(True)
        self.assertTrue(summary["errors"])
        self.assertFalse(
            any(
                "issuer" in edge["profiles"]
                for a in summary["applications"]
                for edge in a["edges"]
            )
        )
        for binding in [
            [self.binding, self.binding],
            [dict(self.binding, namespace="wrong")],
        ]:
            with self.assertRaises(ValueError):
                guide.Planner(self.app, binding)

    def test_roles_reports_activity_and_integrity(self):
        for role in ["metrics", "viewer"]:
            for path, body in [
                ("/api/guide", None),
                ("/api/guide/plan", {}),
                ("/api/runs", {"profile": "lab-identity"}),
                ("/api/activity", None),
                ("/api/resources", None),
            ]:
                self.assertEqual(self.http(role, path, body)[0], 403)
        self.assertEqual(self.http("metrics", "/metrics")[0], 200)
        self.assertEqual(self.http("metrics", "/api/overview")[0], 403)
        self.assertEqual(self.http("viewer", "/metrics")[0], 403)
        self.assertEqual(
            json.loads(self.http("viewer", "/api/overview")[1])["role"], "viewer"
        )
        row = self.plan.view()["applications"][0]
        status, body = self.http(
            "operator",
            "/api/guide/plan",
            dict(
                app=row["id"], edge=row["edges"][0]["id"], action="profile:lab-identity"
            ),
        )
        self.assertEqual(status, 200)
        status, response = self.http(
            "operator",
            "/api/guide/start",
            dict(ticket=json.loads(body)["ticket"], consent=False),
        )
        self.assertEqual(status, 202)
        rid = json.loads(response)["id"]
        path = "/api/runs/" + rid
        self.assertEqual(self.http("viewer", path + "/stop", {})[0], 403)
        self.assertEqual(self.http("viewer", path + "/report")[0], 409)
        self.app.worker.join(10)
        self.assertEqual(self.http("viewer", path + "/internal-report")[0], 403)
        self.assertEqual(self.http("viewer", path + "/evidence")[0], 403)
        self.assertIn(
            b"Continuity target missed", self.http("viewer", path + "/report")[1]
        )
        self.assertIn(rid.encode(), self.http("operator", path + "/internal-report")[1])
        self.assertEqual(len(self.app.events()), 3)
        with self.app.db:
            self.app.db.execute("UPDATE runs SET mac='wrong'")
        for suffix in ["/report", "/internal-report", "/evidence"]:
            self.assertEqual(self.http("operator", path + suffix)[0], 409)

    def test_redaction(self):
        marker = "private<script>bad()</script>"
        p = dict(
            mode="observe",
            name=marker,
            dependency=marker,
            target=3,
            interval=1,
            duration=3,
        )
        c = dict(
            name=marker,
            critical=True,
            outcome="pass",
            firstFailure=None,
            lastHealthy=3,
            observations=4,
            reason=marker,
        )
        doc = dict(
            verified=True,
            report=dict(
                profile=p,
                results=[c],
                status="pass",
                started=marker,
                cluster=marker,
                id=marker,
                phase="complete",
            ),
        )
        out = reporting.render(doc)
        self.assertNotIn(b"private", out)
        self.assertIn(b"Check 01", out)
        self.assertIn(b"Not applicable", out)
        self.assertIn(b"private&lt;script&gt;", reporting.render(doc, True))
        self.assertNotIn(b"<script>", reporting.render(doc, True))
        with self.assertRaises(ValueError):
            reporting.render(dict(doc, verified=False))

    def test_existing_two_key_secret(self):
        folder = self.home / "keys"
        folder.mkdir()
        for key in ["evidence.key", "access-token"]:
            (folder / key).write_bytes((self.home / key).read_bytes())
        with patch.dict(os.environ, {"AG_SECRET_DIR": str(folder)}):
            other = server.Journal(self.home / "old", engine.lab_profiles())
            self.addCleanup(other.db.close)
            self.assertEqual(set(other.roles), {"operator"})
            (folder / "viewer-token").write_bytes(self.app.token)
            with self.assertRaises(ValueError):
                server.Journal(self.home / "dup", engine.lab_profiles())
