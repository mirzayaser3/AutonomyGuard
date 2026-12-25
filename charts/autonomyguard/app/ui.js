"use strict";
const $ = (s) => document.querySelector(s),
  esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
const paths = {
  fleet: "M3 3h7v7H3z M14 3h7v7h-7z M8.5 15h7v6h-7z M6 10v2h12v-2 M12 12v3",
  resources: "M3 3h18v6H3z M3 15h18v6H3z M7 6h1 M7 18h1",
  home: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  net: "M9 3h6v5H9z M2 16h6v5H2z M16 16h6v5h-6z M12 8v4M5 16v-4h14v4",
  time: "M3 12a9 9 0 1 0 2-6L3 8 M3 3v5h5 M12 7v5l3 2",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2",
  exit: "M10 4H4v16h6 M9 12h12l-5-5 M21 12l-5 5",
  play: "M6 4l13 8-13 8z",
  down: "M12 3v12m-5-5 5 5 5-5 M4 16v4h16v-4",
  arrow: "M3 12h17m-6-6 6 6-6 6",
  shield: "M12 2l9 4v6q0 6-9 10-9-4-9-10V6z M8 12l3 3 5-6",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 11v5m0-9v.4",
  close: "M6 6l12 12M6 18 18 6",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  right: "M9 5l7 7-7 7",
  stop: "M5 5h14v14H5z",
  file: "M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h4",
};
const icon = (name, size = 17) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
const brand = `<div class="brand"><svg viewBox="0 0 36 36" aria-hidden="true"><path fill="#00785f" d="M18 1 33 7v10c0 8-7 14-15 18C10 31 3 25 3 17V7Z"/><path d="M8 18h5l4-9 4 17 3-8h5" stroke="#c0ffe3" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>AutonomyGuard</div>`;
$("#brand").innerHTML = $("#logo").innerHTML = brand;
$("#logout").innerHTML = icon("exit", 18);
let token = sessionStorage.getItem("ag") || "",
  data,
  selected,
  runtime,
  fleetReport,
  inv,
  toastTimeout,
  timer,
  tick = 0;
const label = {
  pass: "Passed",
  fail: "Failed",
  unknown: "Inconclusive",
  running: "Running",
  cancelled: "Cancelled",
  lab: "Local lab",
  staging: "Staging",
  observe: "Observation",
  relay: "Timed relay",
  missing: "No evidence",
  stale: "Expired",
  invalid: "Invalid",
  incomplete: "Incomplete",
  unavailable: "Offline",
  ready: "Ready",
  partial: "Partial",
  regression: "Regression",
  earlier: "Earlier failure",
  later: "Later failure",
  improvement: "Improved",
  unchanged: "No change",
};
const pill = (s) => `<span class="pill ${esc(s)}">${esc(label[s] || s)}</span>`;
const sec = (n) =>
  n == null
    ? "—"
    : n >= 3600
      ? +(n / 3600).toFixed(2) + "h"
      : n >= 120
        ? +(n / 60).toFixed(2) + "m"
        : +n.toFixed(2) + "s";
const date = (s) =>
  new Date(s).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
const note = (s, cls = "") =>
  `<div class="note ${cls}">${icon("info")}<span>${esc(s)}</span></div>`;
