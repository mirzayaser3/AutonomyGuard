"""Contract tests for bounded observations, coverage and reporting."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fleet

def site(i):
    return dict(id=f"c-{i}", context=f"c-{i}", serverHash=fleet.digest(i))


def config(n=2):
    return dict(sites=[site(i) for i in range(n)], namespaces=["shop"], labels={"team": "red"},
                minimum=1, agentNamespace="autonomyguard", agentService="guard-ag")


def agent(count):
    """Simulated inventory and verified observation responses."""
    calls = []
    items = [dict(namespace="shop", kind="Service", labels={"team": "red"},
                  name=f"app-{i:04d}", id=f"{i:032x}", http="http://app.shop.svc.cluster.local:80")
             for i in range(count)]

    def api(path, body=None):
        if path == "snapshot":
            return dict(schema="autonomyguard.site/v1", installation="a"*32)
        if path == "resources/refresh":
            return dict(state="ready", errors=[], httpPaths=["/ready"], items=items)
        if path == "assess":
            calls.append(body)
            return {"id": f"{len(calls):016x}"}
        if path.startswith("runs/"):
            req = calls[-1]
            return dict(verified=True, report=dict(
                phase="complete", status="pass", id=path[5:], installation="a"*32,
                profile=dict(mode="observe", source="http" if req["httpPath"] else "status",
                             duration=30, dependency=req["httpPath"] or "Kubernetes API"),
                results=[dict(resourceId=x, outcome="pass") for x in req["ids"]]))
        raise AssertionError(path)
    return api, calls, items


class TestFleet(unittest.TestCase):
    def test_batched_windows(self):
        for path, count, windows in [("", 305, [100, 100, 100, 5]), ("/ready", 17, [8, 8, 1])]:
            api, calls, _ = agent(count)
            approved = fleet.plan(api, config(), path)
            with patch.object(fleet.STOP, "wait"):
                data = fleet.assess(api, config(), dict(path=path, duration=30), approved, lambda x: None)
            self.assertEqual(len(data["rows"]), count)
            self.assertEqual([len(v["ids"]) for v in calls], windows)

    def test_no_drift(self):
        api, calls, items = agent(1)
        approved = fleet.plan(api, config(), "/ready")
        items[0]["id"] = "b" * 32
        with self.assertRaises(fleet.Problem):
            fleet.assess(api, config(), dict(path="/ready", duration=30), approved, lambda x: None)
        self.assertFalse(calls)

    def test_plan_rejects_empty_partial_unapproved(self):
        for n, path in [(0, ""), (1, "/admin")]:
            with self.assertRaises(fleet.Problem):
                fleet.plan(agent(n)[0], config(), path)
        api = agent(1)[0]
        with self.assertRaises(fleet.Problem):
            fleet.plan(lambda p: api(p) if p == "snapshot" else dict(state="partial"), config(), "")

    def test_duplicate_context_and_changed_server(self):
        c = config()
        mapping = {s["context"]:s["serverHash"] for s in c["sites"]}
        fleet.selection(c, mapping)
        with self.assertRaises(fleet.Problem):
            fleet.selection(c, {})
        c["sites"].append(c["sites"][0])
        with self.assertRaises(fleet.Problem):
            fleet.selection(c, mapping)

    def test_no_repeat_on_uncertain_submission(self):
        api, _, _ = agent(1)
        calls = []
        def broken(path, body=None):
            if body is not None:
                calls.append(body)
                raise TimeoutError()
            return api(path)
        with self.assertRaises(TimeoutError):
            fleet.assess(broken, config(), dict(path="",duration=30),
                         fleet.plan(api,config(),""), lambda x: None)
        self.assertEqual(len(calls), 1)

    def test_unverified_or_incomplete_evidence(self):
        api, _, _ = agent(2)
        for flag in (False, True):
            def broken(path, body=None):
                d = api(path,body)
                if path.startswith("runs/"):
                    if flag:
                        d["report"]["results"].pop()
                    else:
                        d["verified"] = False
                return d
            with patch.object(fleet.STOP,"wait"), self.assertRaises(fleet.Problem):
                fleet.assess(broken,config(),dict(path="",duration=30),
                             fleet.plan(api,config(),""),lambda x:None)

    def test_canary_and_partial(self):
        with tempfile.TemporaryDirectory() as d:
            rows = fleet.execute(config(21)["sites"], lambda s: dict(rows=[["x","fail"]]),
                                 8,0,Path(d),True)
            self.assertEqual(len(list(Path(d).iterdir())),1)
            self.assertEqual(fleet.verdict(rows),2)
            self.assertEqual(rows[1]["error"],"Not started")

    def test_missing_stale_and_duplicate(self):
        with self.assertRaises(fleet.Problem):
            fleet.collect(lambda _:dict(schema="autonomyguard.site/v1",installation="a"*32,
                                        results=[]), "test", 60)
        items = [dict(installation="a"*32,status="pass") for _ in range(2)]
        self.assertEqual(fleet.verdict(items),2)
        with self.assertRaises(fleet.Problem):
            fleet.collect(lambda _:dict(schema="autonomyguard.site/v1",installation="a"*32,
                         results=[dict(profile="test", status="pass",verified=True,
                                       signature="b"*64,ended="2001-01-01T00:00:00+00:00")]),"test",60)

    def test_paginated_scan(self):
        calls = []
        def response(args, timeout):
            q = args[-1]
            calls.append(q)
            if "endpointslices" in q:
                return dict(metadata={},items=[dict(metadata=dict(namespace="shop",
                    labels={"kubernetes.io/service-name":"s1"}, ownerReferences=[dict(kind="Service",uid="s1")]),
                    endpoints=[dict(conditions=dict(ready=True),addresses=["127.0.0.1"])])])
            second = "continue=next" in q
            name = "s2" if second else "s1"
            return dict(metadata={"continue":"" if second else "next"},
                        items=[dict(metadata=dict(namespace="shop", name=name, uid=name, labels={"team":"red"}),
                                    spec=dict(selector={"app":name}))])
        with patch.object(fleet,"kubectl",response):
            doc=fleet.scan(site(0),config())
        self.assertEqual(len(calls),3)
        self.assertEqual(doc["rows"],[["shop/s1","pass"],["shop/s2","fail"]])

    def test_digest_and_expiration(self):
        c = config(1)
        p = dict(command="plan", schema=fleet.SCHEMA, exit=0, inventory=fleet.digest(c),
                 spec={"path":"","duration":30}, started=fleet.now(),
                 sites=[dict(id="c-0",status="pass",**fleet.plan(agent(1)[0],c,""))])
        original = fleet.digest(p)
        fleet.validate_plan(p,c,original)
        p["spec"]["duration"]=60
        with self.assertRaises(fleet.Problem):
            fleet.validate_plan(p,c,original)
        p["started"]="2001-01-01T00:00:00+00:00"
        with self.assertRaises(fleet.Problem):
            fleet.validate_plan(p,c,fleet.digest(p))

    def test_bounded_failure_isolation(self):
        lock = threading.Lock()
        count = peak = 0
        def work(s):
            nonlocal count,peak
            with lock:
                count += 1
                peak = max(count,peak)
            time.sleep(.002)
            with lock:
                count -= 1
            if s["id"]=="c-1":
                raise OSError("private-token")
            return dict(rows=[["app","pass"]])
        with tempfile.TemporaryDirectory() as d:
            items=fleet.execute(config(40)["sites"],work,3,0,Path(d))
        self.assertLessEqual(peak,3)
        self.assertEqual(len(items),40)
        self.assertEqual(fleet.verdict(items),2)
        self.assertNotIn("private-token",json.dumps(items))

    def test_html_escapes_data(self):
        html=fleet.fleet_report.render({"name":"</script><img src=x>"})
        self.assertNotIn("<img",html)


class TestInstall(unittest.TestCase):
    def test_scoped_plan_and_single_use(self):
        import argparse
        import onboard
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            cfg=config()
            inventory=root/"inventory.json"
            fleet.write(inventory,cfg)
            plan=root/"plan.json"
            args=argparse.Namespace(action="plan",inventory=inventory,out=plan,
                    secret="keys",http_path=["/ready"],image_digest="",workers=2)
            contexts={s["context"]:s["serverHash"] for s in cfg["sites"]}
            with patch.object(fleet,"contexts",return_value=contexts),patch.object(onboard.sp,"run") as call:
                self.assertEqual(onboard.execute(args),0)
                call.assert_not_called()
                saved=json.loads(plan.read_text())
                self.assertEqual(saved["values"]["inventory"]["namespaces"],["shop"])
                self.assertFalse(saved["values"]["relay"]["enabled"])
                args.action="install"
                args.plan=plan
                args.approve="bad"
                args.out=root/"bad"
                with self.assertRaises(fleet.Problem):
                    onboard.execute(args)
                call.assert_not_called()
                args.approve=fleet.digest(saved)
                args.out=root/"good"
                call.return_value.returncode=0
                self.assertEqual(onboard.execute(args),0)
                self.assertEqual(call.call_count,2)
                for invocation in call.call_args_list:
                    cmd=invocation.args[0]
                    self.assertEqual(cmd[:3],["helm","install","guard"])
                    self.assertIn("--kube-context",cmd)
                    self.assertIn("--atomic",cmd)
                args.out=root/"replay"
                with self.assertRaises(FileExistsError):
                    onboard.execute(args)
                self.assertEqual(call.call_count,2)

    def test_settings_forbid_arbitrary_paths(self):
        import onboard
        with self.assertRaises(fleet.Problem):
            onboard.settings(config(),"keys",["https://example.org"],"")
        with self.assertRaises(fleet.Problem):
            onboard.settings(config(),"bad/secret",[],"")
