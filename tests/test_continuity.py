"""Duration boundaries, failure classification and disconnected-operation review."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "charts/autonomyguard/app"), str(ROOT / "scripts")]

import continuity
import engine
import guard
import server
from test_app import profile
from test_pilot import request


def point(t, ok=True):
    return dict(phase="isolated", elapsed=t, witness={"down": True},
                checks=[dict(ok=ok, detail="HTTP probe") for _ in range(3)])


class Timing(unittest.TestCase):
    def test_invalid_limits(self):
        for gap in (False, 0, 4, "1"):
            with self.assertRaises(ValueError):
                engine.validate_profiles([dict(profile(), maxGap=gap)])
        for target in (False, 0, 4, "1"):
            p = profile()
            p["checks"][0]["target"] = target
            with self.assertRaises(ValueError):
                engine.validate_profiles([p])
        p = profile()
        p["witness"]["target"] = 1
        with self.assertRaises(ValueError):
            engine.validate_profiles([p])
        p = dict(profile(), mode="observe", maxGap=1)
        p.pop("witness")
        with self.assertRaises(ValueError):
            engine.validate_profiles([p])

    def test_gap_respects_earlier_targets_and_failures(self):
        p = dict(profile(), maxGap=1)
        p["checks"][0]["target"] = 1
        public = engine.public_profile(p)
        points = [point(0), point(1), point(3)]
        points[-1]["checks"][1]["ok"] = False
        results = engine.summarize(public, points)
        self.assertEqual([x["outcome"] for x in results], ["pass", "fail", "unknown"])
        self.assertTrue(results[-1]["samplingGap"])
        self.assertFalse(results[0]["samplingGap"])
        self.assertEqual(engine.summarize(public, [point(3)])[0]["outcome"], "unknown")
        self.assertEqual(engine.summarize(public, [point(0), point(1)])[1]["outcome"], "unknown")
        self.assertEqual(engine.summarize(public, [point(0, None), point(1)])[0]["outcome"], "unknown")

    def test_long_schedule_with_virtual_clock(self):
        # Exercise the real scheduler and witness state machine in virtual time.
        # This test is intentionally independent of wall-clock endurance.
        class Clock:
            t = 0

            def monotonic(self):
                return self.t

            def wait(self, seconds):
                self.t += seconds
                return False

        clock = Clock()
        p = dict(profile(), interval=60, target=259200, duration=259200, maxGap=90)
        p["checks"][1]["target"] = 86415
        record = {"profile": engine.public_profile(p), "samples": []}

        def http(check, timeout):
            isolated = record["phase"] in ("await_isolation", "isolated")
            down = isolated and check is p["witness"]
            return dict(ok=not down, status=503 if down else 200, detail="test")

        with patch.object(engine, "time", clock), patch.object(engine, "http_check", http):
            engine.execute(p, record, clock, lambda r: None)
        self.assertEqual(record["status"], "pass")
        times = [s["elapsed"] for s in record["samples"] if s["phase"] == "isolated"]
        self.assertEqual((times[0], times[-1]), (0, 259200))
        self.assertIn(86415, times)
        self.assertTrue(all(b - a <= 60 for a, b in zip(times, times[1:])))
        self.assertEqual(record["samples"][-1]["phase"], "recovery")

    def test_staging_gate(self):
        required = dict(critical=True, target=259200, lastHealthy=259200, outcome="pass")
        item = dict(profile="orders", mode="staging", duration=259200,
                    status="pass", ended=engine.now(), maxGap=90,
                    results=[required, dict(critical=False, target=60, outcome="fail")])

        def gate(**options):
            return guard.continuity_gate({"items": [{**item, **options}]}, "orders", 72, 60)[0]

        self.assertEqual(gate(), 0)
        self.assertEqual(gate(status="fail"), 1)
        for override in [
            dict(mode="lab"), dict(mode="relay"), dict(mode="observe"),
            dict(duration=259199), dict(maxGap=None), dict(status="invalid"),
            dict(status="missing"), dict(status="unknown"), dict(status="running"),
            dict(ended="2001-01-01T00:00:00Z"), dict(ended="2200-01-01T00:00:00Z"),
            dict(results=[]), dict(results=[dict(required, outcome="unknown")]),
            dict(results=[dict(required, lastHealthy=259199)]),
            dict(results=[dict(required, target=259199)]),
            dict(results=[dict(required, samplingGap=True)]),
        ]:
            self.assertEqual(gate(**override), 2, override)
        self.assertEqual(guard.continuity_gate({"items": [item, item]}, "orders", 72, 60)[0], 2)


class Review(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        p = dict(profile(), name="<script>untrusted</script>")
        normal = dict(profile(), id="normal", mode="observe")
        normal.pop("witness")
        plans = engine.lab_profiles(3, 1) + engine.validate_profiles([p, normal])
        self.app = server.Journal(Path(temp.name), plans)
        self.addCleanup(self.app.db.close)

    def test_config_improves_and_invalid_latest_does_not_fall_back(self):
        for enabled in (False, True):
            rid = self.app.start("lab-config", config_cache=enabled)
            self.app.worker.join(10)
            r = self.app.detail(rid)
            self.assertTrue(r["verified"])
            self.assertEqual(r["report"]["status"], "pass" if enabled else "fail")
            self.assertEqual(r["report"]["results"][1]["outcome"], "pass")
            self.assertEqual(r["report"]["latest"]["checks"][0]["detail"], "Live configuration")
        view = continuity.assess(self.app)
        items = {x["profile"]: x for x in view["items"]}
        self.assertNotIn("normal", items)
        self.assertEqual(items["external"]["status"], "missing")
        self.assertEqual(items["lab-config"]["comparison"][0]["change"], "improvement")
        body = continuity.render(view)
        self.assertIn(b"Previous drill", body)
        self.assertIn(b'class="strip"', body)
        self.assertNotIn(b"<script>", body)
        self.assertNotIn(b"svc.cluster.local", body)
        with self.app.db:
            self.app.db.execute("UPDATE runs SET mac='wrong' WHERE id=?", (rid,))
        item = next(i for i in continuity.assess(self.app)["items"] if i["profile"] == "lab-config")
        self.assertEqual(item["status"], "invalid")
        self.assertEqual(item["results"], [])

    def test_scope_and_binding(self):
        binding = dict(namespace="shop", kind="Deployment", workload="cart",
                       dependency="rules", dependencyKind="Host")
        guide = {**binding, "application": "cart"}
        self.assertTrue(continuity.matches_binding({"guide": guide}, binding))
        self.assertFalse(continuity.matches_binding({"guide": guide}, None))
        self.assertFalse(continuity.matches_binding({"guide": guide}, dict(binding, namespace="demo")))
        self.assertFalse(continuity.matches_binding({}, binding))

    def test_operator_only(self):
        import threading
        from functools import partial
        with server.Service(("127.0.0.1", 0), partial(server.Handler, self.app)) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                for path in ("/api/continuity", "/api/continuity/report"):
                    for role in ("viewer", "metrics"):
                        self.assertEqual(request(srv, self.app, role, path)[0], 403)
                    status, raw = request(srv, self.app, "operator", path)
                    self.assertEqual(status, 200)
                    if path.endswith("/report"):
                        self.assertIn(b"Internal", raw)
                    else:
                        self.assertEqual(len(json.loads(raw)["items"]), 4)
                self.assertIsNone(self.app.active)
                self.assertEqual(self.app.history(), [])
            finally:
                srv.shutdown()