const spec = (pairs) =>
  `<div class="spec">${pairs.map(([k, v]) => `<div class="between"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div>`;
const table = (heads, rows) =>
  `<div class="tablewrap"><table><thead><tr>${heads.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
const title = (t, p, a = "") =>
  `<div class="between titlebar"><div><h1>${esc(t)}</h1><p>${esc(p)}</p></div><div class="actions">${a}</div></div>`;
const launch = () =>
  data.role === "viewer"
    ? ""
    : `<button data-action="run">${icon("play", 15)}Plan a drill</button>`;
function toast(message) {
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => ($("#toast").hidden = true), 5500);
}
function logout() {
  token = "";
  data = runtime = fleetReport = inv = selected = catalogDoc = null;
  picked.clear();
  Object.assign(filters, {
    namespace: "",
    kind: "",
    query: "",
    label: "",
    state: "",
    page: 0,
  });
  sessionStorage.removeItem("ag");
  $("#token").value = "";
  $("#signin").hidden = false;
  $("#workspace").hidden = true;
  $("#content").innerHTML = "";
  $("#dialog").close();
  clearTimeout(timer);
  tick++;
}
$("#logout").onclick = logout;
async function api(url, body) {
  const res = await fetch(url, {
    headers: {
      Authorization: "Bearer " + token,
      "Content-Type": "application/json",
    },
    method: body ? "POST" : "GET",
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    logout();
    throw Error("Check your access token and try again.");
  }
  const doc = await res.json();
  if (!res.ok) throw Error(doc.error || "Request failed");
  return doc;
}
$("#login").onsubmit = async (e) => {
  e.preventDefault();
  token = $("#token").value.trim();
  $("#loginerror").textContent = "";
  await refresh();
};
function history(rows, full = false) {
  return `<section class="panel history"><div class="between"><h2>${full ? "All drills" : "Recent drills"}</h2>${full ? `<small>${rows.length} retained</small>` : '<button class="plain" data-action="history">View history ' + icon("arrow", 15) + "</button>"}</div>${!rows.length ? '<div class="empty">' + icon("time", 26) + "<h3>No drills yet</h3><p>Results will appear here after you start a drill.</p></div>" : table(["Drill", "Environment", "Started", "Target", "Result", ""], rows.map((r) => `<tr data-open="${r.id}"><td><button class="plain" data-open="${r.id}">${esc(r.profile.name)}</button></td><td>${pill(r.profile.mode)}</td><td>${date(r.started)}</td><td>${sec(r.profile.target)}</td><td>${pill(r.status)}</td><td>${icon("right", 15)}</td></tr>`).join(""))} </section>`;
}
const flow = (a, b) =>
  `<div class="flow"><div class="node">${a}</div>${icon("arrow", 22)}<div class="stack">${b}</div></div>`;
const chip = (v, k = "") =>
  `<div class="chip"><span>${esc(k)}</span>${esc(v)}</div>`;
const topology = () =>
  `<section class="panel"><h2>Configured dependencies</h2><p>Each drill tracks the capabilities shown on the right.</p>${data.profiles.map((p) => flow(`<b>${esc(p.dependency)}</b><br><small>${label[p.mode]}</small>`, p.checks.map((c) => chip(c.name)).join(""))).join("")}</section>`;
function first() {
  if (data.role === "viewer")
    return note(
      "Read-only access. Completed drills will appear here once an operator runs them.",
    );
  return `<section class="panel chooseApp between"><div><h2>Check an existing application</h2><p>Select Kubernetes resources by name, namespace or label.</p></div><button data-action="resources">${icon("resources")}Choose resources</button></section><div class="split"><section class="preview"><div class="eyebrow">BUILT-IN LAB</div><h2>How long can your service run on its own?</h2><p>Pause a disposable identity issuer and watch what happens to existing sessions and new sign-ins.</p><button data-action="run">${icon("play", 15)}Plan your first drill</button>
<svg class="art" viewBox="0 0 320 320" aria-hidden="true"><g fill="none" stroke="#8ad9bd" stroke-width="1">${Array.from({ length: 15 }, (_, i) => `<ellipse rx="${55 + i * 6}" ry="${55 + i * 4}" cx="160" cy="160" transform="rotate(${i * 8} 160 160)" opacity="${0.85 - i * 0.045}"/>`).join("")}</g><g transform="translate(128 128) scale(2.7)" fill="none" stroke="#bafbd5" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="${paths.shield}"/></g><g fill="#bafbd5"><circle cx="160" cy="46" r="5"/><circle cx="81" cy="225" r="4"/><circle cx="220" cy="208" r="4"/></g></svg>
</section><section class="panel"><h2>Lab settings</h2>${spec([
    ["Isolation window", sec(data.profiles[0].duration)],
    ["Lease lifetime", sec(data.profiles[0].lease)],
    ["Sampling interval", "1s"],
    ["External targets", "None"],
  ])}${note("The lab runs inside this installation. It leaves your Kubernetes workloads untouched.")}</section></div>${topology()}${history([])}`;
}
function lanes(r) {
  const p = r.profile,
    rows = r.samples.filter(
      (x) =>
        (x.phase === "isolated" && x.witness.down) || x.phase === "observation",
    );
  const width = p.duration;
  const blocks = (i) =>
    rows
      .map((x, j) => {
        const a = Math.max(0, Math.min(width, x.elapsed) - p.interval / 2),
          b = Math.min(
            width,
            (rows[j + 1]?.elapsed ?? x.elapsed + p.interval) - p.interval / 2,
            x.elapsed + p.interval * 0.75,
          );
        return `<i class="${x.checks[i].ok == null ? "gap" : x.checks[i].ok ? "" : "bad"}" title="${esc(sec(x.elapsed) + " · " + x.checks[i].detail)}" style="left:${(100 * a) / width}%;width:${Math.max(0.01, (100 * (b - a)) / width)}%"></i>`;
      })
      .join("");
  return `<section class="panel"><div class="between legend"><div><h2>Capability timeline</h2><p>${p.mode === "observe" ? "Time since observation began" : "Time since verified isolation"}</p></div><div class="keys"><span class="key"><i></i>Healthy</span><span class="key"><i class="bad"></i>Failed</span>${p.source ? `<span class="key"><i class="gap"></i>Unknown</span>` : ""}</div></div><div class="lanes">${p.checks
    .map((c, i) => {
      const result = r.results[i],
        last = rows.at(-1),
        first = result?.firstFailure;
      return `<div class="lane"><div class="between"><b>${esc(c.name)} · ${sec(c.target ?? p.target)} target</b><small class="${first != null ? "fail" : last ? "green" : ""}">${first != null ? "First failure at " + sec(first) : last ? (result?.reason ? "Incomplete signal" : "Healthy through " + sec(last.elapsed)) : "Awaiting samples"}</small></div><div class="track">${blocks(i)}<em title="Target" style="left:${(100 * (c.target ?? p.target)) / width}%"></em></div></div>`;
    })
    .join(
      "",
    )}<div class="scale">${[0, 0.25, 0.5, 0.75, 1].map((f) => "<span>" + sec(f * p.duration) + "</span>").join("")}</div></div>
 <small>Dashed lines mark each operation’s target. Each block represents a sample. Blank space has no observations.</small>${note(r.message, r.status === "fail" ? "fail" : "")}</section>`;
}
function continuityView(review) {
  const view = (item) => {
    const status = pill(item.status);
    const open = item.id
      ? `<button class="plain" data-open="${esc(item.id)}">Open drill ${icon("arrow")}</button>`
      : "";
    const rows = item.results.map((c) => {
      const prev = item.comparison.find((x) => x.name === c.name);
      const state = c.samplingGap
        ? "Gap in sampling"
        : c.firstFailure == null
          ? c.lastHealthy == null ? "No reading" : "Through " + sec(c.lastHealthy)
          : c.lastHealthy == null
            ? "Failed at first check"
            : sec(c.lastHealthy) + " to " + sec(c.firstFailure);
      return `<tr><td><b>${esc(c.name)}</b><br><small>${c.critical ? "Required" : "Optional"}</small></td>
        <td>${sec(c.target)}</td><td>${esc(state)}</td>
        <td>${prev ? pill(prev.previous) : "—"}</td><td>${pill(c.outcome)}</td>
        <td>${prev ? pill(prev.change) : "—"}</td></tr>`;
    });
    return `<section class="panel more review">
      <div class="between"><div><h2>${esc(item.name)}</h2>
      <p>${esc(item.dependency)} · ${esc(label[item.mode])} · ${sec(item.duration)} window${item.maxGap ? " · " + sec(item.maxGap) + " gap limit" : ""}</p></div>
      <div class="actions">${status}${open}</div></div>
      ${item.ended ? "<small>Completed " + esc(new Date(item.ended).toLocaleString()) + "</small>" : ""}
      ${rows.length ? table(["Operation", "Target", "Observed window¹", "Previous", "Latest", "Change"], rows.join("")) : note(item.message || (item.status === "missing" ? "No matching drill. Choose Plan to review the exercise." : "Wait for verified results or check the original drill."))}
      ${item.actions.map((a) => `<article class="advice"><h3>${esc(a.title)}</h3><p>${esc(a.evidence)}</p><div>${esc(a.action)}</div><p><strong>Retest</strong> · ${esc(a.verify)}</p></article>`).join("")}
    </section>`;
  };
  const sections = [
    ["staging", "Staging", "Only approved outages with an independent witness appear here."],
    ["relay", "Dedicated relay", "Results apply only to traffic using the test route."],
    ["lab", "Disposable labs", "These local exercises do not measure your workloads."],
  ];
  return title("Continuity review", "Latest matching drills for each dependency. Check the completion dates before use.",
    '<button class="sub" data-action="continuityReport" title="Includes internal names">' + icon("down") + "Internal report</button>" + launch()) +
    sections.map(([mode, heading, hint]) => {
      const group = review.items.filter((item) => item.mode === mode);
      if (!group.length) return "";
      const met = group.filter((i) => i.status === "pass").length;
      const missed = group.filter((i) => i.status === "fail").length;
      return `<section class="reviewHeader"><h2>${heading}</h2><p>${hint}</p>
        <div class="reviewCounts"><b>${met} met target</b><b>${missed} missed</b><span>${group.length - met - missed} unconfirmed</span></div></section>`
        + group.map(view).join("");
    }).join("") + '<p>¹ A range marks the last healthy and first failed samples. Events between checks may be missed. Open a drill to download evidence.</p>';
}

function dashboard(doc, detail) {
  const r = doc.report,
    p = r.profile,
    live = r.status === "running",
    first = r.results
      .filter((x) => x.critical && x.firstFailure != null)
      .sort((a, b) => a.firstFailure - b.firstFailure)[0];
  const required = r.results.filter((x) => x.critical);
  const good = required.filter((x) => x.outcome === "pass").length;
  const incomplete = !live && (r.phase !== "complete" || !doc.verified);
  const viewer = data.role === "viewer";
  const button = live
    ? viewer
      ? ""
      : `<button class="danger" data-action="stop">${icon("stop", 14)}Stop drill</button>`
    : !doc.verified
      ? ""
      : `<button class="sub" data-action="report" title="Download a redacted HTML file">${icon("down")}Shareable report</button>` +
        (viewer
          ? ""
          : `<button class="sub" data-action="internal" title="Includes internal names">Internal report</button><button class="sub" data-action="export">Evidence</button>`);
  const kpi = (i, name, value, hint, cls = "") =>
    `<div><div class="label">${icon(i)}${name}</div><div class="value ${cls}">${esc(value)}</div><small>${esc(hint)}</small></div>`;
  const phase = r.phase.replaceAll("_", " ");
  let out = title(
    detail ? p.name : "Operational autonomy",
    detail ? "Drill " + r.id : p.name + " · " + date(r.started),
    button + (data.runs[0]?.status === "running" ? "" : launch()),
  );
  out += `<div class="cards">${kpi("shield", "Drill result", label[r.status], live ? phase : p.mode === "observe" ? "Read-only observation" : "Recovery " + (r.phase === "complete" ? "verified" : "unconfirmed"), r.status)}
 ${kpi("clock", "First required failure", sec(first?.firstFailure), first?.name ?? "No observed failures")}
 ${kpi("pulse", "Reached target", incomplete ? "—" : good + " / " + required.length, "Required operations")}
 ${kpi("time", p.mode === "observe" ? "Observation window" : "Isolation window", sec(p.duration), "Sample every " + sec(p.interval))}</div>
 <div class="split">${lanes(r)}<section class="panel"><div class="between"><h2>Drill details</h2>${pill(p.mode)}</div>
 ${spec([
   [
     p.source === "status"
       ? "Signal source"
       : p.source === "http"
         ? "HTTP GET"
         : "Dependency",
     p.dependency,
   ],
   ...(r.guide
     ? [
         ["Application", r.guide.application],
         ["Scope", r.guide.namespace],
       ]
     : []),
   ...(p.maxGap ? [["Maximum gap", sec(p.maxGap)]] : []),
   ...(r.configCache != null ? [["Local rules", r.configCache ? "Snapshot enabled" : "Live lookup only"]] : []),
   ["Started", date(r.started)],
   ["Phase", phase],
   ["Sample rounds", r.sampleCount],
   [
     "Evidence",
     live ? "Collecting" : doc.verified ? "HMAC verified" : "Check failed",
   ],
 ])}
 ${p.mode === "lab" ? note("Local experiment with disposable services. These results apply only to this lab.") : p.source === "status" ? note("Status reported by Kubernetes. This check does not send application traffic or introduce faults.") : p.mode === "observe" ? note("Read-only GET checks. These samples measure availability without isolating a dependency.") : p.mode === "relay" ? note(r.relay ? `Relay requests · ${r.relay.success} successful · ${r.relay.blocked} blocked · ${r.relay.errors} origin errors` : "Only clients using this relay are affected.") : note("Operator-managed isolation. Always restore the external dependency, even after stopping a drill.")}
 </section></div>`;
  if (doc.verified && r.advice?.length)
    out += `<section class="panel more"><h2>Recommendations</h2><p>Derived from the recorded samples. Review each action before making changes.</p>${r.advice.map((a) => `<article class="advice"><h3>${esc(a.title)}</h3><p>${esc(a.evidence)}</p><div>${esc(a.action)}</div><p><strong>Verify</strong> · ${esc(a.verify)}</p></article>`).join("")}</section>`;
  if (r.comparison.length)
    out += `<section class="panel more"><div class="between"><h2>Before and after</h2><button class="plain" data-open="${r.baseline}">Previous run ${icon("arrow")}</button></div>${table(["Capability", "Previous failure", "Current failure", "Result"], r.comparison.map((c) => `<tr><td>${esc(c.name)}</td><td>${sec(c.previousFailure)}</td><td>${sec(c.currentFailure)}</td><td>${pill(c.change)}</td></tr>`).join(""))}</section>`;
  if (detail) {
    out += `<section class="panel more"><h2>Capability evidence</h2>${table(["Name", "Required", "Last healthy before failure", "First failure", "Detail", "Peak latency", "Target"], r.results.map((c) => `<tr><td>${esc(c.name)}</td><td>${c.critical ? "Yes" : "No"}</td><td>${sec(c.lastHealthy)}</td><td>${sec(c.firstFailure)}</td><td>${esc(c.reason ?? "—")}</td><td>${c.peakMs == null ? "—" : esc(c.peakMs) + " ms"}</td><td>${sec(c.target ?? p.target)} ${pill(incomplete ? "unknown" : c.outcome)}</td></tr>`).join(""))}</section>`;
    out += `<section class="panel more"><h2>Probe log</h2><p>Latest 100 rounds. Download evidence for the full record.</p>${table(
      ["Time", "Phase", "Witness", ...p.checks.map((c) => c.name)],
      r.samples
        .slice(-100)
        .reverse()
        .map(
          (s) =>
            `<tr><td>${date(s.at)}</td><td>${s.phase}</td>${[s.witness, ...s.checks].map((c) => `<td class="${c.ok == null ? "" : c.ok ? "green" : "fail"}">${esc(c.detail)}<br><small>${c.ms == null ? "" : esc(c.ms) + " ms"}</small></td>`).join("")}</tr>`,
        )
        .join(""),
    )}</section>`;
  } else out += history(data.runs.slice(0, 5));
  return out;
}
function traffic() {
  const r = runtime;
  let msg =
    r.state === "disabled"
      ? "Connect an in-cluster Prometheus with Istio metrics to discover HTTP traffic."
      : r.state === "error"
        ? "Telemetry unavailable. Check the Prometheus URL, permissions and reachability."
        : r.state === "starting"
          ? "Waiting for the first telemetry query."
          : `${r.namespace} · ${date(r.at)} · Estimated calls over five minutes, up to 200 edges.${r.edges.length ? "" : " No matching traffic observed."}`;
  return `<section class="panel traffic"><div class="between"><h2>Observed traffic</h2>${pill(r.state)}</div><p>${esc(msg)}</p>${r.edges.length ? table(["Calling workload", "Destination", "Requests"], r.edges.map((e) => `<tr><td>${esc(e.source)}</td><td>${esc(e.destination)}</td><td>${esc(e.requests)}</td></tr>`).join("")) : ""}${r.relay ? flow("HTTP relay", chip(r.relay.upstream, `${r.relay.success} successful · ${r.relay.blocked} blocked · ${r.relay.errors} errors since startup`)) : ""}</section>`;
}
function fleetView() {
  const intro = title(
    "Fleet comparison",
    "Compare recent checks from independent installations.",
  );
  let html =
    intro +
    `<section class="panel"><div class="between"><h2>Fleet report</h2>${fleetReport ? '<button class="plain" data-action="clear">Clear report</button>' : ""}</div><p>Export with <code>python3 guard.py fleet --member east=8080 --member west=18080</code>. Open a trusted JSON file here. It stays in this tab.</p><input type="file" id="fleetfile" aria-label="Open fleet JSON" accept=".json,application/json"></section>`;
  if (!fleetReport) return html;
  const { sites, created, maxAge } = fleetReport;
  let ids = [
    ...new Set(sites.flatMap((s) => s.results.map((r) => r.profile))),
  ].sort();
  const rows = ids
    .map((id) => {
      const group = sites.map((site) =>
        site.results.find((r) => r.profile === id),
      );
      const signatures = new Set(group.map((row) => row?.signature));
      const state = group.map((row, i) => {
        if (sites[i].error) return "unavailable";
        if (!row) return "missing";
        if (!["pass", "fail"].includes(row.status))
          return [
            "unknown",
            "cancelled",
            "missing",
            "invalid",
            "running",
          ].includes(row.status)
            ? row.status
            : "invalid";
        if (row.verified !== true || !Number.isFinite(Date.parse(row.ended)))
          return "invalid";
        const age = (Date.now() - Date.parse(row.ended)) / 1000;
        return age > maxAge || age < -60 ? "stale" : row.status;
      });
      const comparable =
        signatures.size === 1 &&
        state.every((v) => ["pass", "fail"].includes(v));
      const status = comparable
        ? state.includes("fail")
          ? "fail"
          : "pass"
        : "incomplete";
      return `<tr><td><b>${esc(group.find(Boolean)?.name || id)}</b><br><small>${esc(id)} · ${signatures.size > 1 ? "Profile mismatch or missing" : esc(group[0]?.mode)}</small></td>${group.map((r, i) => `<td>${pill(state[i])}<br><small>${r?.ended ? esc(date(r.ended)) : ""}${Number.isFinite(r?.firstFailure) ? " · failure " + sec(r.firstFailure) : ""}</small></td>`).join("")}<td>${pill(status)}</td></tr>`;
    })
    .join("");
  return (
    html +
    `<section class="panel more"><h2>${sites.length} installations</h2><p>Collected ${esc(date(created))} · Maximum age ${sec(maxAge)}</p>${table(["Profile", ...sites.map((s) => s.alias + " · " + (s.cluster || "Offline")), "Fleet"], rows)}${note("The source checks each run’s HMAC. The exported summary is unsigned. Only matching profiles with current evidence count toward a fleet verdict.")}</section>`
  );
}
document.addEventListener("change", async (e) => {
  if (e.target.id !== "fleetfile" || !e.target.files.length) return;
  const file = e.target.files[0];
  try {
    if (file.size > 2097152) throw Error();
    const report = JSON.parse(await file.text());
    const sites = report.sites;
    if (
      report.schema !== "autonomyguard.fleet/v1" ||
      !Number.isSafeInteger(report.maxAge) ||
      report.maxAge < 1 ||
      !Array.isArray(sites) ||
      sites.length < 2 ||
      sites.length > 32 ||
      sites.some(
        (s) =>
          typeof s.alias !== "string" ||
          !Array.isArray(s.results) ||
          s.results.length > 47 ||
          s.results.some(
            (r) =>
              typeof r.profile !== "string" ||
              !/^[a-f0-9]{64}$/.test(r.signature),
          ),
      )
    )
      throw Error();
    const ids = sites.filter((s) => !s.error).map((s) => s.installation);
    if (
      new Set(ids).size !== ids.length ||
      !token ||
      location.hash !== "#fleet"
    )
      throw Error();
    fleetReport = report;
    $("#content").innerHTML = fleetView();
  } catch {
    fleetReport = null;
    toast("Choose a valid AutonomyGuard fleet JSON file up to 2 MiB.");
  }
});
function inventory() {
  const i = inv,
    groups = i.workloads;
  return (
    title(
      "Dependencies",
      i.namespace
        ? "Kubernetes inventory · " + i.namespace
        : "No Kubernetes inventory configured",
    ) +
    traffic() +
    topology() +
    `<section class="panel more"><div class="between"><h2>Declared workload references</h2>${pill(i.state)}</div>
 ${i.state === "disabled" ? note("Enable inventory in Helm to list workload references in the selected namespace.") : "<p>Scanned " + date(i.scanned) + " · " + groups.length + " workloads · " + i.policies.length + " network policies</p>" + note("These references come from workload specs. They do not prove network use, reachability or policy enforcement.")}
 ${i.errors.map((e) => note(e, "fail")).join("")}
 ${groups.map((w) => flow("<b>" + esc(w.name) + "</b><br><small>" + esc(w.kind) + "</small>", w.targets.map((t) => chip(t.name, t.kind)).join(""))).join("")}
 ${i.policies.length ? '<div class="line"></div><h3>Network policies</h3><div class="stack more">' + i.policies.map((x) => chip(x.name, x.types.join(", "))).join("") + "</div>" : ""}</section>`
  );
}
let catalogDoc = null;
const picked = new Set();
const filters = {
  namespace: "",
  kind: "",
  query: "",
  label: "",
  state: "",
  page: 0,
};
const choice = (value, label) =>
  `<option value="${esc(value)}">${esc(label)}</option>`;
const choices = (name, title, values) =>
  `<label>${esc(title)}<select data-filter="${name}">${choice("", "All " + title.toLowerCase())}${values.map((v) => choice(v, v)).join("")}</select></label>`;
const stateOf = (r) =>
  r.ok === true ? "Positive" : r.ok === false ? "Negative" : "Unknown";
function matched() {
  return (catalogDoc?.items || []).filter(
    (r) =>
      (!filters.namespace || r.namespace === filters.namespace) &&
      (!filters.kind || r.kind === filters.kind) &&
      (!filters.state || stateOf(r) === filters.state) &&
      (!filters.label ||
        Object.entries(r.labels).some(
          ([k, v]) => k + "=" + v === filters.label,
        )) &&
      (!filters.query ||
        [
          r.name,
          r.kind,
          r.namespace,
          ...Object.entries(r.labels).map(([k, v]) => k + "=" + v),
        ]
          .join(" ")
          .toLowerCase()
          .includes(filters.query.toLowerCase())),
  );
}
function catalogPage() {
  const d = catalogDoc;
  const h = title(
    "Resources",
    d.state === "disabled"
      ? "Inventory disabled"
      : `${d.namespaces[0] === "*" ? "All namespaces" : d.namespaces.join(", ")} · Scanned ${date(d.scanned)}`,
    `<button class="sub" data-action="rescan">Refresh list</button>`,
  );
  if (d.state === "disabled")
    return (
      h +
      note(
        "Enable inventory in Helm to select resources. Configured drills remain available in Overview.",
      )
    );
  const items = d.items;
  const unique = (vals) => [...new Set(vals)].sort();
  const labels = unique(
    items.flatMap((r) => Object.entries(r.labels).map(([k, v]) => k + "=" + v)),
  );
  const intro = `<section class="panel picker">
   <div class="between"><div><h2>Choose what to check</h2><p>Read Kubernetes status without changing workloads. Select across pages or choose every match.</p></div><span class="pill observe">Read only</span></div>
   <div class="filters"><label>Search<input type="search" placeholder="Name, application or label" value="${esc(filters.query)}" data-filter="query"></label>
   ${choices("namespace", "Namespaces", unique(items.map((r) => r.namespace)))}
   ${choices("kind", "Kinds", unique(items.map((r) => r.kind)))}
   ${choices("label", "Labels", labels)}
   ${choices("state", "Signals", ["Positive", "Negative", "Unknown"])}</div>
   <div id="resourceRows"></div>
 </section>`;
  return (
    h +
    d.errors.map((e) => note(e, "fail")).join("") +
    intro +
    note(
      "A positive signal describes the resource’s reported condition. Use an HTTP check to measure an application response. Unknown signals remain inconclusive.",
    )
  );
}
function renderSelection() {
  const root = $("#resourceRows");
  if (!root || !catalogDoc) return;
  const list = matched(),
    limit = catalogDoc.limit;
  const pageSize = 30,
    pages = Math.max(1, Math.ceil(list.length / pageSize));
  filters.page = Math.max(0, Math.min(filters.page, pages - 1));
  const visible = list.slice(
    filters.page * pageSize,
    (filters.page + 1) * pageSize,
  );
  const n = picked.size;
  const checked = list.length && list.every((r) => picked.has(r.id));
  const tooMany = new Set([...picked, ...list.map((r) => r.id)]).size > limit;
  const isRunning = data.runs[0]?.status === "running";
  const bar = `<div class="between pickerbar"><div class="row"><button class="sub" data-action="pickall" ${!list.length || tooMany ? "disabled" : ""}>${checked ? "Deselect" : "Select"} all ${list.length} matches</button>
 <button class="plain" data-action="unpick" ${n ? "" : "disabled"}>Clear</button></div><div class="row"><strong aria-live="polite">${n} selected</strong>
 <button data-action="review" ${!n || isRunning ? "disabled" : ""}>${isRunning ? "Drill in progress" : "Review checks"} ${icon("arrow")}</button></div></div>`;
  const rows = visible
    .map((r) => {
      const name =
        r.labels["app.kubernetes.io/name"] ||
        r.labels.app ||
        r.labels["app.kubernetes.io/part-of"] ||
        "";
      const active = picked.has(r.id);
      return `<tr class="${active ? "chosen" : ""}"><td><input aria-label="Select ${esc(r.namespace + " " + r.kind + " " + r.name)}" type="checkbox" data-resource="${esc(r.id)}" ${active ? "checked" : n >= limit ? "disabled" : ""}></td>
   <td><b>${esc(r.name)}</b>${name ? `<br><small>${esc(name)}</small>` : ""}</td>
   <td>${esc(r.namespace)}</td><td>${esc(r.kind)}</td>
   <td><span class="signal ${stateOf(r)}">${esc(r.detail)}</span></td>
   <td>${r.http ? '<span class="pill observe">GET</span>' : "Status"}</td></tr>`;
    })
    .join("");
  root.innerHTML =
    bar +
    (tooMany
      ? note(
          "Select up to " +
            limit +
            " resources in one run. Narrow the filter or use CLI batches for larger groups.",
        )
      : "") +
    (rows
      ? table(
          ["", "Resource", "Namespace", "Kind", "Kubernetes signal", "Checks"],
          rows,
        )
      : note(
          catalogDoc.items.length
            ? "No resources matched these filters."
            : "No resources found. Verify the namespace and inventory permissions.",
        )) +
    `<div class="between footpager"><small>${list.length} of ${catalogDoc.items.length} resources</small><div class="row"><button class="plain" data-action="prev" ${filters.page === 0 ? "disabled" : ""}>Previous</button><small>${filters.page + 1} / ${pages}</small><button class="plain" data-action="next" ${filters.page + 1 >= pages ? "disabled" : ""}>Next</button></div></div>`;
}
function mountCatalog() {
  for (const el of document.querySelectorAll("[data-filter]")) {
    const key = el.dataset.filter;
    if (el.tagName === "SELECT") {
      el.value = filters[key];
      if (el.selectedIndex < 0) el.value = "";
    }
    filters[key] = el.value;
    el.oninput = () => {
      filters[key] = el.value;
      filters.page = 0;
      renderSelection();
    };
  }
  renderSelection();
}
document.addEventListener("change", (e) => {
  const id = e.target.dataset.resource;
  if (!id) return;
  if (e.target.checked) picked.add(id);
  else picked.delete(id);
  renderSelection();
  const next = document.querySelector('[data-resource="' + id + '"]');
  if (next) next.focus({ preventScroll: true });
});
function reviewChecks() {
  const list = catalogDoc.items.filter((r) => picked.has(r.id));
  if (!list.length || list.length !== picked.size)
    return toast("Refresh the selection first.");
  const paths =
    list.length <= 8 && list.every((r) => r.http) ? catalogDoc.httpPaths : [];
  const dialog = $("#dialog");
  dialog.innerHTML = `<div class="between"><h2>Review checks</h2><button class="plain" aria-label="Close" data-action="close">${icon("close")}</button></div>
 <label for="checkMode">Measurement</label><select id="checkMode">${choice("", "Kubernetes status")}${paths.map((p) => choice(p, "HTTP GET " + p)).join("")}</select>
 <label for="checkTime">Observation window</label><select id="checkTime"><option value="30">30 seconds</option><option value="60" selected>1 minute</option><option value="300">5 minutes</option><option value="900">15 minutes</option></select>
 <div id="reviewSummary"></div>
 <div class="actions"><button class="sub" data-action="close">Cancel</button><button data-action="observe">Start observation</button></div>`;
  function review() {
    const path = $("#checkMode").value;
    const text = path
      ? "Confirm that these GET requests are safe for the selected Services. Only HTTP 200 counts as success."
      : "Each status is sampled every 10 seconds. Objects without a conclusive condition can make the result inconclusive.";
    $("#reviewSummary").innerHTML =
      `<p>${list.length} selected · No outage</p><div class="selectedItems">${list.map((r) => `<div>${esc(path ? r.http + path : [r.namespace, r.kind, r.name].join("/"))}</div>`).join("")}</div>${note(text)}` +
      (!paths.length
        ? "<small>For HTTP checks, enable inventory.httpPaths and choose up to eight eligible Services.</small>"
        : "");
  }
  $("#checkMode").onchange = review;
  review();
  dialog.showModal();
}
async function loadResources(force = false) {
  const result = await api(force ? "/api/resources/refresh" : "/api/resources");
  if (!token || location.hash !== "#resources") return;
  catalogDoc = result;
  const valid = new Set(result.items.map((x) => x.id));
  let removed = 0;
  for (const id of picked)
    if (!valid.has(id)) {
      picked.delete(id);
      removed++;
    }
  if (removed)
    toast(
      "Some selected resources are no longer in scope. Review your selection.",
    );
}

async function refresh() {
  clearTimeout(timer);
  if (!token) {
    logout();
    return;
  }
  const seq = ++tick,
    hash = location.hash.slice(1) || "overview";
  try {
    const next = await api("/api/overview");
    if (seq !== tick) return;
    data = next;
    sessionStorage.setItem("ag", token);
    $("#token").value = "";
    $("#signin").hidden = true;
    $("#workspace").hidden = false;
    $("#scope").textContent =
      data.cluster || data.namespace || "Local workspace";
    const menu = [
      ["overview", "home", "Overview"],
      ["continuity", "shield", "Continuity"],
      ["guide", "play", "Plan"],
      ["resources", "resources", "Resources"],
      ["dependencies", "net", "Dependencies"],
      ["history", "time", "History"],
      ["fleet", "fleet", "Fleet"],
    ];
    const viewer = data.role === "viewer";
    if (viewer) {
      $("#scope").textContent = "Viewer";
      if (
        !["overview", "history"].includes(hash) &&
        !hash.startsWith("drill/")
      ) {
        location.hash = "overview";
        return;
      }
    }
    $("#nav").innerHTML = menu
      .filter(([key]) => !viewer || ["overview", "history"].includes(key))
      .map(
        ([key, i, name]) =>
          `<a href="#${key}" class="${hash === key || (key === "history" && hash.startsWith("drill/")) ? "on" : ""}">${icon(i)}${name}</a>`,
      )
      .join("");
    let html, guideDoc;
    if (hash === "guide") {
      $("#content").innerHTML = title(
        "Plan a drill",
        "Loading applications and dependencies…",
      );
      guideDoc = await api("/api/guide");
      if (seq !== tick) return;
      html = guideView(guideDoc);
    } else if (hash === "resources") {
      $("#content").innerHTML = title(
        "Resources",
        "Loading Kubernetes resource status…",
      );
      await loadResources();
      if (seq !== tick || !catalogDoc) return;
      html = catalogPage();
    } else if (hash === "continuity") html = continuityView(await api("/api/continuity"));
    else if (hash === "fleet") html = fleetView();
    else if (hash === "dependencies") {
      [inv, runtime] = await Promise.all([
        api("/api/inventory"),
        api("/api/runtime"),
      ]);
      html = inventory();
    } else if (hash === "history")
      html =
        title(
          "Drill history",
          "Showing the latest " + data.retention + " retained drills.",
          data.runs[0]?.status === "running" ? "" : launch(),
        ) +
        history(data.runs, true) +
        (viewer ? "" : activityTable(await api("/api/activity")));
    else {
      const detail = hash.startsWith("drill/"),
        row = detail
          ? data.runs.find((x) => x.id === hash.slice(6))
          : data.runs[0];
      if (row) {
        const doc = await api("/api/runs/" + row.id);
        if (seq !== tick) return;
        selected = doc.report.id;
        html = dashboard(doc, detail);
      } else if (detail)
        html = title(
          "Drill unavailable",
          "This run may have expired from retention.",
          '<button data-action="history">Drill history</button>',
        );
      else
        html =
          title(
            "Operational autonomy",
            "Measure which capabilities survive a dependency outage.",
          ) + first();
    }
    if (seq !== tick) return;
    $("#content").innerHTML = html;
    if (hash === "resources") mountCatalog();
    if (hash === "guide") mountGuide(guideDoc);
    $("#footer").innerHTML =
      `<span>AutonomyGuard v${esc(data.version)}</span><span>${data.runs.length} of ${data.retention} drills retained · Local storage</span>`;
  } catch (e) {
    if (!token || !data) $("#loginerror").textContent = e.message;
    else if (["resources", "guide"].includes(hash) && seq === tick)
      $("#content").innerHTML =
        title(
          hash === "guide" ? "Plan a drill" : "Resources",
          "The list could not be loaded.",
          '<button data-action="retryCatalog">Try again</button>',
        ) + note(e.message, "fail");
    else toast(e.message);
  }
  if (
    token &&
    seq === tick &&
    !["#fleet", "#resources", "#guide"].includes(location.hash)
  )
    timer = setTimeout(
      refresh,
      data?.runs[0]?.status === "running"
        ? data.runs[0].phase === "isolated"
          ? Math.min(30000, Math.max(1100, data.runs[0].profile.interval * 500))
          : 1100
        : 30000,
    );
}
function guideView(list) {
  const opts = list.applications
    .map((a) =>
      choice(
        a.id,
        a.namespace +
          " / " +
          (a.kind === "Scenario" ? "" : a.kind + " / ") +
          a.name,
      ),
    )
    .join("");
  return (
    title(
      "Plan a drill",
      "Choose a workload or a built-in exercise. Review the scope before starting.",
      '<button class="sub" data-action="resources">Browse resources</button>',
    ) +
    (list.errors.length
      ? note("Partial coverage · " + list.errors.join(" · "), "unknown")
      : "") +
    `<div class="split guided">
 <section class="panel"><h2>Application and dependency</h2>
 <p>Start with the identity lab or choose a workload from your inventory.</p>
 <label for="gApp">1 &nbsp; Application or exercise</label><select id="gApp">${opts}</select>
 <label for="gEdge">2 &nbsp; Dependency</label><select id="gEdge"></select>
 <label for="gAction">3 &nbsp; What to measure</label><select id="gAction"></select>
 <div id="gInfo" aria-live="polite"></div>
 <div class="actions"><button id="reviewPlan" ${data.runs[0]?.status === "running" ? "disabled" : ""}>${data.runs[0]?.status === "running" ? "Drill in progress" : "Review plan"}${icon("arrow")}</button></div>
 </section>
 <section class="panel"><h2>What we know</h2><div id="gFacts"></div>
 <h3>How to read the evidence</h3>
 <p><b>Configured</b> means an operator or built-in scenario defined these checks. <b>Declared</b> comes from the workload specification. <b>Observed</b> comes from recent Istio traffic.</p>
 <p>Service matches use pod labels. Traffic and declarations alone cannot establish what will fail during an outage.</p>
 <small>Traffic discovery · ${esc(list.telemetry)} &nbsp; / &nbsp; Inventory · ${esc(list.scope.join(", ") || "disabled")}</small>
 </section></div>`
  );
}
function mountGuide(list) {
  const app = $("#gApp"),
    edge = $("#gEdge"),
    action = $("#gAction"),
    review = $("#reviewPlan");
  const current = () => list.applications.find((a) => a.id === app.value);
  const dep = () => current().edges.find((e) => e.id === edge.value);
  app.onchange = () => {
    const a = current();
    edge.innerHTML =
      a.edges.map((e) => choice(e.id, e.kind + " · " + e.name)).join("") ||
      choice("", "No known dependency");
    edge.disabled = !a.edges.length;
    edge.onchange();
  };
  edge.onchange = () => {
    const a = current(),
      e = dep(),
      modes = [];
    for (const id of e?.profiles || []) {
      const p = data.profiles.find((p) => p.id === id);
      if (p)
        modes.push(choice("profile:" + id, label[p.mode] + " · " + p.name));
    }
    if (a.kind !== "Scenario") {
      modes.push(choice("status", "Observe workload status · 60s"));
      for (const s of a.services.filter((s) => s.http))
        for (const path of list.paths)
          modes.push(
            choice(
              "get:" + s.id + ":" + path,
              "Observe GET " + s.name + path + " · 60s",
            ),
          );
    }
    action.innerHTML = modes.join("");
    $("#gFacts").innerHTML = spec([
      ["Scope", a.namespace],
      ["Type", a.kind],
      ["Dependency", e?.name || "Undetected"],
      ["Evidence", e?.evidence.join(" · ") || "None"],
      ...(e?.requests != null ? [["Recent requests", e.requests]] : []),
      ...(a.kind === "Scenario"
        ? []
        : [
            [
              "Matching Services",
              a.services.map((s) => s.name).join(", ") || "None",
            ],
            ["Status signal", a.detail],
          ]),
    ]);
    action.onchange();
  };
  action.onchange = () => {
    const p = data.profiles.find((p) => "profile:" + p.id === action.value);
    $("#gInfo").innerHTML = p
      ? note(
          p.checks.length +
            " checks · " +
            sec(p.duration) +
            " window · " +
            sec(p.target) +
            " default target. " +
            (p.mode === "lab"
              ? "Only local lab services are affected."
              : p.mode === "observe"
                ? "No outage will be started."
                : "Review the impact and recovery steps before starting."),
        )
      : note(
          "Observation only. This measures the application while the dependency remains available. To measure continuity during an outage, ask the operator to link a staging profile in Helm values.",
        );
  };
  app.onchange();
  review.onclick = async () => {
    review.disabled = true;
    const seq = tick;
    try {
      const plan = await api("/api/guide/plan", {
        app: app.value,
        edge: edge.value,
        action: action.value,
      });
      if (seq !== tick || !token) return;
      const d = $("#dialog"),
        p = plan.profile;
      d.innerHTML = `<div class="between"><h2>Review plan</h2><button class="plain" aria-label="Close" data-action="close">${icon("close")}</button></div>
    ${spec([["Application", plan.context.namespace + " / " + plan.context.application], ["Dependency", plan.context.dependency || "None"], ["Experiment", p.name], ["Window / interval", sec(p.duration) + " / " + sec(p.interval)], ...(p.maxGap ? [["Maximum gap", sec(p.maxGap)]] : []), ["Targets", p.checks.map((c) => c.name + " " + sec(c.target ?? p.target) + (c.critical ? "" : " (optional)")).join(" · ")], ...(plan.targets.length ? [["GET targets", plan.targets.join(" · ")]] : []), ...(plan.witness ? [["Witness", plan.witness]] : []), ...(plan.relayOrigin ? [["Relay origin", plan.relayOrigin]] : [])])}
    ${note(plan.impact, plan.requiresConsent ? "unknown" : "")}
    ${plan.requiresConsent ? '<label class="gConsent"><input id="gConfirm" type="checkbox">I have approval for this scope and a recovery plan.</label>' : ""}
    <p class="err" role="alert" id="gError"></p>
    <div class="actions"><button class="sub" data-action="close">Cancel</button><button id="gStart">${p.mode === "observe" ? "Start observation" : "Start drill"}</button></div>`;
      const consent = $("#gConfirm"),
        start = $("#gStart");
      if (consent) {
        start.disabled = true;
        consent.onchange = () => (start.disabled = !consent.checked);
      }
      start.onclick = async () => {
        start.disabled = true;
        if (consent) consent.disabled = true;
        try {
          const res = await api("/api/guide/start", {
            ticket: plan.ticket,
            consent: consent?.checked || false,
          });
          if (token && tick === seq) {
            d.close();
            location.hash = "drill/" + res.id;
          }
        } catch (err) {
          $("#gError").textContent =
            err.message + " Close and review the plan again.";
        }
      };
      d.showModal();
    } catch (err) {
      toast(err.message);
    } finally {
      review.disabled = false;
    }
  };
}
async function downloadReport(internal, review = false) {
  const id = selected;
  const res = await fetch(
    review ? "/api/continuity/report" : "/api/runs/" + id + (internal ? "/internal-report" : "/report"),
    { headers: { Authorization: "Bearer " + token } },
  );
  if (res.status === 401) logout();
  if (!res.ok) throw Error((await res.json()).error || "Report unavailable");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await res.blob());
  a.download = review ? "autonomyguard-continuity.html" : internal
    ? "autonomyguard-internal-" + id + ".html"
    : "autonomyguard-summary.html";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
function activityTable(rows) {
  return (
    '<details class="panel"><summary><h2>Recent activity</h2></summary><p>Latest 100 recorded actions by access role.</p>' +
    table(
      ["Time", "Role", "Action", "Drill"],
      rows
        .map(
          (r) =>
            `<tr><td>${esc(date(r.at))}</td><td>${esc(r.role)}</td><td>${esc(r.action)}</td><td>${esc(r.run)}</td></tr>`,
        )
        .join(""),
    ) +
    "</details>"
  );
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-action],[data-open]");
  if (!b) return;
  if (b.dataset.open) {
    location.hash = "drill/" + b.dataset.open;
    return;
  }
  try {
    switch (b.dataset.action) {
      case "retryCatalog":
        await refresh();
        break;
      case "prev":
        filters.page--;
        renderSelection();
        break;
      case "next":
        filters.page++;
        renderSelection();
        break;
      case "pickall": {
        const list = matched(),
          remove = list.every((r) => picked.has(r.id));
        for (const row of list)
          if (remove) picked.delete(row.id);
          else if (picked.size < catalogDoc.limit) picked.add(row.id);
        renderSelection();
        break;
      }
      case "unpick":
        picked.clear();
        renderSelection();
        break;
      case "rescan": {
        b.disabled = true;
        data = await api("/api/overview");
        await loadResources(true);
        if (location.hash === "#resources" && catalogDoc) {
          $("#content").innerHTML = catalogPage();
          mountCatalog();
        }
        break;
      }
      case "review":
        reviewChecks();
        break;
      case "observe": {
        b.disabled = true;
        const res = await api("/api/assess", {
          ids: [...picked],
          duration: Number($("#checkTime").value),
          httpPath: $("#checkMode").value,
        });
        $("#dialog").close();
        location.hash = "drill/" + res.id;
        break;
      }
      case "resources":
        $("#dialog").close();
        location.hash = "resources";
        break;
      case "clear":
        fleetReport = null;
        $("#content").innerHTML = fleetView();
        break;
      case "history":
        location.hash = "history";
        break;
      case "run":
        location.hash = "guide";
        break;
      case "close":
        $("#dialog").close();
        break;
      case "continuityReport":
        await downloadReport(true, true);
        break;
      case "internal":
      case "report":
        await downloadReport(b.dataset.action === "internal");
        break;
      case "stop":
        if (
          confirm("Stop sampling? Restore any staging isolation separately.")
        ) {
          await api("/api/runs/" + selected + "/stop", {});
          await refresh();
        }
        break;
      case "export": {
        const id = selected,
          doc = await api("/api/runs/" + id + "/evidence");
        if (!doc.verified) throw Error("Evidence integrity check failed.");
        const a = document.createElement("a");
        a.href = URL.createObjectURL(
          new Blob([JSON.stringify(doc, null, 2)], {
            type: "application/json",
          }),
        );
        a.download = "autonomyguard-" + id + ".json";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 3000);
        break;
      }
    }
  } catch (err) {
    toast(err.message);
  } finally {
    b.disabled = false;
  }
});
window.addEventListener("hashchange", () => {
  $("#dialog").close();
  window.scrollTo(0, 0);
  refresh();
});
refresh();
