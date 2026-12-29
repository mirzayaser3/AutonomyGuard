"""Small, scoped runtime graph and reproducible, evidence-driven suggestions."""

import http.client
import json
import math
import re
import threading
from urllib.parse import urlencode, urlsplit

import engine


def parse_edges(doc):
    if doc.get("status") != "success" or doc["data"]["resultType"] != "vector":
        raise ValueError("Expected a Prometheus instant vector")
    edges = []
    for row in doc["data"]["result"]:
        src = row["metric"].get("source_workload", "")
        dest = row["metric"].get("destination_service", "")
        count = float(row["value"][1])
        if (
            count > 0
            and math.isfinite(count)
            and all(
                re.fullmatch(r"[a-zA-Z0-9._:-]{1,253}", s) and s != "unknown"
                for s in (src, dest)
            )
        ):
            edges.append(dict(source=src, destination=dest, requests=round(count, 3)))
    return sorted(edges, key=lambda r: -r["requests"])[:200]


class Discovery:
    def __init__(self, url, namespace):
        self.namespace = namespace
        self.url = urlsplit(url)
        self.data = dict(state="disabled", edges=[], namespace=namespace)
        self.stop = threading.Event()
        if url:
            u = self.url
            if (
                not re.fullmatch(r"[a-z0-9][-a-z0-9]*", namespace)
                or not re.fullmatch(
                    r"https?://[a-z0-9][-a-z0-9]*\.[a-z0-9][-a-z0-9]*\.svc\.cluster\.local(:[0-9]{1,5})?",
                    url,
                )
                or u.port == 0
            ):
                raise ValueError(
                    "Use an in-cluster Prometheus Service URL and one namespace"
                )
            self.data["state"] = "starting"
            threading.Thread(target=self.refresh, daemon=True).start()

    def fetch(self):
        u = self.url
        conn = (
            http.client.HTTPSConnection
            if u.scheme == "https"
            else http.client.HTTPConnection
        )(u.hostname, u.port, timeout=4)
        expr = (
            'topk(200,sum by (source_workload,destination_service) (increase(istio_requests_total{reporter="source",source_workload_namespace="'
            + self.namespace
            + '"}[5m])))'
        )
        try:
            conn.request(
                "GET", "/api/v1/query?" + urlencode({"query": expr, "timeout": "3s"})
            )
            resp = conn.getresponse()
            raw = resp.read(1048577)
            if resp.status != 200 or len(raw) > 1048576:
                raise ValueError("Invalid response")
            return parse_edges(json.loads(raw))
        finally:
            conn.close()

    def refresh(self):
        while not self.stop.is_set():
            try:
                edges = self.fetch()
                self.data = dict(
                    state="ready",
                    edges=edges,
                    at=engine.now(),
                    namespace=self.namespace,
                )
            except Exception as exc:
                self.data = dict(
                    state="error",
                    error=type(exc).__name__,
                    edges=[],
                    at=engine.now(),
                    namespace=self.namespace,
                )
            self.stop.wait(60)


