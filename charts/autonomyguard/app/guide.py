"""Application map and one-use review tickets for operator-selected experiments."""

import secrets
import threading
import time
from collections import defaultdict

import engine
from resources import WORKLOADS

LIFETIME = 300


def ident(*parts):
    return engine.fingerprint(parts)[:32]


def applications(catalog, telemetry, profiles, bindings):
    rows = catalog["items"]
    workloads = [r for r in rows if r["kind"] in WORKLOADS]
    # A name alone cannot distinguish multiple controllers of different kinds.
    names = defaultdict(list)
    for row in workloads:
        names[row["namespace"], row["name"]].append(row["id"])
    traffic = defaultdict(list)
    if telemetry.get("state") == "ready":
        for edge in telemetry["edges"]:
            ids = names[telemetry["namespace"], edge["source"]]
            if len(ids) == 1:
                traffic[ids[0]].append(edge)
    configured = defaultdict(list)
    for b in bindings:
        configured[b["namespace"], b["kind"], b["workload"]].append(b)
    services = defaultdict(list)
    for row in rows:
        if row["kind"] == "Service" and row.get("selector"):
            services[row["namespace"]].append(row)
    apps = []
    matched = set()
    for w in workloads:
        ns = w["namespace"]
        found = {}

        def add(kind, name, source, requests=None, profile=None):
            pair = (kind, name)
            edge = found.setdefault(
                pair,
                dict(
                    id=ident(w["id"], kind, name),
                    kind=kind,
                    name=name,
                    evidence=[],
                    profiles=[],
                ),
            )
            if source not in edge["evidence"]:
                edge["evidence"].append(source)
            if requests is not None:
                edge["requests"] = requests
            if profile and profile not in edge["profiles"]:
                edge["profiles"].append(profile)

        for ref in w["targets"]:
            add(
                "Host" if ref["kind"] == "Declared host" else ref["kind"],
                ref["name"],
                "Declared",
            )
        for t in traffic[w["id"]]:
            add("Host", t["destination"], "Observed", t["requests"])
        for b in configured[ns, w["kind"], w["name"]]:
            add(
                b["dependencyKind"], b["dependency"], "Configured", profile=b["profile"]
            )
            matched.add(b["profile"])
        targets = []
        for svc in services[ns]:
            if all(
                w.get("podLabels", {}).get(k) == v for k, v in svc["selector"].items()
            ):
                targets.append(
                    dict(id=svc["id"], name=svc["name"], http=svc.get("http"))
                )
        edges = sorted(
            found.values(),
            key=lambda d: (
                not d["profiles"],
                "Observed" not in d["evidence"],
                d["name"],
            ),
        )
        apps.append(
            dict(
                id=w["id"],
                name=w["name"],
                namespace=ns,
                kind=w["kind"],
                detail=w["detail"],
                services=targets,
                edges=edges,
            )
        )
    # Configured experiments work even without Kubernetes API access.
    scenarios = []
    for p in profiles.values():
        if p["id"] == "fixture" or p["id"] in matched:
            continue
        aid = ident("scenario", p["id"])
        mode = engine.public_profile(p)["mode"]
        scenarios.append(
            dict(
                id=aid,
                name=p["name"],
                namespace="Built-in lab" if mode == "lab" else "Configured checks",
                kind="Scenario",
                detail=mode,
                services=[],
                edges=[
                    dict(
                        id=ident(aid, p["dependency"]),
                        name=p["dependency"],
                        kind="Dependency",
                        evidence=["Configured"],
                        profiles=[p["id"]],
                    )
                ],
            )
        )
    warnings = list(catalog["errors"])
    for b in bindings:
        if b["profile"] not in matched:
            warnings.append("Workload unavailable for profile " + b["profile"])
    # Do not silently convert an unavailable binding into an independent guided choice.
    bound = {b["profile"] for b in bindings}
    scenarios = [a for a in scenarios if a["edges"][0]["profiles"][0] not in bound]
    return dict(
        applications=scenarios + apps,
        errors=warnings,
        paths=catalog["httpPaths"],
        scanned=catalog["scanned"],
        telemetry=telemetry.get("state", "disabled"),
        scope=catalog["namespaces"],
    )


