"""Self-contained, script-free handoff for a verified drill. Default to an allowlist."""

from html import escape

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f2f5f4;color:#163635;font:15px/1.5 system-ui,sans-serif}
main{width:min(980px,100%);margin:32px auto;background:white;padding:clamp(18px,5vw,56px);border-top:6px solid #007960}
header,footer,.facts{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{color:#00634f;font-size:19px;font-weight:750}small,footer,th,span{color:#536966;font-size:13px;font-weight:500}
h1{font-size:clamp(28px,4vw,40px);line-height:1.12;letter-spacing:-.04em;margin:38px 0 12px}
h2{font-size:19px;margin:28px 0 8px}p{margin:6px 0 12px}.facts{padding:18px 22px;background:#f0f7f5;margin:24px 0}
.facts b{display:block;font-size:21px}b{color:#00634f}.fail{color:#ac402e}.unknown{color:#945300}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}td,th{padding:11px 6px;border-bottom:1px solid #dae4e0}td,main{overflow-wrap:anywhere}
section{overflow:auto}article{border-left:3px solid #10846e;padding:4px 18px;margin:22px 0;background:#f6faf8}article h2{margin-top:10px}
footer{border-top:1px solid #d5e0dc;padding-top:16px;margin-top:24px}tr,article{break-inside:avoid}
@media(max-width:650px){main{margin:0 auto}th,td{font-size:12px;padding:8px 3px}table{min-width:465px}}
@media print{body{background:white;font-size:11pt}main{width:100%;padding:12px;margin:0}section{overflow:visible}h2{break-after:avoid}}
"""


def seconds(value):
    if value is not None and value >= 3600 and value % 3600 == 0:
        return f"{value // 3600:g} h"
    return "—" if value is None else f"{value:g} s"


def render(doc, private=False):
    if doc.get("verified") is not True:
        raise ValueError("Verified evidence required.")
    r = doc["report"]
    p = r["profile"]
    mode = p["mode"]
    complete = r["phase"] == "complete"
    lab = mode == "lab"
    status = r["status"] if complete else "unknown"
    headline = {
        "fail": "Continuity target missed",
        "pass": "Critical checks met the target",
        "unknown": "More evidence needed",
    }[status]
    scope = {
        "lab": "Disposable lab · This exercise measures a local demonstration only. Customer workloads were outside its scope.",
        "observe": "Read-only observation · These checks measured availability under current conditions. Dependency loss was not tested.",
        "relay": "Dedicated relay · Only traffic sent through the configured lab route was in scope. Other routes may behave differently.",
        "staging": "Staging exercise · A separate witness checks for the planned outage. Conclusions apply only to the sampled paths and conditions.",
    }[mode]
    checks = r["results"]
    critical = [x for x in checks if x["critical"]]
    passing = sum(x["outcome"] == "pass" for x in critical)
    failures = [
        x["firstFailure"] for x in critical if x.get("firstFailure") is not None
    ]
    recovery = (
        "Not applicable"
        if mode == "observe"
        else "Verified"
        if complete
        else "Unconfirmed"
    )
    label = "Internal · Contains identifiers" if private else "Redacted summary"
    extra = ""
    if private:
        metadata = [r["cluster"], p["name"], p["dependency"], r["started"], r["id"]]
        if r.get("guide"):
            g = r["guide"]
            metadata.extend(
                [
                    g["namespace"],
                    g["application"],
                    g.get("dependency") or "No linked dependency",
                ]
            )
        extra = "<p>" + " · ".join(escape(str(s)) for s in metadata) + "</p>"
    rows = []
    for i, c in enumerate(checks, 1):
        name = escape(c["name"]) if private or lab else f"Check {i:02d}"
        outcome = c["outcome"] if complete else "unknown"
        result = {"pass": "Met", "fail": "Missed", "unknown": "Unclear"}[outcome]
        if c.get("samplingGap"):
            result += " · sampling gap"
        rows.append(f"""<tr><td>{name}<br><small>{"Critical" if c["critical"] else "Optional"}</small></td>
        <td>{seconds(c["lastHealthy"])}</td><td>{seconds(c["firstFailure"])}</td>
        <td>{c["observations"]}</td><td>{seconds(c.get("target", p["target"]))}<br><b class="{outcome}">{result}</b></td></tr>""")
    if not complete or status == "unknown":
        advice = "Confirm that normal service has resumed and resolve any missing samples or witness errors. Repeat the exercise before making a continuity claim."
    elif status == "pass":
        advice = "Preserve the current configuration as a reference. Review any optional failures and repeat after the next change with the same checks and target."
    elif mode == "observe":
        advice = "Investigate unhealthy checks during normal operation. Resolve readiness or access issues and establish a healthy baseline before a staging exercise."
    elif lab and p["id"] == "lab-identity":
        advice = "Compare the first failed login with the last successful existing session. Discuss which paths require live identity checks and how to keep public functions available while authentication fails safely."
    elif failures and min(failures) < p["interval"]:
        advice = "Trace the earliest failure to its synchronous dependency. Agree which functions can safely degrade and which must fail closed. Assign a remediation owner and repeat this exercise."
    else:
        advice = "Review the interval between the last healthy and first failed checks. Check cache expiry, lease renewal and retry limits against that interval. Assign an owner and retest after the change."
    changes = r.get("comparison") or []
    trend = ""
    if changes:
        regressions = sum(c["change"] in ("earlier", "regression") for c in changes)
        improved = sum(c["change"] == "improvement" for c in changes)
        trend = f"<p>Compared with the previous matching drill, {improved} checks went from missed to met and {regressions} regressed or failed earlier.</p>"
    if p.get("maxGap"):
        trend += f"<p>Maximum permitted sampling gap · {seconds(p['maxGap'])}</p>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>AutonomyGuard · Continuity assessment</title><style>{STYLE}</style></head>
    <body><main><header>AutonomyGuard <small>Continuity assessment &nbsp; / &nbsp; {label}</small></header>
    <h1>{headline}</h1><p>{scope}</p>{extra}
    <div class="facts"><div><span>Default target</span><b>{seconds(p["target"])}</b></div>
    <div><span>Critical checks met</span><b class="{status}">{passing if complete else "—"} / {len(critical)}</b></div>
    <div><span>First critical failure</span><b>{seconds(min(failures, default=None))}</b></div>
    <div><span>Recovery</span><b>{recovery}</b></div></div>
    <h2>Capability results</h2><section><table><thead><tr><th>Capability</th><th>Last healthy¹</th><th>First failure</th><th>Samples</th><th>Target</th></tr></thead>
    <tbody>{"".join(rows)}</tbody></table></section>
    <p><small>¹ Last healthy sample before the first failure, or latest healthy sample if no failure was seen.
    Times start at {"observation" if mode == "observe" else "verified isolation"}. A dash means no such sample was recorded.
    The planned window was {seconds(p["duration"])} with a {seconds(p["interval"])} sampling interval. Events between samples may be missed.</small></p>
    {trend}<article><h2>Recommended next step</h2><p>{advice}</p></article>
    <footer><span>AutonomyGuard · Evidence HMAC verified at export</span><span>Keep the original JSON for independent verification.</span></footer>
    </main></body></html>""".encode()
