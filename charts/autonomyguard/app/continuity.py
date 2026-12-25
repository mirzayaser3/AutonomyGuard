"""Review the most recent matching outage drills on one installation."""

from html import escape

import engine


def matches_binding(run, binding):
    guide = run.get("guide") or {}
    if binding is None:
        return guide.get("kind", "Scenario") == "Scenario"
    return (
        guide.get("application") == binding["workload"]
        and all(guide.get(k) == binding[k] for k in (
            "kind", "namespace", "dependency", "dependencyKind"
        ))
    )


def assess(app):
    """Observation and readiness data cannot establish disconnected operation."""
    history = app.history()
    bindings = {b["profile"]: b for b in app.planner.bindings}
    items = []
    for plan in app.profiles.values():
        p = engine.public_profile(plan)
        if p["mode"] == "observe" or p["id"] == "fixture":
            continue
        item = dict(profile=p["id"], name=p["name"], mode=p["mode"],
                    dependency=p["dependency"], status="missing", results=[],
                    comparison=[], actions=[], interval=p["interval"],
                    duration=p["duration"], maxGap=p["maxGap"])
        items.append(item)
        row = next((r for r in history if
                    r["profile"]["signature"] == p["signature"]
                    and r.get("installation") == app.installation
                    and r.get("cluster") == app.cluster
                    and r.get("scope") == app.scope
                    and matches_binding(r, bindings.get(p["id"]))), None)
        if row is None:
            continue
        if row["status"] == "running":
            item.update(status="running", id=row["id"])
            continue
        try:
            doc = app.detail(row["id"])
        except KeyError:  # Retention may have advanced during the read.
            continue
        r = doc["report"]
        if not doc["verified"] or r["profile"]["signature"] != p["signature"]:
            item["status"] = "invalid"
            continue
        item.update(id=r["id"], ended=r["ended"], message=r["message"])
        if r["phase"] != "complete" or r["status"] not in ("pass", "fail"):
            item["status"] = "unknown"
            continue
        checks = [{**c, "target": c.get("target", p["target"])} for c in r["results"]]
        # Show actual samples in short drills. Never compress a multi-day run
        # into a graphic that could conceal brief failures.
        samples = [s for s in r["samples"] if s["phase"] == "isolated"]
        if 1 <= len(samples) <= 32:
            for i, check in enumerate(checks):
                check["points"] = [[s["elapsed"], s["checks"][i]["ok"]] for s in samples]
        item.update(status=r["status"], results=checks, comparison=r["comparison"],
                    actions=r["advice"], baseline=r["baseline"])
        if "configCache" in r:
            item["configCache"] = r["configCache"]

    def priority(item):
        failed = [c["firstFailure"] for c in item["results"]
                  if c["critical"] and c["outcome"] == "fail"]
        return ({"staging": 0, "relay": 1, "lab": 2}[item["mode"]],
                {"fail": 0, "pass": 2}.get(item["status"], 1),
                min(failed, default=float("inf")), item["name"])

    return dict(schema="autonomyguard.continuity/v1", at=engine.now(),
                items=sorted(items, key=priority))


def duration(value):
    if value is None:
        return "—"
    if value == 0:
        return "0 s"
    if value < 0.01:
        return "&lt;0.01 s"
    if value >= 3600 and value % 3600 == 0:
        return f"{value // 3600:g} h"
    if value >= 60 and value % 60 == 0:
        return f"{value // 60:g} min"
    return f"{value:,.3f}".rstrip("0").rstrip(".") + " s"


LABELS = {"pass": "Met", "fail": "Missed", "unknown": "Inconclusive",
          "running": "In progress", "invalid": "Invalid evidence", "missing": "No drill"}
MODES = {"lab": "Local lab", "relay": "Test relay", "staging": "Staging"}


def sample_line(row):
    t = row["firstFailure"]
    last = row["lastHealthy"]
    if row.get("samplingGap"):
        return "Sampling gap"
    if t is None:
        return "Through " + duration(last) if last is not None else "No sample"
    if last is None:
        return "Failed at first check"
    return f"Failed between {duration(last)} and {duration(t)}"


def timeline(check):
    points = check.get("points", [])
    if not points:
        return ""
    states = {True: "healthy", False: "failed", None: "unknown"}
    blocks = [
        f'<i class="{states[ok]}" title="{duration(t)} · {states[ok]}"></i>'
        for t, ok in points
    ]
    return '<div class="strip" aria-hidden="true">' + "".join(blocks) + "</div>"


