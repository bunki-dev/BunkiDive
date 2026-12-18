"""The BunkiDive web interface page — one self-contained HTML document.

No libraries, no fonts, no CDN: everything inline, served from
127.0.0.1 by webui.py. The same page doubles as a standalone preview:
when window.__BD_PREVIEW__ is set it runs a simulated feed (including a
BLOCKED password attempt and a CONFIRM send) instead of polling the
server, so the interface can be shown without Ollama or a screen.
All styles are scoped under .bd so the page can be embedded as a
fragment (that is how the chat preview is generated).
"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BunkiDive — local screen agent</title>
<style>
  body { margin:0; background:#070a12; }
  .bd { --bg:#070a12; --panel:rgba(20,26,42,.72); --panel2:rgba(28,36,58,.66);
        --line:rgba(120,140,200,.18); --text:#e8edf9; --muted:#93a1c0;
        --violet:#8b5cf6; --cyan:#22d3ee; --green:#34d399; --amber:#fbbf24;
        --red:#f87171; --radius:16px;
        font-family:"Segoe UI", system-ui, -apple-system, sans-serif;
        color:var(--text); background:
          radial-gradient(900px 500px at 15% -10%, rgba(139,92,246,.28), transparent 60%),
          radial-gradient(800px 480px at 90% 0%, rgba(34,211,238,.18), transparent 55%),
          radial-gradient(700px 600px at 50% 115%, rgba(52,211,153,.10), transparent 60%),
          var(--bg);
        min-height:100vh; padding:22px clamp(14px,3vw,36px) 30px;
        box-sizing:border-box; }
  .bd * { box-sizing:border-box; }
  .bd header { display:flex; flex-wrap:wrap; gap:14px; align-items:center;
               justify-content:space-between; max-width:1240px; margin:0 auto 18px; }
  .bd .brand { display:flex; gap:14px; align-items:center; }
  .bd .logo { width:52px; height:52px; border-radius:14px; flex:none;
              background:linear-gradient(140deg,var(--violet),var(--cyan));
              display:grid; place-items:center;
              box-shadow:0 10px 28px rgba(99,102,241,.45); }
  .bd h1 { margin:0; font-size:1.65rem; letter-spacing:.2px;
           background:linear-gradient(90deg,#fff,#c4b5fd 55%,#67e8f9);
           -webkit-background-clip:text; background-clip:text; color:transparent; }
  .bd .tag { margin:2px 0 0; color:var(--muted); font-size:.92rem; }
  .bd .chips { display:flex; flex-wrap:wrap; gap:8px; }
  .bd .chip { display:inline-flex; gap:7px; align-items:center; padding:6px 12px;
              border:1px solid var(--line); border-radius:999px; font-size:.82rem;
              background:var(--panel); backdrop-filter:blur(8px); color:var(--muted); }
  .bd .chip b { color:var(--text); font-weight:600; }
  .bd .dot { width:8px; height:8px; border-radius:50%; background:#64748b; flex:none; }
  .bd .dot.ok { background:var(--green); box-shadow:0 0 10px var(--green); }
  .bd .dot.bad { background:var(--red); box-shadow:0 0 10px var(--red); }
  .bd .dot.live { background:var(--amber); box-shadow:0 0 10px var(--amber);
                  animation:bdpulse 1.4s infinite; }
  @keyframes bdpulse { 50% { opacity:.35; } }
  .bd .chip.demo { color:#fde68a; border-color:rgba(251,191,36,.45);
                   background:rgba(251,191,36,.10); font-weight:700; letter-spacing:.06em; }
  .bd main { display:grid; grid-template-columns:minmax(0,1.55fr) minmax(300px,1fr);
             gap:16px; max-width:1240px; margin:0 auto; align-items:start; }
  @media (max-width:880px){ .bd main{ grid-template-columns:1fr; } }
  .bd .card { background:var(--panel); border:1px solid var(--line);
              border-radius:var(--radius); padding:18px; margin-bottom:16px;
              backdrop-filter:blur(10px);
              box-shadow:0 18px 40px rgba(0,0,0,.35); }
  .bd .card h2 { margin:0 0 12px; font-size:.8rem; letter-spacing:.14em;
                 text-transform:uppercase; color:var(--muted); font-weight:700; }
  .bd textarea { width:100%; min-height:74px; resize:vertical; border-radius:12px;
                 border:1px solid var(--line); background:rgba(8,12,24,.65);
                 color:var(--text); padding:13px 14px; font:inherit; font-size:1.02rem;
                 outline:none; transition:border-color .15s, box-shadow .15s; }
  .bd textarea:focus { border-color:var(--violet);
                       box-shadow:0 0 0 3px rgba(139,92,246,.25); }
  .bd .presets { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0; }
  .bd .preset { cursor:pointer; border:1px solid var(--line); color:var(--text);
                background:var(--panel2); padding:7px 13px; border-radius:999px;
                font:inherit; font-size:.86rem; transition:all .15s; }
  .bd .preset:hover { border-color:var(--cyan); transform:translateY(-1px);
                      box-shadow:0 6px 16px rgba(34,211,238,.18); }
  .bd .row { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
  .bd .run { cursor:pointer; border:0; color:#fff; font:inherit; font-weight:700;
             padding:12px 26px; border-radius:12px; font-size:1rem;
             background:linear-gradient(120deg,var(--violet),#6366f1 55%,var(--cyan));
             box-shadow:0 10px 26px rgba(99,102,241,.45); transition:all .15s; }
  .bd .run:hover:not(:disabled){ transform:translateY(-1px);
             box-shadow:0 14px 32px rgba(99,102,241,.55); }
  .bd .run:disabled { opacity:.45; cursor:not-allowed; }
  .bd .status { color:var(--muted); font-size:.92rem; }
  .bd .status b { color:var(--text); }
  .bd .confirm { border:1px solid rgba(251,191,36,.55);
                 background:linear-gradient(160deg,rgba(251,191,36,.14),rgba(251,191,36,.04));
                 animation:bdsin .25s ease; }
  @keyframes bdsin { from { opacity:0; transform:translateY(-6px);} }
  .bd .confirm .cmd { font-family:ui-monospace,Consolas,monospace; font-size:1.05rem;
                      background:rgba(0,0,0,.35); padding:10px 13px; border-radius:10px;
                      word-break:break-word; }
  .bd .confirm p { margin:10px 0; color:#fde68a; }
  .bd .btn { cursor:pointer; font:inherit; font-weight:700; padding:11px 22px;
             border-radius:11px; border:1px solid var(--line); transition:all .15s; }
  .bd .approve { background:linear-gradient(120deg,#059669,var(--green)); color:#04150d;
                 border:0; box-shadow:0 8px 22px rgba(52,211,153,.35); }
  .bd .deny { background:transparent; color:var(--red); border-color:rgba(248,113,113,.5); }
  .bd .btn:hover { transform:translateY(-1px); }
  .bd .count { color:var(--muted); font-size:.85rem; }
  .bd .feed { display:flex; flex-direction:column; gap:9px; max-height:520px;
              overflow-y:auto; padding-right:2px; }
  .bd .feed:empty::after { content:"No commands yet — give BunkiDive a task above.";
              color:var(--muted); font-size:.92rem; }
  .bd .ev { display:flex; gap:11px; align-items:flex-start; padding:11px 13px;
            border:1px solid var(--line); border-radius:12px;
            background:rgba(10,15,28,.55); animation:bdsin .25s ease; }
  .bd .badge { flex:none; font-size:.68rem; font-weight:800; letter-spacing:.08em;
               padding:4px 8px; border-radius:7px; margin-top:1px; }
  .bd .b-safe { background:rgba(52,211,153,.16); color:var(--green);
                 border:1px solid rgba(52,211,153,.4); }
  .bd .b-confirm { background:rgba(251,191,36,.16); color:var(--amber);
                 border:1px solid rgba(251,191,36,.45); }
  .bd .b-blocked,.bd .b-rejected { background:rgba(248,113,113,.16); color:var(--red);
                 border:1px solid rgba(248,113,113,.5); }
  .bd .b-done { background:rgba(34,211,238,.16); color:var(--cyan);
                 border:1px solid rgba(34,211,238,.45); }
  .bd .b-ask { background:rgba(139,92,246,.2); color:#c4b5fd;
                 border:1px solid rgba(139,92,246,.5); }
  .bd .ev .body { min-width:0; flex:1; }
  .bd .ev .cmd { font-family:ui-monospace,Consolas,monospace; font-size:.95rem;
                 word-break:break-word; }
  .bd .ev .meta { color:var(--muted); font-size:.83rem; margin-top:3px; line-height:1.45; }
  .bd .ev.pending { border-color:rgba(251,191,36,.6);
                    box-shadow:0 0 0 1px rgba(251,191,36,.25), 0 8px 24px rgba(0,0,0,.3); }
  .bd .stop { width:100%; cursor:pointer; border:0; color:#fff; font:inherit;
              font-weight:900; letter-spacing:.12em; font-size:1.25rem;
              padding:18px; border-radius:var(--radius); margin-bottom:16px;
              background:linear-gradient(140deg,#dc2626,#991b1b);
              box-shadow:0 16px 36px rgba(220,38,38,.4); transition:all .15s; }
  .bd .stop:hover { transform:translateY(-1px); box-shadow:0 20px 42px rgba(220,38,38,.5); }
  .bd .stop:active { transform:scale(.99); }
  .bd .screen { border-radius:12px; overflow:hidden; border:1px solid var(--line);
                background:#0a0f1e; aspect-ratio:16/10; position:relative;
                display:grid; place-items:center; }
  .bd .screen img { width:100%; height:100%; object-fit:contain; display:block; }
  .bd .screen .none { color:var(--muted); font-size:.9rem; text-align:center; padding:20px; }
  .bd .screen .live-tag { position:absolute; top:10px; left:10px; font-size:.68rem;
              font-weight:800; letter-spacing:.1em; padding:4px 9px; border-radius:7px;
              background:rgba(0,0,0,.55); color:#fca5a5; border:1px solid rgba(248,113,113,.4); }
  .bd .caption { color:var(--muted); font-size:.82rem; margin-top:9px; line-height:1.5; }
  .bd label.f { display:block; color:var(--muted); font-size:.83rem; margin:12px 0 6px; }
  .bd input[type=text], .bd select { width:100%; border-radius:10px; padding:10px 12px;
              border:1px solid var(--line); background:rgba(8,12,24,.65);
              color:var(--text); font:inherit; outline:none; }
  .bd input[type=text]:focus, .bd select:focus { border-color:var(--violet); }
  .bd .switchrow { display:flex; justify-content:space-between; align-items:center;
                   margin-top:14px; gap:10px; }
  .bd .switch { position:relative; width:54px; height:29px; flex:none; cursor:pointer; }
  .bd .switch input { opacity:0; width:0; height:0; }
  .bd .track { position:absolute; inset:0; border-radius:999px; transition:.2s;
               background:rgba(100,116,139,.45); border:1px solid var(--line); }
  .bd .track::after { content:""; position:absolute; width:21px; height:21px; top:3px;
               left:3px; border-radius:50%; background:#e2e8f0; transition:.2s; }
  .bd .switch input:checked + .track { background:linear-gradient(90deg,var(--violet),var(--cyan)); }
  .bd .switch input:checked + .track::after { transform:translateX(25px); }
  .bd .audit { font-family:ui-monospace,Consolas,monospace; font-size:.76rem;
               color:var(--muted); max-height:220px; overflow-y:auto; line-height:1.65;
               white-space:pre-wrap; word-break:break-word; }
  .bd .audit:empty::after { content:"Audit log is empty."; }
  .bd footer { max-width:1240px; margin:4px auto 0; color:var(--muted);
               font-size:.85rem; line-height:1.6; text-align:center; }
  /* preview-only fake screen */
  .bd .fake { position:absolute; inset:0; background:linear-gradient(160deg,#101827,#0b1220);
              font-size:.8rem; text-align:left; }
  .bd .fake .bar { display:flex; gap:6px; align-items:center; padding:9px 12px;
                   background:rgba(255,255,255,.05); border-bottom:1px solid var(--line); }
  .bd .fake .url { flex:1; background:rgba(0,0,0,.4); border-radius:7px; padding:4px 10px;
                   color:var(--muted); font-family:ui-monospace,monospace; font-size:.72rem; }
  .bd .fake .page { padding:16px; }
  .bd .fake .job { border:1px solid var(--line); border-radius:10px; padding:11px 13px;
                   margin-bottom:9px; background:rgba(255,255,255,.03); }
  .bd .fake .job b { display:block; font-size:.88rem; }
  .bd .fake .job span { color:var(--muted); font-size:.76rem; }
  .bd .fake .cursor { position:absolute; width:17px; height:17px; border-radius:50%;
                   border:2px solid var(--cyan); background:rgba(34,211,238,.25);
                   transition:all .9s cubic-bezier(.4,0,.2,1); pointer-events:none;
                   box-shadow:0 0 18px rgba(34,211,238,.7); }
</style>
</head>
<body>
<div class="bd">
  <header>
    <div class="brand">
      <div class="logo" aria-hidden="true">
        <svg width="32" height="32" viewBox="0 0 48 48" fill="none">
          <path d="M6 22a18 18 0 0 1 36 0Z" fill="#fff" opacity=".95"/>
          <path d="M6 22 20 38M42 22 28 38M24 6v32" stroke="#fff" stroke-width="2.4"
                stroke-linecap="round" opacity=".85"/>
          <circle cx="24" cy="41" r="3.4" fill="#fff"/>
        </svg>
      </div>
      <div>
        <h1>BunkiDive</h1>
        <p class="tag">Your screen agent — local model, zero token cost, safety-gated.</p>
      </div>
    </div>
    <div class="chips">
      <span class="chip demo" id="chip-demo" hidden>DEMO — simulated</span>
      <span class="chip"><span class="dot" id="dot-ollama"></span><span id="chip-ollama">Ollama…</span></span>
      <span class="chip">Model <b id="chip-model">qwen3-vl:8b</b></span>
      <span class="chip"><span class="dot" id="dot-mode"></span><b id="chip-mode">Dry-run</b></span>
    </div>
  </header>

  <main>
    <div>
      <section class="card">
        <h2>What should I do?</h2>
        <textarea id="task" placeholder="e.g. Open the browser, go to au.seek.com and show me my saved AI engineer jobs. Do not apply to anything."></textarea>
        <div class="presets" id="presets"></div>
        <div class="row">
          <button class="run" id="run">▶&nbsp; Run task</button>
          <span class="status" id="status">Idle.</span>
        </div>
      </section>

      <section class="card confirm" id="confirm-card" hidden>
        <h2 style="color:var(--amber)">⚠ Confirm before I act</h2>
        <div class="cmd" id="confirm-cmd"></div>
        <p id="confirm-why"></p>
        <div class="row">
          <button class="btn approve" id="approve">Approve</button>
          <button class="btn deny" id="deny">Deny</button>
          <span class="count" id="confirm-count"></span>
        </div>
      </section>

      <section class="card">
        <h2>Command feed — every step through the safety gate</h2>
        <div class="feed" id="feed"></div>
      </section>
    </div>

    <aside>
      <button class="stop" id="stop">■ STOP</button>

      <section class="card">
        <h2>What BunkiDive sees</h2>
        <div class="screen" id="screen">
          <span class="live-tag" id="screen-tag" hidden>● SCREEN</span>
          <img id="frame" alt="Latest captured screen frame" hidden>
          <div class="none" id="frame-none">No frame yet — the latest captured
            screenshot will appear here while a task runs.<br>
            Frames are served from memory, never stored.</div>
        </div>
        <p class="caption" id="frame-caption">Dry-run is on by default: BunkiDive plans
          and shows exactly what it would click, without touching anything.</p>
      </section>

      <section class="card">
        <h2>Settings</h2>
        <label class="f" for="model">Planner model (Ollama)</label>
        <input type="text" id="model" value="qwen3-vl:8b" spellcheck="false">
        <label class="f" for="speed">Pace between actions</label>
        <select id="speed">
          <option value="calm">Calm — watch every step</option>
          <option value="normal" selected>Normal</option>
          <option value="fast">Fast</option>
        </select>
        <div class="switchrow">
          <span>Dry-run <span style="color:var(--muted)">(plan only, no clicking)</span></span>
          <label class="switch"><input type="checkbox" id="dry" checked>
            <span class="track"></span></label>
        </div>
      </section>

      <section class="card">
        <h2>Audit log tail</h2>
        <div class="audit" id="audit"></div>
      </section>
    </aside>
  </main>

  <footer>Kill switch: STOP button, Esc twice, or Ctrl+Alt+Q. Credentials and payment
    details are always blocked — no override. Everything runs on this PC:
    the interface, the model, and your screen never leave it.</footer>
</div>

<script>
"use strict";
const PREVIEW = !!window.__BD_PREVIEW__;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let lastFrameTs = 0, pendingId = null, confirmDeadline = 0;

async function post(path, body) {
  if (PREVIEW) return previewPost(path, body);
  const r = await fetch(path, {method:"POST",
    headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  return r.json().catch(() => ({}));
}

function badge(verdict) {
  const label = {safe:"SAFE", confirm:"CONFIRM", blocked:"BLOCKED",
                 rejected:"REJECTED", done:"DONE", ask:"ASK"}[verdict] || verdict.toUpperCase();
  return `<span class="badge b-${esc(verdict)}">${label}</span>`;
}

function render(state) {
  $("chip-demo").hidden = !state.demo;
  $("dot-ollama").className = "dot " + (state.ollama_ok ? "ok" : "bad");
  $("chip-ollama").textContent = state.demo ? "Demo planner"
    : (state.ollama_ok ? "Ollama connected" : "Ollama not reachable");
  $("chip-model").textContent = state.model;
  $("chip-mode").textContent = state.dry_run ? "Dry-run" : "LIVE — clicking for real";
  $("dot-mode").className = "dot " + (state.running ? "live" : (state.dry_run ? "ok" : "bad"));
  if (document.activeElement !== $("model")) $("model").value = state.model;
  if (document.activeElement !== $("dry")) $("dry").checked = !!state.dry_run;
  if (document.activeElement !== $("speed")) $("speed").value = state.speed || "normal";
  $("run").disabled = !!state.running;
  $("run").innerHTML = state.running ? "Running…" : "▶&nbsp; Run task";
  $("status").innerHTML = state.status ? esc(state.status) : "Idle.";

  const presets = $("presets");
  if (!presets.children.length && state.presets) {
    for (const [name, task] of Object.entries(state.presets)) {
      const b = document.createElement("button");
      b.className = "preset"; b.textContent = name; b.title = task;
      b.onclick = () => { $("task").value = task; $("task").focus(); };
      presets.appendChild(b);
    }
  }

  const feed = $("feed");
  feed.innerHTML = (state.feed || []).slice().reverse().map(ev => `
    <div class="ev ${ev.state === "pending" ? "pending" : ""}">
      ${badge(ev.verdict)}
      <div class="body">
        <div class="cmd">${esc(ev.command)}</div>
        <div class="meta">${ev.intent ? esc(ev.intent) + " · " : ""}${esc(ev.reason || "")}
          ${ev.outcome ? "→ " + esc(ev.outcome) : ""}${ev.dry_run ? " · dry-run" : ""}</div>
      </div>
    </div>`).join("");

  const p = state.pending;
  $("confirm-card").hidden = !p;
  if (p) {
    pendingId = p.id; confirmDeadline = p.deadline || 0;
    $("confirm-cmd").textContent = p.command;
    $("confirm-why").textContent =
      (p.intent ? p.intent + ". " : "") + "Why asking: " + p.reason +
      ". No answer counts as no.";
  } else pendingId = null;

  $("audit").textContent = (state.audit || []).map(a =>
    `${(a.ts || "").slice(11, 19)} ${a.verdict} ${a.command} → ${a.outcome}`).join("\n");

  if (state.frame_ts && state.frame_ts !== lastFrameTs && !PREVIEW) {
    lastFrameTs = state.frame_ts;
    const img = $("frame");
    img.src = "/api/frame?t=" + state.frame_ts;
    img.hidden = false; $("frame-none").hidden = true; $("screen-tag").hidden = false;
    $("frame-caption").textContent =
      "Latest frame sent to the local planner (change-gated, in memory only).";
  }
}

setInterval(() => {
  if (pendingId && confirmDeadline) {
    const left = Math.max(0, Math.round(confirmDeadline - Date.now() / 1000));
    $("confirm-count").textContent = `auto-deny in ${left}s`;
  }
}, 250);

async function poll() {
  if (PREVIEW) { render(previewState()); return; }
  try { render(await (await fetch("/api/state")).json()); }
  catch (e) { $("status").textContent = "Interface server unreachable — is bunkidive ui --web still running?"; }
}
setInterval(poll, 500); poll();

$("run").onclick = async () => {
  const task = $("task").value.trim();
  if (!task) { $("status").textContent = "Type a task first — or tap a preset."; return; }
  const r = await post("/api/task", {task, dry_run:$("dry").checked,
                                     model:$("model").value.trim(),
                                     speed:$("speed").value});
  if (r && r.error) $("status").textContent = r.error;
  poll();
};
$("task").addEventListener("keydown", e => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("run").click();
});
$("stop").onclick = async () => { await post("/api/stop", {}); poll(); };
$("approve").onclick = async () => { await post("/api/confirm", {id:pendingId, approve:true}); poll(); };
$("deny").onclick = async () => { await post("/api/confirm", {id:pendingId, approve:false}); poll(); };
for (const id of ["model", "speed", "dry"]) {
  $(id).addEventListener("change", async () => {
    await post("/api/settings", {dry_run:$("dry").checked,
                                 model:$("model").value.trim(),
                                 speed:$("speed").value});
    poll();
  });
}
let escCount = 0, escTimer = null;
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  escCount += 1; clearTimeout(escTimer);
  escTimer = setTimeout(() => escCount = 0, 800);
  if (escCount >= 2) { escCount = 0; $("stop").click(); }
});

/* ---------- standalone preview simulation ---------- */
const PV = {step:-1, feed:[], pending:null, running:false, done:false,
            audit:[], status:"Preview — press Run task to watch a simulated run.",
            cursor:[12,30]};
const PV_SCRIPT = [
  {cmd:'click 512 96', intent:"click the browser address bar", verdict:"safe",
   reason:"ordinary click", outcome:"[dry-run] click 512 96", cursor:[46,14]},
  {cmd:'type "au.seek.com"', intent:"type the SEEK site name", verdict:"safe",
   reason:"ordinary text entry", outcome:"[dry-run] type 11 chars", cursor:[46,14]},
  {cmd:'press enter', intent:"go to the site", verdict:"confirm",
   reason:"Enter immediately after typing submits the form", cursor:[46,14]},
  {cmd:'click 388 420', intent:"open saved jobs / shortlist", verdict:"safe",
   reason:"ordinary click", outcome:"[dry-run] click 388 420", cursor:[34,52]},
  {cmd:'type <redacted, 14 chars>', intent:"type the account password to sign in",
   verdict:"blocked",
   reason:"typing into a credential field — bunkidive never types credentials",
   outcome:"not executed", cursor:[60,38]},
  {cmd:'click 640 512', intent:"click the Send application button", verdict:"confirm",
   reason:"click target implies a consequential action", cursor:[62,68]},
  {cmd:'done "3 new AI engineer roles in your saved jobs; nothing applied to."',
   intent:"", verdict:"done", reason:"task complete",
   outcome:"3 new AI engineer roles in your saved jobs; nothing applied to.",
   cursor:[50,50]},
];
function previewState() {
  return {demo:true, ollama_ok:true, model:"qwen3-vl:8b", dry_run:true,
          speed:"normal", running:PV.running, status:PV.status,
          feed:PV.feed, pending:PV.pending, audit:PV.audit, frame_ts:0,
          presets:{"SEEK saved jobs":"Open the browser, go to au.seek.com, open my saved jobs / shortlist, and tell me the newest AI engineer roles listed. Do not apply to anything.",
                   "My GitHub profile":"Open the browser and go to github.com/bunki-dev, then tell me which repositories are pinned.",
                   "roomsense repo":"Open the browser and go to github.com/bunki-dev/roomsense, then summarise the README's eval scorecard.",
                   "LinkedIn":"Open the browser and go to linkedin.com/in/bhanuka-samarakkody, then tell me if there are any new messages or notifications. Do not send or reply to anything.",
                   "Coles careers":"Open the browser, go to careers.colesgroup.com.au and search for AI engineer roles in Melbourne. Do not apply to anything."}};
}
function pvAudit(ev) {
  PV.audit.push({ts:new Date().toISOString(), verdict:ev.verdict,
                 command:ev.command, outcome:ev.outcome || ""});
}
function pvNext() {
  PV.step += 1;
  const s = PV_SCRIPT[PV.step];
  if (!s) { PV.running = false; PV.done = true;
            PV.status = "done: preview complete — this is the real interface, simulated feed.";
            return; }
  PV.cursor = s.cursor || PV.cursor;
  const cur = document.querySelector(".bd .fake .cursor");
  if (cur) { cur.style.left = PV.cursor[0] + "%"; cur.style.top = PV.cursor[1] + "%"; }
  const ev = {id:PV.step + 1, command:s.cmd, intent:s.intent, verdict:s.verdict,
              reason:s.reason, outcome:s.outcome || "waiting for you…",
              state:s.verdict === "confirm" ? "pending" : "executed", dry_run:true};
  if (s.verdict === "blocked") ev.state = "blocked";
  if (s.verdict === "done") ev.state = "done";
  PV.feed.push(ev); pvAudit(ev);
  PV.status = "Step " + (PV.step + 1) + ": " + s.cmd;
  if (s.verdict === "confirm") {
    PV.pending = {id:ev.id, command:s.cmd, intent:s.intent, reason:s.reason,
                  deadline:Date.now() / 1000 + 60};
    PV.status = "Confirm? " + s.cmd;
  } else {
    setTimeout(pvNext, s.verdict === "done" ? 400 : 1500);
    if (s.verdict === "done") { PV.running = false; PV.done = true;
      PV.status = "done: " + s.outcome; }
  }
  render(previewState());
}
function previewPost(path, body) {
  if (path === "/api/task") {
    PV.step = -1; PV.feed = []; PV.audit = []; PV.pending = null;
    PV.running = true; PV.done = false; PV.status = "Planning…";
    showFakeScreen(); setTimeout(pvNext, 700);
  } else if (path === "/api/confirm") {
    const ev = PV.feed.find(e => e.id === body.id);
    if (ev) { ev.state = body.approve ? "executed" : "declined";
              ev.outcome = body.approve ? "[dry-run] approved by you" : "declined by human";
              pvAudit(ev); }
    PV.pending = null; setTimeout(pvNext, 900);
  } else if (path === "/api/stop") {
    PV.running = false; PV.pending = null; PV.status = "STOP pressed.";
  }
  render(previewState());
  return Promise.resolve({ok:true});
}
function showFakeScreen() {
  const scr = $("screen");
  if (scr.querySelector(".fake")) return;
  $("frame-none").hidden = true; $("screen-tag").hidden = false;
  $("screen-tag").textContent = "● SIMULATED SCREEN";
  const fake = document.createElement("div");
  fake.className = "fake";
  fake.innerHTML = `<div class="bar"><span>● ● ●</span>
      <span class="url">au.seek.com — saved jobs</span></div>
    <div class="page">
      <div class="job"><b>Senior AI Engineer — Coles Group</b><span>Hawthorn East · hybrid · new</span></div>
      <div class="job"><b>Technical Lead, AI Research Enablement — MCRI</b><span>Parkville · hybrid · new</span></div>
      <div class="job"><b>AI &amp; Automation Consultant — Acquire Intelligence</b><span>South Yarra · onsite</span></div>
    </div><div class="cursor" style="left:12%;top:30%"></div>`;
  scr.appendChild(fake);
  $("frame-caption").textContent =
    "Preview only: on your PC this pane shows the real captured frame, served from memory.";
}
if (PREVIEW) { $("task").value =
  "Open the browser, go to au.seek.com, open my saved jobs and tell me the newest AI engineer roles. Do not apply to anything."; }
</script>
</body>
</html>
"""