def recommend(r):
    advice = []

    def add(title, evidence, action, verify):
        advice.append(
            dict(title=title, evidence=evidence, action=action, verify=verify)
        )

    if r["profile"].get("source") == "status":
        if r["status"] == "cancelled":
            add(
                "Repeat collection",
                "Sampling was cancelled.",
                "Check the selected resources and duration.",
                "Run again for the full window.",
            )
            return advice
        for outcome, title, action in [
            (
                "fail",
                "Review Kubernetes status",
                "Inspect controller conditions, recent events and rollouts. For Services inspect endpoint readiness and selector labels.",
            ),
            (
                "unknown",
                "Confirm missing signals",
                "Check inventory permissions and object replacements. For resources without a readiness condition, select the backing workloads or a service probe.",
            ),
        ]:
            affected = [x for x in r["results"] if x["outcome"] == outcome]
            if affected:
                add(
                    title,
                    str(len(affected))
                    + " affected · "
                    + ", ".join(x["name"] for x in affected[:3]),
                    action,
                    "Rescan and repeat the same selection after investigation.",
                )
        if not advice:
            if r["status"] == "pass":
                add(
                    "Check application behavior",
                    "Selected Kubernetes signals were positive throughout the samples.",
                    "Use an approved Service GET or an application profile to verify a user operation.",
                    "Compare status and response samples over the same window.",
                )
            else:
                add(
                    "Repeat collection",
                    r["message"],
                    "Check Kubernetes API access and timing.",
                    "Repeat the full window.",
                )
        return advice
    if any(c.get("samplingGap") for c in r["results"]):
        add(
            "Close the sampling gap",
            "The time between observations exceeded the configured limit.",
            "Inspect verifier CPU, probe latency, storage and network interruptions.",
            "Repeat the full window with the same gap limit.",
        )
    if r["status"] in ("unknown", "cancelled"):
        add(
            "Re-establish a valid measurement",
            r["message"],
            "Check routing, baseline responses and the independent witness. Confirm any external isolation has ended.",
            "Repeat after all baseline checks pass. Discard incomplete windows from comparisons.",
        )
    if r["status"] in ("unknown", "cancelled"):
        return advice
    mode = r["profile"]["mode"]
    if mode == "lab" and r["profile"]["id"] == "lab-config":
        if r["status"] == "pass" and r.get("configCache"):
            add(
                "Keep a bounded local copy",
                "The lab served shipping rules from a validated snapshot and rejected expired rules.",
                "Set a freshness limit with the application owner. Decide which operations must stop when rules expire.",
                "Repeat with a cold cache, an expired copy and a revised configuration after recovery.",
            )
        elif not r.get("configCache"):
            add(
                "Review the live configuration lookup",
                "The lab client had no local snapshot during isolation.",
                "Save validated rules while the service is available. Reject expired copies.",
                "Run the same outage with a bounded local snapshot.",
            )
        if advice:
            return advice
    for change in r.get("comparison", []):
        if change["change"] in ("regression", "earlier"):
            add(
                "Investigate a regression",
                change["name"]
                + " deteriorated compared with run "
                + r["baseline"]
                + ".",
                "Review rollout, dependency, timeout and cache changes since the previous run.",
                "Repeat with the previous version and the same profile to isolate the change.",
            )
    for i, c in enumerate(r["results"]):
        name = c["name"]
        reason = c.get("reason") or ""
        t = c.get("firstFailure")
        lifetimes = [
            row["checks"][i].get("tlsRemainingSeconds") for row in r["samples"]
        ]
        days = min((s / 86400 for s in lifetimes if s is not None), default=1000)
        if days < 14:
            add(
                "Review certificate renewal",
                f"{name} has {days:.1f} days of TLS validity remaining.",
                "Check renewal scheduling, trust bundles and certificate reloads.",
                "Probe again after renewal and check the new validity period.",
            )
        if t is None:
            continue
        evidence = f"{name} first failed at {t:g}s ({reason})."
        if mode == "observe" or r["status"] == "unknown":
            add(
                "Investigate the failed request",
                evidence,
                "Compare response status, content and latency with service logs at that sample time. Check routing and timeouts.",
                "Repeat the observation with the same latency budget and marker. No causal dependency is established.",
            )
        elif mode == "lab" and r["profile"]["id"] == "lab-artifact":
            add(
                "Prepare for a cold restart",
                evidence,
                "Preload the approved artifact in a local mirror and verify its digest before loading.",
                "Start a new client without an in-memory copy while the origin is offline.",
            )
        elif mode == "lab" and r["profile"]["id"] == "lab-identity" and i == 1:
            add(
                "Decide which sign-ins require a live issuer",
                evidence,
                "Keep authentication fail-closed. Review whether a redundant issuer is required for new sign-ins.",
                "Repeat with a fresh session and confirm that invalid credentials are still rejected.",
            )
        elif "lease" in reason.lower():
            add(
                "Check session renewal",
                evidence,
                "Review renewal lead time and permitted offline validation. Preserve expiry and revocation requirements.",
                "Repeat through renewal and expiry with both existing and newly requested sessions.",
            )
        elif t <= r["profile"]["interval"] and c.get("lastHealthy") is None:
            add(
                "Reduce synchronous dependency exposure",
                evidence,
                "Check whether a local fallback or queued operation is safe. Bound retries and fail closed for authorization.",
                "Repeat with cold caches and verify response correctness during the outage and after recovery.",
            )
        else:
            add(
                "Investigate delayed degradation",
                evidence,
                "Compare the last healthy sample with cache expiry, lease renewal and retry budgets. Review data freshness limits.",
                "Repeat with warm and cold state over a window longer than the observed transition.",
            )
    if not advice:
        add(
            "Check a longer window",
            "All sampled capabilities remained healthy.",
            "Review whether the window covers your longest lease or cache lifetime.",
            "Repeat through an expiry boundary and compare the results.",
        )
    return advice
