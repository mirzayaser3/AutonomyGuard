"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const number = n => n.toLocaleString("en-US");
  const demo = window.consoleFixture;
  const clusters = new Map(), selected = new Map();
  let sites = [], byId = new Map(), items = [], byKey = new Map(), dataTime = 0;
  let sitePage = 0, appPage = 0, tag = "", viewer = "", ageLimit = 300, offset = 0;
  let pending = null, disconnected = false, report = null;
  const text = (id, value) => { $(id).textContent = value; };
  const keyOf = (id, uid) => id + "/" + uid;
  const now = () => Math.floor(Date.now()/1000) + offset;
  const expired = s => !demo && (now() - s.at > ageLimit || s.at > now() + 30);
  const lost = s => !s || s.error || expired(s) || !s.rows.length || disconnected;
  const title = s => s[0].toUpperCase() + s.slice(1);
  function node(tag, value = "", cls = "") {
    const n = document.createElement(tag);
    n.textContent = value;
    if (cls) n.className = cls;
    return n;
  }
  function box(on, name, toggle) {
    const n = node("input");
    n.type = "checkbox"; n.checked = on;
    n.setAttribute("aria-label", name);
    n.onchange = () => toggle(n.checked);
    return n;
  }
  function bulk(id, count, matches) {
    const b = $(id);
    b.disabled = !matches;
    b.checked = !!matches && count === matches;
    b.indeterminate = count > 0 && count < matches;
  }
  function options(id, all, values) {
    const select = $(id), previous = select.value;
    select.replaceChildren(new Option(all, ""));
    for (const v of [...values].sort()) select.add(new Option(v,v));
    if (previous && !values.has(previous)) select.add(new Option(previous + " (absent)", previous));
    select.value = previous;
  }
  function apply(doc) {
    dataTime = doc.started;
    sites = doc.sites;
    byId = new Map(sites.map(s => [s.id,s]));
    for (const s of sites) {
      s.bad = s.rows.filter(r => r[4] === "degraded").length;
      s.uncertain = s.rows.filter(r => r[4] === "unknown").length;
    }
  }
  function metric(label, count, tone) {
    const m = node("div",label,"metric " + tone);
    m.append(node("b",number(count)));
    return m;
  }
  function draw() {
    let bad = 0, unknown = 0, unavailable = 0, count = 0;
    for (const s of sites) {
      count += s.rows.length;
      s.expired = expired(s);
      const stale = lost(s);
      if (stale) { unavailable++; unknown += s.rows.length; }
      else { bad += s.bad; unknown += s.uncertain; }
      s.state = stale || s.uncertain ? "unknown" : s.bad ? "degraded" : "ready";
    }
    $("metrics").replaceChildren(metric("Clusters",sites.length,""),metric("Applications",count,""),
      metric("Ready",count-bad-unknown,"good"),metric("Degraded",bad,"warn"));
    const warnings = [];
    if (disconnected) warnings.push("Connection lost. Cached results are unknown until reconnection.");
    if (!sites.length) warnings.push("Waiting for the first inventory. Start the collector on your trusted runner.");
    if (unavailable) warnings.push(number(unavailable) + " clusters have missing, empty or expired data.");
    if (unknown) warnings.push(number(unknown) + " applications have unknown readiness.");
    $("notice").hidden = !warnings.length;
    text("notice", warnings.join(" "));
    text("sync", demo ? "Sample inventory" : dataTime ?
      "Scan started " + new Date(dataTime*1000).toLocaleTimeString() : "Waiting for sync");
    renderSites();
    rebuild();
  }
  function page(part, list, index, size, render, empty) {
    const start = index*size;
    const container = $(part === "app" ? "apps" : "sites");
    container.replaceChildren(...list.slice(start,start+size).map(render));
    if (!list.length) container.append(node("div",empty,"empty"));
    text(part+"Page",list.length ? number(start+1)+"–"+number(Math.min(start+size,list.length))+
      " of "+number(list.length) : "0 results");
    const suffix = part === "app" ? "App" : "Site";
    $("back"+suffix).disabled = !start;
    $("next"+suffix).disabled = start+size >= list.length;
  }
  function chooseSites(matches, on) {
    const ids = new Set(matches.map(s => s.id));
    for (const s of matches) {
      if (on) clusters.set(s.id,s.name);
      else clusters.delete(s.id);
    }
    if (!on) for (const [k,v] of selected) if (ids.has(v[0])) selected.delete(k);
    appPage = 0;
    renderSites(); rebuild();
  }
  function renderSites() {
    const q = $("siteSearch").value.toLowerCase().trim();
    const matches = sites.filter(s => s.name.toLowerCase().includes(q));
    text("siteCount", number(clusters.size)+" selected");
    text("clusterMatches","Select all "+number(matches.length));
    bulk("allSites",matches.filter(s => clusters.has(s.id)).length,matches.length);
    $("allSites").onchange = e => chooseSites(matches,e.target.checked);
    sitePage = Math.min(sitePage,Math.max(0, Math.ceil(matches.length/12)-1));
    page("cluster",matches,sitePage,12,s => {
      const row = node("label","","site");
      const info = s.error || (expired(s) ? "expired" : !s.rows.length ? "empty" : s.state);
      row.title = s.name+" · "+info+" · "+new Date(s.at*1000).toLocaleString();
      const dot = node("span","","dot "+s.state);
      dot.setAttribute("aria-label",info);
      row.append(box(clusters.has(s.id),s.name,on => chooseSites([s],on)),dot,
        node("span",s.name,"cut"),node("small",lost(s) ? info : number(s.rows.length)));
      return row;
    },"No matching clusters.");
    $("clearSites").disabled = !clusters.size;
  }
  function rebuild() {
    const namespaces = new Set(), kinds = new Set();
    items = []; byKey = new Map();
    for (const s of sites) {
      if (!clusters.has(s.id)) continue;
      const stale = lost(s);
      for (const [ns,kind,name,uid,state] of s.rows) {
        const key = keyOf(s.id,uid);
        const row = {s,key,ns,kind,name,uid,state:stale ? "unknown" : state};
        items.push(row); byKey.set(key,row);
        namespaces.add(ns); kinds.add(kind);
      }
    }
    options("namespace","All namespaces",namespaces);
    options("kind","All kinds",kinds);
    renderApps();
  }
  function chooseApps(rows, on) {
    for (const r of rows) {
      if (on) selected.set(r.key,[r.s.id,r.ns,r.kind,r.name,r.uid]);
      else selected.delete(r.key);
    }
    renderApps();
  }
  function renderApps() {
    const q = $("query").value.toLowerCase().trim();
    const [ns,kind,state] = ["namespace","kind","state"].map(id => $(id).value);
    const matches = items.filter(r => (!q || r.name.includes(q) || r.s.name.toLowerCase().includes(q)) &&
      (!ns || ns === r.ns) && (!kind || kind === r.kind) && (!state || state === r.state) &&
      (!$("only").checked || selected.has(r.key)));
    const checked = matches.reduce((n,r) => n + Number(selected.has(r.key)),0);
    text("appCount",number(selected.size)+" selected");
    text("appMatches","Select all "+number(matches.length));
    bulk("allApps",checked,matches.length);
    $("allApps").onchange = e => chooseApps(matches,e.target.checked);
    appPage = Math.min(appPage,Math.max(0,Math.ceil(matches.length/9)-1));
    page("app",matches,appPage,9,r => {
      const row = node("label","","app");
      const name = node("span");
      name.append(node("strong",r.name),node("small",r.ns));
      row.title = [r.s.name,r.ns,r.kind,r.name].join(" / ");
      row.append(box(selected.has(r.key),row.title,on => chooseApps([r],on)),name,
        node("span",r.s.name),node("span",r.kind),node("span",title(r.state),"badge "+r.state));
      return row;
    },clusters.size ? "No applications match. Check your filters and cluster access." :
      "Select a cluster on the left or choose all matching clusters.");
    text("summary",number(selected.size)+" applications · "+number(clusters.size)+" clusters selected");
    const hidden = selected.size - checked;
    const covered = new Set();
    for (const row of selected.values()) covered.add(row[0]);
    $("trim").hidden = !selected.size || covered.size === clusters.size;
    text("trim","Keep "+number(covered.size)+" matched clusters");
    $("trim").onclick = () => {
      for (const id of clusters.keys()) if (!covered.has(id)) clusters.delete(id);
      renderSites();
      rebuild();
    };
    const missing = [...clusters.keys()].filter(id => !byId.has(id)).length;
    text("scope",missing ? missing+" previously selected clusters are missing. Review or clear the scope." :
      hidden ? number(hidden)+" selections outside the current results are still included." :
      "Select all includes every matching page. Deselecting a cluster removes its applications.");
    for (const id of ["clearApps","review","save"]) $(id).disabled = !selected.size;
  }
  function download(name, obj) {
    const link = node("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(obj)],{type:"application/json"}));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),1000);
  }
  function scope() {
    return {schema:"ag.scope/v1",clusters:[...clusters],applications:[...selected.values()]};
  }
  async function loadScope(file) {
    if (!file) return;
    try {
      if (file.size > 96*1024*1024) throw Error();
      const data = JSON.parse(await file.text());
      const valid = value => typeof value === "string" && /^[a-f0-9]{32}$/.test(value);
      if (data.schema !== "ag.scope/v1" || !Array.isArray(data.clusters) || data.clusters.length>2000 ||
          !Array.isArray(data.applications) || !data.applications.length || data.applications.length>500000) throw Error();
      const next = new Map(), apps = new Map();
      for (const [id,name] of data.clusters) {
        if (!valid(id) || typeof name !== "string" || name.length>512 || next.has(id) ||
            (byId.has(id) && name!==byId.get(id).name)) throw Error();
        next.set(id,name);
      }
      for (const row of data.applications) {
        const [id,ns,kind,name,uid] = row;
        if (!Array.isArray(row) || row.length!==5 || !next.has(id) || !valid(uid) ||
            ![ns,kind,name].every(v => typeof v==="string" && /^[a-zA-Z0-9.-]{1,253}$/.test(v)) ||
            apps.has(keyOf(id,uid))) throw Error();
        apps.set(keyOf(id,uid),row);
      }
      clusters.clear(); selected.clear();
      for (const [id,name] of next) clusters.set(id,name);
      for (const [key,row] of apps) selected.set(key,row);
      resetFilters(); draw();
      text("feedback","Scope loaded. Missing or replaced applications are reported as unknown.");
    } catch { text("feedback","Could not load this scope. Choose a saved console scope JSON file."); }
    $("file").value = "";
  }
  function resetFilters() {
    for (const id of ["query","namespace","kind","state","siteSearch"]) $(id).value="";
    $("only").checked = false;
    sitePage = appPage = 0;
  }
  async function review() {
    $("review").disabled = true;
    await refresh();
    const stats = {ready:0,degraded:0,unknown:0};
    const covered = new Set(), rows = [], missing = [];
    for (const [key,[id,ns,kind,name,uid]] of selected) {
      const r = byKey.get(key);
      const state = r && r.ns === ns && r.name === name && r.kind === kind && !lost(r.s)
        ? r.state : "unknown";
      stats[state]++;
      covered.add(id);
      rows.push({cluster:clusters.get(id),id,namespace:ns,kind,name,uid,state});
    }
    for (const [id,name] of clusters) if (!covered.has(id) || lost(byId.get(id))) missing.push(name);
    if (!rows.length) return;
    const result = missing.length || stats.unknown ? "unknown" : stats.degraded ? "fail" : "pass";
    report = {schema:"ag.readiness/v1",synthetic:!!demo,reviewedAt:new Date().toISOString(),
      scanStarted:dataTime,clusters:[...clusters].map(([id,name])=>({id,name,observed:byId.get(id)?.at||null})),
      result,stats,uncovered:missing,applications:rows};
    text("reportTime",(demo ? "Synthetic · " : "")+number(rows.length)+" applications across "+
      number(clusters.size)+" selected clusters. Latest inventory only.");
    $("outcome").className = result;
    text("outcome",{pass:"All selected applications are ready",fail:"Degraded applications found",
      unknown:"Coverage incomplete"}[result]);
    text("detail",number(stats.ready)+" ready · "+number(stats.degraded)+" degraded · "+
      number(stats.unknown)+" unknown · "+number(missing.length)+" clusters without fresh coverage");
    const issues = missing.slice(0,8).map(n=>n+" · unavailable or no selected apps");
    for (const r of rows) {
      if (issues.length>=10) break;
      if (r.state!=="ready") issues.push([r.cluster,r.namespace,r.kind,r.name,r.state].join(" / "));
    }
    $("issues").replaceChildren(...issues.map(m=>node("div",m)));
    if (missing.length + stats.degraded + stats.unknown > issues.length)
      $("issues").append(node("div","Download the report for the full list."));
    $("report").showModal();
  }
  async function fetchData() {
    if (demo) { draw(); return; }
    try {
      const res = await fetch("/api/inventory",{headers:{Authorization:"Bearer "+viewer,"If-None-Match":tag},
        cache:"no-store",redirect:"error",signal:AbortSignal.timeout(45000)});
      if (res.status===401) {
        if (!$("workspace").hidden) { disconnected = true; location.reload(); return; }
        throw Error();
      }
      if (!res.ok && res.status!==304) throw Error();
      const changed = res.status!==304;
      if (changed) {
        apply(await res.json());
        tag = res.headers.get("etag") || "";
      }
      offset = Number(res.headers.get("X-Now")) - Math.floor(Date.now()/1000);
      ageLimit = Number(res.headers.get("X-Expiry"));
      const repaint = changed || disconnected || sites.some(s=>s.expired !== expired(s));
      disconnected = false;
      $("gate").hidden=true; $("workspace").hidden=false; $("leave").hidden=false;
      if (repaint) draw();
    } catch {
      disconnected = true;
      if ($("workspace").hidden) {
        viewer = "";
        text("error","Unable to connect. Check your viewer key and the console connection.");
      } else draw();
    }
  }
  function refresh() {
    if (!pending) {
      $("refresh").disabled = true;
      pending=fetchData().finally(()=>{pending=null; $("refresh").disabled=false;});
    }
    return pending;
  }
  $("gate").onsubmit=e=>{
    e.preventDefault();
    if (pending) return;
    viewer=$("key").value.trim(); $("key").value="";
    text("error",""); refresh();
  };
  $("leave").onclick=()=>location.reload();
  $("refresh").onclick=refresh;
  $("siteSearch").oninput=()=>{sitePage=0; renderSites();};
  for (const id of ["query","namespace","kind","state","only"])
    $(id).oninput=()=>{appPage=0; renderApps();};
  $("clearSites").onclick=()=>{clusters.clear(); selected.clear(); resetFilters(); draw();};
  $("clearApps").onclick=()=>{selected.clear(); $("only").checked=false; renderApps();};
  $("nextSite").onclick=()=>{sitePage++; renderSites();};
  $("backSite").onclick=()=>{sitePage--; renderSites();};
  $("nextApp").onclick=()=>{appPage++; renderApps();};
  $("backApp").onclick=()=>{appPage--; renderApps();};
  $("review").onclick=review;
  $("close").onclick=()=>$("report").close();
  $("download").onclick=()=>download("readiness-report.json",report);
  $("save").onclick=()=>download("console-scope.json",scope());
  $("load").onclick=()=>$("file").click();
  $("file").onchange=e=>loadScope(e.target.files[0]);
  if (demo) {
    $("gate").hidden=true; $("workspace").hidden=false;
    text("mode","Offline demo");
    text("subtitle","Synthetic data · Choose clusters, then select matching applications across all pages.");
    apply(demo);
    for (const s of sites.slice(0,3)) clusters.set(s.id,s.name);
    draw();
  } else setInterval(()=>{ if(viewer && !$("workspace").hidden && !document.hidden) refresh(); },15000);
})();
