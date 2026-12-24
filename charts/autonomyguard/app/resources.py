"""Read-only, bounded resource discovery. Clients can select catalog IDs only."""

import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlencode

import engine
import inventory

# kind -> (API group/version, collection, optional condition)
KINDS = {
    "Pod": ("v1", "pods", "Ready"),
    "PersistentVolumeClaim": ("v1", "persistentvolumeclaims", ""),
    "Service": ("v1", "services", ""),
    "Deployment": ("apps/v1", "deployments", ""),
    "StatefulSet": ("apps/v1", "statefulsets", ""),
    "ReplicaSet": ("apps/v1", "replicasets", ""),
    "DaemonSet": ("apps/v1", "daemonsets", ""),
    "Job": ("batch/v1", "jobs", ""),
    "CronJob": ("batch/v1", "cronjobs", ""),
    "Ingress": ("networking.k8s.io/v1", "ingresses", ""),
    "NetworkPolicy": ("networking.k8s.io/v1", "networkpolicies", ""),
    "HorizontalPodAutoscaler": (
        "autoscaling/v2",
        "horizontalpodautoscalers",
        "ScalingActive",
    ),
    "PodDisruptionBudget": ("policy/v1", "poddisruptionbudgets", "DisruptionAllowed"),
    "EndpointSlice": ("discovery.k8s.io/v1", "endpointslices", ""),
}
WORKLOADS = {"Deployment", "StatefulSet", "ReplicaSet", "DaemonSet", "Job", "CronJob"}
LIMIT = 100
NAME = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
PATH = r"/[A-Za-z0-9_/-]{0,119}"


def assess(item, kind, condition="", ready=None):
    spec = item.get("spec") or {}
    s = item.get("status") or {}
    meta = item["metadata"]
    if meta.get("deletionTimestamp"):
        return None, "Terminating"
    if (
        s.get("observedGeneration", 0) < meta.get("generation", 0)
        and "observedGeneration" in s
    ):
        return None, "Waiting for controller"
    conditions = {v["type"]: v for v in s.get("conditions") or [] if "type" in v}
    if kind == "Pod" and s.get("phase") in ("Succeeded", "Failed"):
        return s["phase"] == "Succeeded", s["phase"]
    if condition:
        c = conditions.get(condition, {})
        if (
            c.get("observedGeneration", 0) < meta.get("generation", 0)
            and "observedGeneration" in c
        ):
            return None, "Waiting for controller"
        x = c.get("status")
        return {"True": True, "False": False}.get(
            x
        ), f"{condition} · {x or 'unreported'}"
    if kind in {"Deployment", "StatefulSet", "ReplicaSet", "DaemonSet"}:
        if kind == "DaemonSet":
            desired = s.get("desiredNumberScheduled", 0)
            available = s.get("numberReady", 0)
        else:
            desired = spec.get("replicas", 1)
            available = (
                s.get("availableReplicas", 0)
                if kind == "Deployment"
                else s.get("readyReplicas", 0)
            )
        if desired == 0:
            return None, "No replicas requested"
        if not s:
            return None, "Awaiting status"
        return available >= desired, f"{available}/{desired} " + (
            "available" if kind == "Deployment" else "ready"
        )
    if kind == "Service":
        if spec.get("type") == "ExternalName":
            return None, "ExternalName · no readiness signal"
        if spec.get("publishNotReadyAddresses"):
            return None, "Publishes unready addresses"
        if ready is None:
            return None, "Endpoint data unavailable"
        return ready > 0, f"{ready} explicitly ready endpoints"
    if kind == "PersistentVolumeClaim":
        phase = s.get("phase", "Unknown")
        return {"Bound": True, "Lost": False, "Pending": False}.get(phase), phase
    if kind == "Job":
        for cond, ok in (("Failed", False), ("Complete", True)):
            if conditions.get(cond, {}).get("status") == "True":
                return ok, cond
        return None, "Suspended" if spec.get("suspend") else "No final result"
    if kind == "CronJob":
        if spec.get("suspend"):
            return None, "Suspended"
        return None, "Last success " + s.get("lastSuccessfulTime", "unreported")
    if kind == "Ingress":
        return None, "Address assigned" if s.get("loadBalancer", {}).get(
            "ingress"
        ) else "No reported address"
    return None, "Declared · no readiness signal"


def http_port(item):
    spec = item.get("spec", {})
    if (
        spec.get("type") == "ExternalName"
        or not spec.get("selector")
        or spec.get("clusterIP") in (None, "", "None")
        or not re.fullmatch(NAME, item["metadata"]["name"])
    ):
        return None
    ports = []
    for port in spec.get("ports", []):
        protocol = port.get("appProtocol") or port.get("name", "").split("-")[0]
        if (
            protocol in ("http", "https")
            and port.get("protocol", "TCP") == "TCP"
            and 1 <= port.get("port", 0) <= 65535
        ):
            ports.append(
                f"{protocol}://{item['metadata']['name']}.{item['metadata']['namespace']}.svc.cluster.local:{port['port']}"
            )
    return ports[0] if len(ports) == 1 else None


