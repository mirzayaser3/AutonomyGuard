"""Contract checks for the console without a Kubernetes cluster."""
import argparse
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import console

hub, fleet = console.hub, console.fleet


def record():
    now = int(time.time())
    return dict(version=1, started=now, sites=[dict(id="a"*32, name="west", at=now, error="",
        rows=[["sales", "Deployment", "api", "b"*32, "ready"]])])


def deployment():
    return dict(metadata=dict(uid="id", generation=3, namespace="sales", name="api"),
                spec=dict(replicas=3, template={"env": "not-for-export"}),
                status=dict(readyReplicas=3, observedGeneration=3))


class Collector(unittest.TestCase):
    def setUp(self):
        self.site = dict(id="a"*32, name="west", server="https")
        self.opts = argparse.Namespace(namespace=["sales"], services=False, match=["w*"], workers=3)
        fleet.STOP.clear()

    def test_namespace_and_minimal_data(self):
        with patch.object(fleet, "contexts", return_value={"west":"https"}), \
                patch.object(console, "pages", side_effect=[[deployment()],[],[]]) as pages:
            raw, complete = console.collect(self.opts,[self.site])
            self.assertTrue(complete)
            hub.validate(json.loads(raw))
            self.assertNotIn(b"not-for-export",raw)
            self.assertNotIn(b"https",raw)
            self.assertEqual(pages.call_count,3)
            for args in pages.call_args_list:
                self.assertIn("/namespaces/sales/",args.args[1])

    def test_missing_and_partial_fail_closed(self):
        for mapping in [{},{"west":"another"}]:
            self.assertEqual(console.scan(self.site,self.opts,mapping)["error"],"changed")
        with patch.object(console,"pages",side_effect=[[deployment()],PermissionError()]):
            s = console.scan(self.site,self.opts,{"west":"https"})
            self.assertEqual((s["rows"],s["error"]),([], "unavailable"))

    def test_duplicate_or_insecure_contexts(self):
        for mapping in [{"west":None},{"west":"same","west-alias":"same"},{}]:
            with patch.object(fleet,"contexts",return_value=mapping),self.assertRaises(fleet.Problem):
                console.inventory(self.opts)

    def test_replica_status(self):
        item=deployment()
        self.assertEqual(console.workload(item,"Deployment"),"ready")
        item["status"]["readyReplicas"]=1
        self.assertEqual(console.workload(item,"Deployment"),"degraded")
        item["spec"]["replicas"]=0
        self.assertEqual(console.workload(item,"Deployment"),"unknown")
        item["status"].update(numberReady=2,desiredNumberScheduled=2)
        self.assertEqual(console.workload(item,"DaemonSet"),"ready")
        item["metadata"]["generation"]=4
        self.assertEqual(console.workload(item,"DaemonSet"),"unknown")

    def test_service_requires_matching_endpoint_owner(self):
        svc = deployment()
        svc["spec"]["selector"]={"app":"api"}
        sl = dict(metadata=dict(namespace="sales",labels={"kubernetes.io/service-name":"api"},
                                ownerReferences=[{"kind":"Service","uid":"wrong"}]),
                  endpoints=[dict(conditions=dict(ready=True),addresses=["192.0.2.1"])])
        for owner,ready,state in [("wrong",True,"unknown"),("id",True,"ready"),("id",False,"degraded")]:
            sl["metadata"]["ownerReferences"][0]["uid"]=owner
            sl["endpoints"][0]["conditions"]["ready"]=ready
            with patch.object(console,"pages",side_effect=[[svc],[sl]]):
                self.assertEqual(list(console.services(self.site,""))[0][-1],state)

    def test_pagination_loop(self):
        page={"metadata":{"continue":"same"},"items":[1]}
        with patch.object(fleet,"kubectl",return_value=page),self.assertRaises(fleet.Problem):
            list(console.pages(self.site,"/api"))


class ConsoleStore(unittest.TestCase):
    def test_persistence_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"snap.json"
            doc = json.dumps(record()).encode()
            store=hub.Store(path)
            store.replace(doc)
            restored=hub.Store(path)
            self.assertEqual(restored.raw, doc)
            self.assertEqual(restored.tag,store.tag)
            with self.assertRaises(ValueError):
                restored.replace(doc)
            self.assertEqual(path.read_bytes(),doc)

    def test_bad_evidence(self):
        for change in (lambda s:s.update(token="no"),lambda s:s.update(error="changed"),
                       lambda s:s["rows"].append(s["rows"][0]),lambda s:s.update(at=0),
                       lambda s:s["rows"][0].append("extra")):
            doc=record()
            change(doc["sites"][0])
            with self.assertRaises(ValueError):
                hub.validate(doc)

    def test_api_roles_and_cache(self):
        store=hub.Store()
        viewer,publisher="v"*40,"p"*40
        with hub.HTTP(("127.0.0.1",0),store,viewer,publisher,300) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            def request(method,key,etag=""):
                conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=4)
                try:
                    conn.request(method,"/api/inventory",json.dumps(record()) if method=="POST" else None,
                                 {"Authorization":"Bearer "+key,"Content-Type":"application/json","If-None-Match":etag})
                    response=conn.getresponse()
                    response.read()
                    return response.status
                finally:
                    conn.close()
            try:
                self.assertEqual(request("GET",""),401)
                self.assertEqual(request("GET",publisher),401)
                self.assertEqual(request("POST",viewer),401)
                self.assertEqual(request("POST",publisher),204)
                self.assertEqual(request("GET",viewer),200)
                self.assertEqual(request("GET",viewer,store.tag),304)
            finally:
                server.shutdown()

    def test_distinct_roles(self):
        with self.assertRaises(ValueError):
            hub.HTTP(("127.0.0.1",0),hub.Store(),"x"*48,"x"*48,300)