class Planner:
    def __init__(self, app, bindings):
        self.app = app
        self.bindings = bindings
        self.tickets = {}
        self.lock = threading.Lock()
        seen = set()
        for b in bindings:
            if (
                b["profile"] not in app.profiles
                or b["profile"] == "fixture"
                or b["profile"].startswith("lab-")
                or b["profile"] in seen
                or b["kind"] not in WORKLOADS
                or (
                    app.catalog.scopes != ["*"]
                    and b["namespace"] not in app.catalog.scopes
                )
            ):
                raise ValueError("Check guide profile, namespace and workload kind")
            seen.add(b["profile"])

    def view(self, refresh=False):
        return applications(
            self.app.catalog.scan(revalidate=refresh),
            self.app.discovery.data,
            self.app.profiles,
            self.bindings,
        )

    def resolve(self, body, refresh=False):
        if (
            not isinstance(body, dict)
            or set(body) != {"app", "edge", "action"}
            or not all(isinstance(v, str) for v in body.values())
        ):
            raise ValueError("Choose an application and one available check.")
        listing = self.view(refresh)
        a = next((x for x in listing["applications"] if x["id"] == body["app"]), None)
        if not a:
            raise ValueError("Application changed. Refresh the map.")
        edge = next((x for x in a["edges"] if x["id"] == body["edge"]), None)
        action = body["action"]
        if not edge and (a["edges"] or body["edge"]):
            raise ValueError("Dependency changed. Refresh the map.")
        if edge and action.startswith("profile:") and action[8:] in edge["profiles"]:
            plan = self.app.profiles[action[8:]]
        elif action == "status" and a["kind"] != "Scenario":
            plan = self.app.catalog.plan(dict(ids=[a["id"]], duration=60))
        elif action.startswith("get:") and a["kind"] != "Scenario":
            _, svc, path = action.split(":", 2)
            if not path or not any(x["id"] == svc and x["http"] for x in a["services"]):
                raise ValueError("Select an eligible application Service.")
            plan = self.app.catalog.plan(dict(ids=[svc], httpPath=path, duration=60))
        else:
            raise ValueError("This action is outside the configured scope.")
        public = engine.public_profile(plan)
        context = dict(
            application=a["name"],
            namespace=a["namespace"],
            kind=a["kind"],
            dependency=edge["name"] if edge else None,
            dependencyKind=edge["kind"] if edge else None,
            evidence=edge["evidence"] if edge else [],
            observedAt=self.app.discovery.data.get("at")
            if edge and "Observed" in edge["evidence"]
            else None,
            control=public["mode"],
            observationOnly=public["mode"] == "observe",
        )
        risks = {
            "lab": "Only the disposable loopback provider will stop. The lab automatically restarts it.",
            "observe": "No outage. These checks cannot establish whether the application survives loss of this dependency.",
            "relay": "Every client routed through this dedicated relay receives HTTP 503. Confirm the route is disposable. Traffic resumes automatically.",
            "staging": "A staging operator must isolate the named dependency after baseline and restore it during recovery or on any interruption. Confirm a rollback owner is present.",
        }
        review = dict(
            profile=public,
            context=context,
            impact=risks[public["mode"]],
            requiresConsent=public["mode"] in ("staging", "relay"),
            targets=[c["url"] for c in plan["checks"] if "url" in c],
            witness=plan.get("witness", {}).get("url"),
            relayOrigin=plan.get("origin"),
            expiresIn=LIFETIME,
        )
        # Revalidate selection, object identity, and configured endpoints on start.
        digest = ident(body, plan, a["id"], context["dependency"])
        return plan, review, digest

    def prepare(self, body):
        _, review, digest = self.resolve(body)
        with self.lock:
            now = time.monotonic()
            self.tickets = {key: v for key, v in self.tickets.items() if v[0] > now}
            if len(self.tickets) >= 64:
                self.tickets.pop(next(iter(self.tickets)))
            token = secrets.token_urlsafe(24)
            self.tickets[token] = (now + LIFETIME, dict(body), digest)
        return dict(**review, ticket=token)

    def launch(self, body):
        if (
            not isinstance(body, dict)
            or set(body) != {"ticket", "consent"}
            or not isinstance(body["ticket"], str)
            or type(body["consent"]) is not bool
        ):
            raise ValueError("Review this plan before starting.")
        with self.lock:
            pending = self.tickets.pop(body["ticket"], None)
        if not pending or pending[0] <= time.monotonic():
            raise ValueError("Plan expired. Review it again.")
        expires, choice, old = pending
        plan, review, digest = self.resolve(choice, True)
        if digest != old or expires <= time.monotonic():
            raise ValueError("Plan changed. Review it again.")
        if review["requiresConsent"] and body["consent"] is not True:
            raise ValueError("Confirm the impact and recovery plan.")
        return self.app.start(None, plan, review["context"])
