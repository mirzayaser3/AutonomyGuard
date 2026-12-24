"""Opt-in local checks for the 0.6 application, no Kubernetes credentials needed."""

import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "charts/autonomyguard/app"), str(ROOT / "scripts")]
import engine
import guard
import insights
import relay
import server


def profile(mode="observe"):
    return engine.validate_profiles(
        [
            dict(
                id="catalog" if mode == "observe" else "relay-outage",
                mode=mode,
                name="Catalog",
                dependency="Origin",
                duration=2,
                target=2,
                interval=1,
                timeout=2,
                checks=[
                    dict(
                        name="page",
                        url="http://catalog.shop.svc.cluster.local/view",
                        maxLatencyMs=500,
                    )
                ],
            )
        ]
    )[0]


class Preview(unittest.TestCase):
    def test_observe(self):
        p = profile()
        rec = dict(profile=engine.public_profile(p), samples=[])
        with patch.object(
            engine, "http_check", return_value=dict(ok=True, detail="HTTP 200")
        ):
            engine.execute(p, rec, threading.Event(), lambda r: None)
        self.assertEqual(rec["status"], "pass")
        self.assertTrue(
            all(
                s["phase"] == "observation" and s["witness"]["ok"] is None
                for s in rec["samples"]
            )
        )
        self.assertNotIn("isolatedAt", rec)
        self.assertIsNotNone(rec["results"][0]["peakMs"])
        with self.assertRaises(ValueError):
            engine.validate_profiles([{**p, "mode": "staging"}])

    def test_graph(self):
        def row(n):
            return dict(
                metric=dict(
                    source_workload="catalog", destination_service="rates.example.com"
                ),
                value=[0, n],
            )

        doc = dict(
            status="success",
            data=dict(resultType="vector", result=[row("3.4"), row("0"), row("NaN")]),
        )
        self.assertEqual(
            insights.parse_edges(doc),
            [dict(source="catalog", destination="rates.example.com", requests=3.4)],
        )
        with self.assertRaises(ValueError):
            insights.Discovery("http://prometheus.example.com", "shop")

    def test_gate(self):
        for url in [
            "http://example.org",
            "https://a:b@example.org/file",
            "https://example.org?token=q",
            "https://example.org:8443/path",
        ]:
            with self.assertRaises(ValueError):
                relay.Relay(url)
        gate = relay.Relay("https://example.org/public")
        gate.isolate(5)
        self.assertEqual(gate.serve()[0], 503)
        self.assertEqual(gate.stats()["blocked"], 1)
        with patch.object(relay.time, "monotonic", return_value=gate.until + 1):
            self.assertFalse(gate.stats()["active"])
        gate.restore()
        self.assertFalse(gate.stats()["active"])

    def test_relay_requires_traffic(self):
        p = profile("relay")
        gate = relay.Relay("https://example.org/public")
        rec = dict(profile=engine.public_profile(p), samples=[])
        with patch.object(
            engine, "http_check", return_value=dict(ok=True, detail="HTTP 200")
        ):
            engine.execute(p, rec, threading.Event(), lambda r: None, gate)
        self.assertEqual(rec["status"], "unknown")
        self.assertFalse(gate.stats()["active"])

    def test_relay_end_to_end_and_integrity(self):
        p = profile("relay")
        gate = relay.Relay("https://example.org/public")

        def check(c, timeout):
            if gate.stats()["active"]:
                return dict(ok=False, detail=str(gate.serve()[0]))
            with gate.lock:
                gate.success += 1
            return dict(ok=True, detail="HTTP 200")

        with tempfile.TemporaryDirectory() as home:
            app = server.Journal(Path(home), [p], relay=gate)
            with patch.object(engine, "http_check", side_effect=check):
                rid = app.start(p["id"])
                app.worker.join(10)
            doc = app.detail(rid)
            self.assertTrue(doc["verified"])
            self.assertEqual(doc["report"]["status"], "fail")
            self.assertGreater(doc["report"]["relay"]["blocked"], 0)
            self.assertTrue(doc["report"]["advice"])
            snap = app.snapshot()
            self.assertEqual(snap["results"][0]["status"], "fail")
            self.assertNotIn("example.org", json.dumps(snap))
            self.assertNotIn(app.token.decode(), json.dumps(snap))
            app.db.execute("UPDATE runs SET mac='broken'")
            self.assertEqual(app.snapshot()["results"][0]["status"], "invalid")
            app.db.close()

    def test_fleet(self):
        def site(signature="same", status="pass", age=0):
            return dict(
                results=[
                    dict(
                        profile="catalog",
                        signature=signature,
                        status=status,
                        verified=True,
                        ended=(
                            datetime.now(timezone.utc) - timedelta(seconds=age)
                        ).isoformat(),
                    )
                ]
            )

        for member, expected in [
            (site(), "pass"),
            (site(status="fail"), "fail"),
            (site("other"), "incomplete"),
            (site(age=500), "incomplete"),
            (dict(results=[]), "incomplete"),
        ]:
            self.assertEqual(guard.assess([site(), member], "catalog", 60), expected)
