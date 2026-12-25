"""Portable, private fleet view. Rows are rendered only for the current page."""
import json


def render(report):
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return PAGE.replace("__REPORT__", payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>AutonomyGuard | Fleet</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#15363e;background:#f4f7f6;font:15px/1.5 system-ui,sans-serif}
header{background:#102f37;color:white;padding:20px 5%;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header strong{font-size:20px;letter-spacing:-.6px}header b{color:#70e1bd}header span{margin-left:auto;color:#d0e7e4;font-size:13px}
main{width:90%;max-width:1300px;margin:34px auto}h1{font-size:clamp(26px,4vw,36px);line-height:1.2;margin:0 0 8px;letter-spacing:-1px}
p,small,footer{color:#4b6469}p{margin:8px 0 22px}.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
.tile,.panel{background:#fff;border:1px solid #d5e0dc;border-radius:12px;padding:17px 20px}
.tile b{display:block;font-size:30px;font-variant-numeric:tabular-nums}.tile span{font-size:13px;font-weight:600}
.pass{color:#00674d}.unknown{color:#845000}.fail{color:#b43e2d}.panel{margin-top:22px;padding:0;overflow:hidden}
.tools,footer{padding:16px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}input,select,button{padding:9px 12px;border:1px solid #b9cdca;border-radius:7px;background:#fff;color:inherit;font:inherit}
input{flex:1;min-width:170px}button{cursor:pointer;font-weight:600}button:disabled{opacity:.45;cursor:default}
button:hover:enabled{background:#e3f7ef}button[aria-pressed=true]{background:#006b57;color:white}
.scroll{overflow:auto}table{width:100%;text-align:left;border-collapse:collapse;font-size:14px}
th,td{padding:11px 18px;border-bottom:1px solid #e1ebe8;overflow-wrap:anywhere;min-width:105px}th{background:#ecf3f1;font-size:12px}
td:nth-child(3){font-weight:650}footer span{margin-right:auto}.foot{font-size:13px;margin:18px 0}
@media(max-width:680px){.tiles{grid-template-columns:1fr 1fr}.tile{padding:12px}.tools>*{font-size:13px}header span{margin-left:0}main{margin:24px auto}}
</style>
<header><b>▮▏▮</b><strong>AutonomyGuard</strong>Fleet report<span id="stamp"></span></header>
<main><h1 id="title"></h1><p id="subtitle"></p><div class="tiles" id="tiles"></div>
<div class="panel"><div class="tools"><button id="clusters" aria-pressed="true">Clusters</button><button id="checks" aria-pressed="false">Checks</button>
<input id="search" aria-label="Search" placeholder="Find a cluster or service">
<select id="status" aria-label="Result"><option value="">All results</option><option value="fail">Failed</option><option value="unknown">Unknown</option><option value="pass">Passed</option></select></div>
<div class="scroll"><table><thead id="head"></thead><tbody id="body"></tbody></table></div>
<footer><span id="counter" aria-live="polite"></span><button id="prev">Previous</button><button id="next">Next</button></footer></div>
<p class="foot" id="scope"></p></main>
<script type="application/json" id="source">__REPORT__</script>
<script>
"use strict";
const $=id=>document.getElementById(id), d=JSON.parse($("source").textContent), plan=d.command==="plan";
if (d.synthetic) $("stamp").style.color="#ffdc8c";
const actions={scan:"Service readiness",plan:"Observation plan",run:"Service observations",collect:"Profile comparison"};
$("title").textContent=actions[d.command]+" · "+["Passed","Failed","Incomplete"][d.exit];
$("stamp").textContent=(d.synthetic?"SYNTHETIC DATA · ":"")+"Captured "+new Date(d.finished).toISOString().slice(0,19).replace("T"," ")+" UTC";
$("subtitle").textContent={scan:"A ready endpoint is a Kubernetes signal. Check an actual operation before drawing conclusions about users.",
plan:"Review the targets before approving. No service checks have started.",
run:"Sequential observation windows per cluster. No dependency was interrupted.",
collect:"Previously recorded evidence for "+d.spec.profile+" at collection time. Maximum age "+d.spec.maxAge+" seconds."}[d.command];
$("scope").textContent="Private snapshot · "+d.sites.length+" cluster entries · An unknown result requires investigation. This report does not refresh.";
if(plan) $("subtitle").textContent+=" Each window runs for "+d.spec.duration+" seconds. The first cluster must pass before other clusters start.";
const overview=[],detail=[];
const labels={pass:plan?"Selected":"Passed",fail:"Failed",unknown:"Unknown"};
for(const s of d.sites){
 const a=plan?(s.targets||[]):(s.rows||[]);
 const rows=a.map(r=>[s.id,r[0],s.error?"unknown":plan?"pass":r[1],s.error||(plan?(r[2]?r[2]+d.spec.path:"Status only"):d.command==="collect"?(s.ended||""):"")]);
 const n=key=>rows.filter(r=>r[2]===key).length;
 overview.push([s.id,rows.length,s.status,s.error||(plan?Math.ceil(rows.length/(d.spec.path?8:100))+" windows":n("pass")+" passed · "+n("fail")+" failed · "+n("unknown")+" unknown")]);
 if(!rows.length&&s.error)detail.push([s.id,"No results","unknown",s.error]);
 rows.forEach(r=>detail.push(r));
}
for(const [text,value,cls] of [["Clusters",overview.length,""],[plan?"Ready to review":"Passed clusters",overview.filter(r=>r[2]==="pass").length,"pass"],["Failed clusters",overview.filter(r=>r[2]==="fail").length,"fail"],["Unknown clusters",overview.filter(r=>r[2]==="unknown").length,"unknown"]]){
 const el=document.createElement("div");el.className="tile "+cls;
 for(const [tag,x] of [["span",text],["b",value]]){const t=document.createElement(tag);t.textContent=x;el.append(t)}
 $("tiles").append(el);
}
let page=0,expanded=false,filtered=[];
function paint(){
 const start=page*40, rows=filtered.slice(start,start+40);
 $("head").replaceChildren();$("body").replaceChildren();
 const h=document.createElement("tr");$("head").append(h);
 for(const name of ["Cluster",expanded?"Check":"Checks","Result",expanded?"Detail":"Coverage"]){
  const c=document.createElement("th");c.textContent=name;h.append(c);
 }
 for(const r of rows){
  const tr=document.createElement("tr");
  r.forEach((v,i)=>{const td=document.createElement("td");td.textContent=i===2?labels[v]:v;if(i===2)td.className=v;tr.append(td)});
  $("body").append(tr);
 }
 $("counter").textContent=filtered.length?(start+1)+"–"+(start+rows.length)+" of "+filtered.length:"No matches";
 $("prev").disabled=page===0;$("next").disabled=start+rows.length>=filtered.length;
}
function update(){
 const q=$("search").value.toLowerCase(),state=$("status").value;
 const show=expanded||!!q;
 filtered=(show?detail:overview).filter(r=>(!state||r[2]===state)&&(!q||r.join(" ").toLowerCase().includes(q)));
 expanded=show;page=0;$("clusters").setAttribute("aria-pressed",!show);$("checks").setAttribute("aria-pressed",show);paint();
}
$("clusters").onclick=()=>{$("search").value="";expanded=false;update()};
$("checks").onclick=()=>{expanded=true;update()};
$("search").oninput=$("status").onchange=update;
$("prev").onclick=()=>{page--;paint()};$("next").onclick=()=>{page++;paint()};update();
</script></html>"""