class Catalog:
    def __init__(self, scope, raw="", reader=None):
        opts = json.loads(raw or "{}")
        self.scopes = opts.get("namespaces") or ([scope] if scope else [])
        if self.scopes != ["*"] and any(
            not re.fullmatch(NAME, ns) for ns in self.scopes
        ):
            raise ValueError("Invalid resource namespace")
        self.reader = reader or inventory.fetch
        self.kinds = KINDS.copy()
        for c in opts.get("custom", []):
            if (
                c["kind"] in self.kinds
                or not re.fullmatch(r"[A-Z][A-Za-z0-9]{0,59}", c["kind"])
                or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z0-9-]+", c["group"])
                or not re.fullmatch(r"v[0-9]+(?:(?:alpha|beta)[0-9]+)?", c["version"])
                or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", c["plural"])
                or "*" in self.scopes
            ):
                raise ValueError("Invalid or duplicate custom resource")
            self.kinds[c["kind"]] = (
                c["group"] + "/" + c["version"],
                c["plural"],
                c["condition"],
            )
        self.paths = opts.get("httpPaths", [])
        if any(not re.fullmatch(PATH, x) or "//" in x for x in self.paths):
            raise ValueError("Invalid probe path")
        self.lock = threading.Lock()
        self.cached = None
        self.cache_time = 0

    def _read(self, pair, wanted):
        include_refs = wanted is None
        ns, kind = pair
        version, plural, cond = self.kinds[kind]
        root = "/api/v1/" if version == "v1" else "/apis/" + version + "/"
        path = root + ("" if ns == "*" else "namespaces/" + ns + "/") + plural
        token = ""
        rows = []
        endpoints = Counter()
        deadline = time.monotonic() + 15
        try:
            for _ in range(50):
                if time.monotonic() > deadline:
                    raise TimeoutError()
                page = self.reader(
                    path + "?" + urlencode({"limit": 100, "continue": token})
                )
                for item in page["items"]:
                    meta = item["metadata"]
                    actual = meta["namespace"]
                    if (ns != "*" and actual != ns) or not re.fullmatch(NAME, actual):
                        raise ValueError()
                    name = meta["name"]
                    labels = meta.get("labels") or {}
                    if kind == "EndpointSlice":
                        svc = labels.get("kubernetes.io/service-name")
                        if svc:
                            endpoints[actual, svc] += sum(
                                e.get("conditions", {}).get("ready") is True
                                and not e.get("conditions", {}).get("terminating")
                                for e in item.get("endpoints", [])
                            )
                        continue
                    ident = engine.fingerprint([actual, kind, name, meta["uid"]])[:32]
                    if wanted is not None and ident not in wanted:
                        continue
                    ok, detail = assess(item, kind, cond)
                    record = dict(
                        id=ident,
                        namespace=actual,
                        kind=kind,
                        name=name,
                        ok=ok,
                        detail=detail,
                        labels=dict(list(labels.items())[:64]) if include_refs else {},
                    )
                    if kind == "Service":
                        if include_refs:
                            record["selector"] = (
                                item.get("spec", {}).get("selector") or {}
                            )
                        record["http"] = http_port(item) if self.paths else None
                        record["countable"] = detail == "Endpoint data unavailable"
                    if include_refs and kind in WORKLOADS:
                        spec = item.get("spec", {})
                        if kind == "CronJob":
                            spec = spec.get("jobTemplate", {}).get("spec", {})
                        record["podLabels"] = (
                            spec.get("template", {}).get("metadata", {}).get("labels")
                            or {}
                        )
                        record["targets"] = inventory.targets({**item, "kind": kind})[
                            :100
                        ]
                    if include_refs and kind == "NetworkPolicy":
                        record["types"] = item.get("spec", {}).get("policyTypes", [])
                    rows.append(record)
                token = page.get("metadata", {}).get("continue", "")
                if not token:
                    return pair, rows, endpoints, None
            return pair, rows, endpoints, "inventory truncated at 5,000 objects"
        except Exception as exc:
            return pair, rows, endpoints, type(exc).__name__

    def collect(self, checks=None):
        # One list per namespace/kind, regardless of selected object count.
        if checks:
            pairs = {
                ("*" if self.scopes == ["*"] else c["namespace"], c["kind"])
                for c in checks
            }
            pairs.update({(ns, "EndpointSlice") for ns, k in pairs if k == "Service"})
        else:
            pairs = {(ns, kind) for ns in self.scopes for kind in self.kinds}
        rows = []
        counts = Counter()
        failures = set()
        errors = []
        wanted = {x["resourceId"] for x in checks} if checks else None
        with ThreadPoolExecutor(max_workers=5) as pool:
            pending = {pool.submit(self._read, pair, wanted) for pair in sorted(pairs)}
            for future in as_completed(pending):
                pending.discard(future)
                pair, items, ep, error = future.result()
                if error:
                    failures.add(pair)
                    errors.append(" / ".join(pair) + " · " + error)
                counts.update(ep)
                if len(rows) + len(items) > 10000:
                    errors.append(
                        "Catalog limited to 10,000 objects. Narrow the Helm namespace selection."
                    )
                    rows.extend(items[: 10000 - len(rows)])
                    for outstanding in pending:
                        outstanding.cancel()
                    failures.update(pairs)
                    break
                rows.extend(items)
        for obj in rows:
            ns = obj["namespace"]
            group = "*" if self.scopes == ["*"] else ns
            if obj.pop("countable", False) and (group, "EndpointSlice") not in failures:
                obj["ok"], obj["detail"] = assess(
                    {"metadata": {}}, "Service", ready=counts[ns, obj["name"]]
                )
        rows.sort(key=lambda x: (x["namespace"], x["kind"], x["name"]))
        return dict(
            state="partial" if errors else "ready" if self.scopes else "disabled",
            errors=errors,
            scanned=engine.now(),
            namespaces=self.scopes,
            httpPaths=self.paths,
            limit=LIMIT,
            items=rows,
        )

    def scan(self, force=False, *, revalidate=False):
        with self.lock:
            if (
                revalidate
                or not self.cached
                or time.monotonic() - self.cache_time > (3 if force else 30)
            ):
                self.cached = self.collect()
                self.cache_time = time.monotonic()
            return self.cached

    def declared(self):
        doc = self.scan()

        def name(row):
            return (
                row["name"]
                if len(self.scopes) == 1 and self.scopes != ["*"]
                else row["namespace"] + "/" + row["name"]
            )

        return dict(
            state=doc["state"],
            scanned=doc["scanned"],
            errors=doc["errors"],
            namespace=",".join(self.scopes) or None,
            workloads=[
                dict(name=name(x), kind=x["kind"], targets=x["targets"])
                for x in doc["items"]
                if "targets" in x
            ],
            policies=[
                dict(name=name(x), types=x["types"])
                for x in doc["items"]
                if "types" in x
            ],
        )

    def plan(self, request):
        if not isinstance(request, dict) or set(request) - {
            "ids",
            "duration",
            "httpPath",
        }:
            raise ValueError("Use catalog IDs only.")
        ids = request.get("ids")
        duration = request.get("duration", 60)
        path = request.get("httpPath", "")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= LIMIT
            or not all(isinstance(x, str) for x in ids)
            or len(set(ids)) != len(ids)
            or type(duration) != int
            or duration not in (30, 60, 300, 900)
        ):
            raise ValueError("Select 1–100 different resources and a supported window.")
        if (
            not isinstance(path, str)
            or path != ""
            and (path not in self.paths or len(ids) > 8)
        ):
            raise ValueError("Choose an approved HTTP path for up to eight Services.")
        choices = {row["id"]: row for row in self.scan()["items"]}
        checks = []
        for ident in ids:
            row = choices.get(ident)
            if not row:
                raise ValueError(
                    "Selection changed or outside scope. Refresh Resources."
                )
            if path and not row.get("http"):
                raise ValueError("Choose only Services with a single named HTTP port.")
            checks.append(
                dict(
                    name="/".join([row["namespace"], row["kind"], row["name"]]),
                    kind=row["kind"],
                    namespace=row["namespace"],
                    resourceId=ident,
                    critical=True,
                    **({"url": row["http"] + path} if path else {}),
                )
            )
        checks.sort(key=lambda c: c["name"])
        kind = "http" if path else "status"
        key = engine.fingerprint([kind, path, duration, [c["name"] for c in checks]])[
            :16
        ]
        return dict(
            definitions=sorted({self.kinds[c["kind"]] for c in checks}),
            id="selection-" + key,
            name=("Service GET" if path else "Resource status")
            + " · "
            + (
                checks[0]["name"]
                if len(checks) == 1
                else str(len(checks)) + " selected"
            ),
            mode="observe",
            source=kind,
            dependency=path or "Kubernetes API",
            checks=checks,
            duration=duration,
            target=duration,
            timeout=3,
            interval=10,
            grace=10,
        )

    def sample(self, p):
        checks = p["checks"]
        data = self.collect(checks)
        actual = {x["id"]: x for x in data["items"]}

        def probe(c):
            row = actual.get(c["resourceId"])
            if not row:
                return dict(
                    ok=None, detail="Missing, replaced or unavailable in this sample"
                )
            if p["source"] == "status":
                return dict(ok=row["ok"], detail=row["detail"])
            if not row.get("http") or c["url"] != row["http"] + p["dependency"]:
                return dict(ok=None, detail="Service route changed")
            return engine.measure(lambda: engine.http_check(c, p["timeout"]))

        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(probe, checks))
