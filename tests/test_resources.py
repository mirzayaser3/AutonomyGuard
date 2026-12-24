"""Offline checks for discovery, scope, assessment and evidence. No Kubernetes client."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "charts/autonomyguard/app"), str(ROOT / "scripts")]
import engine
import guard
import resources
import server


def item(name="store", namespace="shop", **data):
    return {
        "metadata": {
            "name": name,
            "namespace": namespace,
            "uid": "uid-" + name,
            "labels": {"app": "store"},
        },
        **data,
    }


class Picker(unittest.TestCase):
    def setUp(self):
        self.paths = []
        self.data = {
            "services": [
                item(
                    spec=dict(
                        selector={"app": "store"},
                        clusterIP="10.1.1.1",
                        ports=[dict(name="http-web", port=8080)],
                    )
                )
            ],
            "pods": [
                item("p", status={"conditions": [dict(type="Ready", status="True")]})
            ],
            "deployments": [
                item(
                    spec={"replicas": 2, "template": {"spec": {"containers": []}}},
                    status={"availableReplicas": 1},
                )
            ],
            "endpointslices": [
                item("slice", endpoints=[dict(conditions={"ready": True})])
            ],
            "networkpolicies": [item("policy", spec={"policyTypes": ["Ingress"]})],
        }
        self.data["endpointslices"][0]["metadata"]["labels"] = {
            "kubernetes.io/service-name": "store"
        }
        self.reader = lambda path: self.get(path)
        self.catalog = resources.Catalog(
            "shop", json.dumps(dict(httpPaths=["/ready"])), self.reader
        )

    def get(self, path):
        self.paths.append(path)
        rows = self.data.get(urlsplit(path).path.rsplit("/", 1)[1], [])
        if isinstance(rows, Exception):
            raise rows
        return dict(items=rows)

    def ids(self, *kinds):
        return [r["id"] for r in self.catalog.scan()["items"] if r["kind"] in kinds]

    def test_namespace_scope(self):
        snapshot = self.catalog.scan()
        self.assertEqual(snapshot["state"], "ready")
        self.assertTrue(all("/namespaces/shop/" in p for p in self.paths))
        self.assertFalse(any("/secrets" in p for p in self.paths))
        signal = {x["kind"]: x["ok"] for x in snapshot["items"]}
        self.assertEqual(
            signal, dict(Pod=True, Deployment=False, NetworkPolicy=None, Service=True)
        )
        self.assertEqual(self.catalog.declared()["policies"][0]["types"], ["Ingress"])

    def test_all_and_named(self):
        resources.Catalog("*", reader=self.reader).scan()
        self.assertTrue(all("/namespaces/" not in p for p in self.paths))
        self.paths.clear()
        catalog = resources.Catalog(
            "shop", json.dumps(dict(namespaces=["shop", "west"])), self.reader
        )
        self.assertEqual(catalog.scan()["state"], "partial")
        self.assertTrue(all(x["namespace"] == "shop" for x in catalog.scan()["items"]))

    def test_unauthorized_paths_and_ids(self):
        ids = self.ids("Pod")
        for req in (
            dict(ids=ids, url="anything"),
            dict(ids=ids * 2),
            dict(ids=ids, duration=31),
            dict(ids=["made-up"]),
            dict(ids=ids, httpPath="/ready"),
            dict(ids=self.ids("Service"), httpPath="/other"),
        ):
            with self.assertRaises(ValueError):
                self.catalog.plan(req)
        with self.assertRaises(ValueError):
            resources.Catalog("shop", '{"httpPaths":["/../x"]}')

    def test_service_lifecycle(self):
        plan = self.catalog.plan(dict(ids=self.ids("Service"), httpPath="/ready"))
        with patch.object(
            engine, "http_check", return_value=dict(ok=True, detail="HTTP 200")
        ) as fn:
            self.assertTrue(self.catalog.sample(plan)[0]["ok"])
            self.assertEqual(
                fn.call_args.args[0]["url"],
                "http://store.shop.svc.cluster.local:8080/ready",
            )
            for spec in (
                {"type": "ExternalName"},
                {"clusterIP": "None"},
                {"selector": {}},
                {"ports": [dict(name="grpc", port=9090)]},
            ):
                with self.subTest(spec=spec):
                    with patch.dict(self.data["services"][0]["spec"], spec):
                        self.assertIsNone(self.catalog.sample(plan)[0]["ok"])
            self.data["services"][0]["metadata"]["uid"] = "changed"
            self.assertIsNone(self.catalog.sample(plan)[0]["ok"])
            self.assertEqual(fn.call_count, 1)

    def test_missing_endpoints(self):
        self.data["endpointslices"] = PermissionError()
        doc = self.catalog.scan()
        self.assertEqual(doc["state"], "partial")
        self.assertIsNone(next(r["ok"] for r in doc["items"] if r["kind"] == "Service"))

    def test_custom_resource(self):
        custom = dict(
            kind="Widget",
            group="example.com",
            version="v1",
            plural="widgets",
            condition="Available",
        )
        self.data["widgets"] = [
            item(
                "first", status={"conditions": [dict(type="Available", status="True")]}
            )
        ]
        doc = resources.Catalog(
            "shop", json.dumps(dict(custom=[custom])), self.reader
        ).scan()
        self.assertTrue(next(x["ok"] for x in doc["items"] if x["kind"] == "Widget"))
        with self.assertRaises(ValueError):
            resources.Catalog("*", json.dumps(dict(custom=[custom])), self.reader)

    def test_batch_and_unknown(self):
        self.data["pods"].append(item("p2", status={"phase": "Pending"}))
        plan = self.catalog.plan(dict(ids=self.ids("Pod")))
        self.paths.clear()
        signals = self.catalog.sample(plan)
        self.assertEqual(len(self.paths), 1)
        self.assertEqual([x["ok"] for x in signals], [True, None])
        rec = [
            dict(phase="observation", elapsed=0, checks=signals),
            dict(phase="observation", elapsed=60, checks=[signals[0]] * 2),
        ]
        results = engine.summarize(engine.public_profile(plan), rec)
        self.assertEqual([x["outcome"] for x in results], ["pass", "unknown"])

    def test_status_evidence_and_fleet(self):
        with tempfile.TemporaryDirectory() as home:
            app = server.Journal(Path(home), [], scope="shop")
            app.catalog = self.catalog
            plan = self.catalog.plan(
                dict(ids=self.ids("Pod", "Deployment"), duration=30)
            )

            # Advance a virtual clock. Do not start a Kubernetes client or introduce faults.
            class Clock:
                value = 0

                def monotonic(self):
                    return self.value

                def wait(self, delay):
                    self.value += delay
                    return False

            clock = Clock()
            record = dict(
                id="abcdef1234567890",
                phase="starting",
                status="running",
                samples=[],
                profile=engine.public_profile(plan),
                scope="shop",
                cluster=app.cluster,
                installation=app.installation,
                comparison=[],
                baseline=None,
            )
            with patch.object(engine, "time", clock):
                engine.execute(
                    plan, record, clock, lambda r: None, catalog=self.catalog
                )
            self.assertEqual(record["status"], "fail")
            self.assertEqual(len(record["samples"]), 4)
            app.save(record, 0)
            doc = app.detail(record["id"])
            self.assertTrue(doc["verified"])
            self.assertTrue(guard.verify(doc, app.key))
            self.assertTrue(doc["report"]["advice"])
            self.assertEqual(app.snapshot()["results"][0]["status"], "fail")
            app.db.close()

    def test_no_scope_and_disabled(self):
        catalog = resources.Catalog(None, reader=self.reader)
        self.assertEqual(catalog.scan()["state"], "disabled")
        self.assertFalse(self.paths)