def section(item):
    status = item["status"]
    name = escape(item["name"])
    timing = [MODES[item["mode"]], duration(item["duration"]) + " window",
              duration(item["interval"]) + " interval"]
    if item["maxGap"]:
        timing.append(duration(item["maxGap"]) + " gap limit")
    if item.get("ended"):
        timing.append(escape(item["ended"]))
    dependency = escape(item["dependency"])
    top = f"""<section><div class="row"><h2>{name}</h2>
      <b class="tag {status}">{LABELS[status]}</b></div>
      <div class="meta">{dependency} &nbsp;·&nbsp; {' &nbsp;·&nbsp; '.join(timing)}</div>"""
    if not item["results"]:
        explanation = item.get("message", "Complete a verified exercise before drawing a conclusion.")
        return top + f"<p>{escape(explanation)}</p></section>"
    body = []
    for c in item["results"]:
        label = "Required" if c["critical"] else "Optional"
        before = next((v for v in item["comparison"] if v["name"] == c["name"]), None)
        change = ""
        if before:
            previous = LABELS[before["previous"]]
            change = f'<small>Previous drill · {previous}'
            if before["previousFailure"] is not None:
                change += " · first failure at " + duration(before["previousFailure"])
            change += "</small>"
        body.append(f"""<div class="check">
          <div><strong>{escape(c['name'])}</strong><small>{label} · {duration(c['target'])} target</small></div>
          <div>{sample_line(c)}{timeline(c)}{change}</div>
          <b class="{c['outcome']}">{LABELS[c['outcome']]}</b></div>""")
    actions = []
    for tip in item["actions"]:
        actions.append(f"""<aside><strong>{escape(tip['title'])}</strong>
          <p>{escape(tip['evidence'])} {escape(tip['action'])}</p>
          <p><b>Retest</b> &nbsp;{escape(tip['verify'])}</p></aside>""")
    return top + "".join(body + actions) + "</section>"


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f3f6f5;color:#103733;font:15px/1.5 system-ui,sans-serif}
main{width:min(920px,94%);margin:28px auto}header{background:#0b3734;color:#fff;padding:32px;border-radius:16px}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.brand{font-size:19px;letter-spacing:-.6px;font-weight:720;display:flex;align-items:center;gap:9px}
header .meta{color:#acf3d5;letter-spacing:.1em;text-transform:uppercase;font-weight:650}
h1{font-size:clamp(28px,5vw,39px);line-height:1.13;letter-spacing:-.04em;margin:28px 0 12px}
h2{font-size:23px;margin:0;letter-spacing:-.03em}h3{margin:22px 0 8px}p{margin:6px 0}header p{max-width:670px;color:#dcf4ea}
section{margin:16px 0;background:white;border-radius:14px;padding:26px 30px;border:1px solid #dfe9e6;overflow-wrap:anywhere}
.meta,small,footer{font-size:13px;font-weight:450;color:#4e6a66}small{display:block}
.check{border-top:1px solid #e1ebe7;padding:13px 0;display:grid;grid-template-columns:1fr 1.2fr 90px;gap:16px;align-items:center}
.check b{text-align:right}.meta+.check{margin-top:20px}.tag{border-radius:8px;font-size:13px;padding:4px 11px;background:#fff3dc;color:#80520a}
.strip{display:flex;gap:3px;margin:6px 0;max-width:235px;print-color-adjust:exact}
.strip i{height:8px;border-radius:2px;flex:1;background:#a5b4b1}
.strip .healthy{background:#008469}.strip .failed{background:#d35b37}
.pass{color:#006651}.fail{color:#ae3c22}.tag.pass{background:#dff7ec}.tag.fail{background:#fff0eb}
aside{padding:15px 19px;margin:12px 0 0;background:#f3f8f6;border-left:3px solid #10846e;font-size:14px}
aside p:last-child{margin-bottom:0}footer{padding:8px 14px}aside,.check{break-inside:avoid}
@media(max-width:620px){header,section{padding:19px}.check{grid-template-columns:1fr auto;gap:4px}.check div+div{grid-column:span 2;font-size:14px}.check b{grid-column:2;grid-row:1}}
@media print{body{background:white;font-size:10pt}main{width:100%;margin:auto}header,section{padding:14px}header{print-color-adjust:exact}section{break-inside:avoid}aside{font-size:10pt}}
"""


def render(review):
    items = review["items"]
    labs = bool(items) and all(x["mode"] == "lab" for x in items)
    scope = "Disposable labs" if labs else "Internal · Contains identifiers"
    intro = (
        "These tests stopped local HTTP providers. The results describe this lab only. "
        "No customer application or 72-hour outage was tested."
        if labs else
        "Each result applies to one configured outage, at the times shown. "
        "Lab and relay results cover test traffic only. Check the date before relying on an assessment."
    )
    contents = "".join(section(item) for item in items)
    if any(c.get("points") for item in items for c in item["results"]):
        contents = ('<p class="meta">Each block is one sample in time order. '
                    'Green indicates success, orange indicates failure and grey indicates missing data. '
                    'Strips appear for up to 32 samples.</p>' + contents)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>AutonomyGuard · Dependency continuity</title><style>{STYLE}</style></head>
    <body><main><header><div class="row"><div class="brand">
    <svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true">
    <path fill="#adf4d0" d="M18 1 33 7v10c0 8-7 14-15 18C10 31 3 25 3 17V7Z"/>
    <path d="M8 18h5l4-9 4 17 3-8h5" stroke="#103733" stroke-width="2.6" fill="none"/></svg>
    AutonomyGuard</div><div class="meta">{scope}</div></div>
    <h1>What kept working offline?</h1><p>{intro}</p></header>
    {contents}<footer>Generated {escape(review['at'])} · Times are sample boundaries.
    A met target requires successful checks through the target at sampled points. Events between checks may be missed.
    Completed results require a healthy baseline, observed isolation, recovery and verified source evidence.
    This HTML copy is unsigned. Keep the original JSON for verification.</footer></main></body></html>""".encode()
