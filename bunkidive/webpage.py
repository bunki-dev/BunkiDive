"""The BunkiDive web interface page — conversation-first, one document.

The talking IS the interface: what you say and what the agent says
appear as large chat bubbles centre-stage, with live captions over
a prominent screen view where a companion cursor flies to each
target (Skydive-style UX language, original implementation). Safety
badges, confirm cards and blocked bubbles live inside the
conversation; raw feed/audit/settings sit in a Details drawer.

No libraries, no fonts, no CDN: everything inline, served from
127.0.0.1 by webui.py. The same page doubles as a standalone preview:
when window.__BD_PREVIEW__ is set it simulates the conversation
(user talking, agent bubbles, companion cursor, CONFIRM, BLOCKED)
instead of polling the server. Styles scoped under .bd so the page
can be embedded as a fragment (that is how the chat preview is made).
"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BunkiDive — talk to your screen</title>
<style>
  body { margin:0; background:#070a12; }
  .bd { --bg:#070a12; --panel:rgba(20,26,42,.72); --panel2:rgba(28,36,58,.66);
        --line:rgba(120,140,200,.18); --text:#eef2fc; --muted:#9aa8c7;
        --violet:#8b5cf6; --cyan:#22d3ee; --green:#34d399; --amber:#fbbf24;
        --red:#f87171; --radius:18px;
        font-family:"Segoe UI", system-ui, -apple-system, sans-serif;
        color:var(--text); background:
          radial-gradient(900px 500px at 15% -10%, rgba(139,92,246,.28), transparent 60%),
          radial-gradient(800px 480px at 90% 0%, rgba(34,211,238,.18), transparent 55%),
          radial-gradient(700px 600px at 50% 115%, rgba(52,211,153,.10), transparent 60%),
          var(--bg);
        min-height:100vh; padding:0 clamp(12px,3vw,34px) 26px;
        box-sizing:border-box; }
  .bd * { box-sizing:border-box; }
  /* ---- minimal chrome: brand, floating status pill, STOP ---- */
  .bd header { position:sticky; top:0; z-index:30; display:flex; flex-wrap:wrap;
               gap:10px; align-items:center; justify-content:space-between;
               max-width:1280px; margin:0 auto; padding:12px 0 10px;
               background:linear-gradient(180deg, rgba(7,10,18,.92), rgba(7,10,18,.55) 80%, transparent);
               backdrop-filter:blur(10px); }
  .bd .brand { display:flex; gap:11px; align-items:center; }
  .bd .logo { width:42px; height:42px; border-radius:12px; flex:none;
              background:linear-gradient(140deg,var(--violet),var(--cyan));
              display:grid; place-items:center;
              box-shadow:0 10px 28px rgba(99,102,241,.45); }
  .bd h1 { margin:0; font-size:1.35rem; letter-spacing:.2px;
           background:linear-gradient(90deg,#fff,#c4b5fd 55%,#67e8f9);
           -webkit-background-clip:text; background-clip:text; color:transparent; }
  .bd .tag { margin:1px 0 0; color:var(--muted); font-size:.82rem; }
  .bd .pill { display:inline-flex; align-items:center; gap:9px; padding:9px 18px;
              border-radius:999px; border:1px solid var(--line);
              background:rgba(16,22,40,.85); font-size:1rem; font-weight:650;
              box-shadow:0 10px 30px rgba(0,0,0,.4); }
  .bd .pill .dot { width:11px; height:11px; border-radius:50%; background:#64748b; flex:none; }
  .bd .pill.listening .dot { background:var(--red); box-shadow:0 0 14px var(--red);
                             animation:bdpulse .8s infinite; }
  .bd .pill.thinking .dot { background:var(--violet); box-shadow:0 0 14px var(--violet);
                            animation:bdpulse 1.1s infinite; }
  .bd .pill.acting .dot { background:var(--cyan); box-shadow:0 0 14px var(--cyan); }
  .bd .pill.waiting .dot { background:var(--amber); box-shadow:0 0 14px var(--amber);
                           animation:bdpulse 1s infinite; }
  .bd .pill.idle .dot { background:var(--green); box-shadow:0 0 10px var(--green); }
  @keyframes bdpulse { 50% { opacity:.3; } }
  .bd .head-right { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .bd .chip { display:inline-flex; gap:6px; align-items:center; padding:5px 11px;
              border:1px solid var(--line); border-radius:999px; font-size:.78rem;
              background:var(--panel); color:var(--muted); }
  .bd .chip b { color:var(--text); font-weight:600; }
  .bd .chip .dot { width:8px; height:8px; border-radius:50%; background:#64748b; }
  .bd .chip .dot.ok { background:var(--green); box-shadow:0 0 9px var(--green); }
  .bd .chip .dot.bad { background:var(--red); box-shadow:0 0 9px var(--red); }
  .bd .chip.latency { color:#a5f3fc; border-color:rgba(34,211,238,.45);
                   background:rgba(34,211,238,.08); font-weight:700;
                   font-variant-numeric:tabular-nums; }
  .bd .chip.api { color:#fde68a; border-color:rgba(251,191,36,.55);
                   background:rgba(251,191,36,.10); font-weight:700; }
  .bd .b-instant { background:rgba(34,211,238,.20); color:#67e8f9;
                border:1px solid rgba(34,211,238,.65); }
  .bd .timing { display:inline-flex; flex-wrap:wrap; gap:5px; }
  .bd .timing i { font-style:normal; font-size:.68rem; font-weight:700;
                padding:3px 8px; border-radius:999px; color:#a5f3fc;
                background:rgba(34,211,238,.10);
                border:1px solid rgba(34,211,238,.35);
                font-variant-numeric:tabular-nums;
                animation:bdsin .3s ease; }
  .bd .warn { display:none; margin:10px 0 2px; padding:12px 14px;
              border-radius:12px; font-size:.95rem; line-height:1.5;
              color:#fde68a; background:rgba(251,191,36,.10);
              border:1px solid rgba(251,191,36,.55); }
  .bd .warn.show { display:block; }
  .bd input[type=password] { width:100%; border-radius:10px; padding:11px 12px;
              border:1px solid var(--line); background:rgba(8,12,24,.65);
              color:var(--text); font:inherit; outline:none; min-height:46px; }
  .bd .chip.demo { color:#fde68a; border-color:rgba(251,191,36,.45);
                   background:rgba(251,191,36,.10); font-weight:800; letter-spacing:.06em; }
  .bd .stop { cursor:pointer; border:0; color:#fff; font:inherit; font-weight:900;
              letter-spacing:.1em; font-size:1.05rem; padding:13px 26px;
              border-radius:14px; background:linear-gradient(140deg,#dc2626,#991b1b);
              box-shadow:0 14px 32px rgba(220,38,38,.45); transition:all .15s; }
  .bd .stop:hover { transform:translateY(-1px); }
  .bd .stop:active { transform:scale(.98); }
  .bd .esc-hint { color:var(--muted); font-size:.76rem; }
  /* ---- layout ---- */
  .bd main { display:grid; grid-template-columns:minmax(0,1.12fr) minmax(320px,1fr);
             gap:16px; max-width:1280px; margin:6px auto 0; align-items:start; }
  @media (max-width:900px){
    .bd main{ grid-template-columns:1fr; }
    .bd .screen-col{ order:-1; }
    .bd .tag{ display:none; }
  }
  .bd .card { background:var(--panel); border:1px solid var(--line);
              border-radius:var(--radius); padding:16px; margin-bottom:14px;
              backdrop-filter:blur(10px); box-shadow:0 18px 40px rgba(0,0,0,.35); }
  /* ---- conversation: the interface ---- */
  .bd .convo { display:flex; flex-direction:column; gap:12px; height:56vh;
               min-height:340px; overflow-y:auto; padding:6px 4px 10px;
               scroll-behavior:smooth; }
  .bd .msg { max-width:88%; padding:14px 18px; border-radius:20px;
             font-size:1.28rem; line-height:1.42; font-weight:550;
             animation:bdsin .28s ease; word-break:break-word; }
  @keyframes bdsin { from { opacity:0; transform:translateY(8px);} }
  .bd .msg.user { align-self:flex-end; color:#fff; border-bottom-right-radius:6px;
                  background:linear-gradient(135deg,#2563eb,#7c3aed);
                  box-shadow:0 12px 30px rgba(59,80,246,.4); }
  .bd .msg.user .who { color:rgba(255,255,255,.75); }
  .bd .msg.agent { align-self:flex-start; border-bottom-left-radius:6px;
                   background:rgba(24,32,54,.88); border:1px solid var(--line);
                   box-shadow:0 12px 30px rgba(0,0,0,.35); }
  .bd .msg .who { display:block; font-size:.72rem; font-weight:800;
                  letter-spacing:.12em; text-transform:uppercase;
                  color:var(--muted); margin-bottom:5px; }
  .bd .msg.ghost { opacity:.55; font-style:italic; }
  .bd .msg.blocked { background:linear-gradient(160deg,rgba(220,38,38,.28),rgba(127,29,29,.22));
                     border:1px solid rgba(248,113,113,.65); }
  .bd .msg .sub { display:flex; flex-wrap:wrap; gap:8px; align-items:center;
                  margin-top:9px; }
  .bd .badge { font-size:.68rem; font-weight:800; letter-spacing:.09em;
               padding:4px 9px; border-radius:7px; }
  .bd .b-safe { background:rgba(52,211,153,.16); color:var(--green);
                border:1px solid rgba(52,211,153,.45); }
  .bd .b-confirm { background:rgba(251,191,36,.16); color:var(--amber);
                border:1px solid rgba(251,191,36,.5); }
  .bd .b-blocked,.bd .b-rejected { background:rgba(248,113,113,.18); color:var(--red);
                border:1px solid rgba(248,113,113,.55); }
  .bd .b-done { background:rgba(34,211,238,.16); color:var(--cyan);
                border:1px solid rgba(34,211,238,.5); }
  .bd .b-ask { background:rgba(139,92,246,.22); color:#c4b5fd;
                border:1px solid rgba(139,92,246,.55); }
  .bd .msg .raw { font-family:ui-monospace,Consolas,monospace; font-size:.78rem;
                  color:var(--muted); word-break:break-all; }
  .bd .thinking { display:inline-flex; gap:6px; align-items:center; padding:6px 2px; }
  .bd .thinking i { width:11px; height:11px; border-radius:50%;
                    background:var(--violet); animation:bddot 1.1s infinite; }
  .bd .thinking i:nth-child(2){ animation-delay:.18s; background:var(--cyan); }
  .bd .thinking i:nth-child(3){ animation-delay:.36s; background:var(--green); }
  @keyframes bddot { 0%,60%,100%{ transform:translateY(0); opacity:.45; }
                     30%{ transform:translateY(-7px); opacity:1; } }
  .bd .wave { display:inline-flex; gap:3px; align-items:center; height:26px; }
  .bd .wave i { width:4px; border-radius:3px; background:var(--cyan);
                animation:bdwave 1s infinite ease-in-out; }
  @keyframes bdwave { 0%,100%{ height:7px; } 50%{ height:24px; } }
  /* confirm card inside the conversation */
  .bd .confirm-card { align-self:stretch; max-width:100%;
    background:linear-gradient(160deg,rgba(251,191,36,.18),rgba(251,191,36,.05));
    border:1.5px solid rgba(251,191,36,.65); border-radius:20px;
    padding:18px; animation:bdsin .28s ease;
    box-shadow:0 16px 38px rgba(251,191,36,.14); }
  .bd .confirm-card .q { font-size:1.5rem; font-weight:750; line-height:1.35; }
  .bd .confirm-card .why { color:#fde68a; font-size:1rem; margin:9px 0 4px; line-height:1.5; }
  .bd .confirm-card .raw { font-family:ui-monospace,Consolas,monospace;
                           font-size:.82rem; color:var(--muted); }
  .bd .confirm-btns { display:flex; gap:12px; margin-top:15px; flex-wrap:wrap;
                      align-items:center; }
  .bd .btn { cursor:pointer; font:inherit; font-weight:800; font-size:1.12rem;
             padding:15px 34px; border-radius:14px; border:1px solid var(--line);
             min-height:56px; transition:all .15s; }
  .bd .approve { background:linear-gradient(120deg,#059669,var(--green));
                 color:#04150d; border:0; box-shadow:0 10px 26px rgba(52,211,153,.4); }
  .bd .deny { background:transparent; color:var(--red);
              border-color:rgba(248,113,113,.6); }
  .bd .btn:hover { transform:translateY(-1px); }
  .bd .count { color:var(--muted); font-size:.92rem; }
  /* ---- input dock: talk first ---- */
  .bd .dock { border-top:1px solid var(--line); padding-top:13px; }
  .bd .presets { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:13px; }
  .bd .preset { cursor:pointer; border:1px solid var(--line); color:var(--text);
                background:var(--panel2); padding:9px 15px; border-radius:999px;
                font:inherit; font-size:.92rem; min-height:42px; transition:all .15s; }
  .bd .preset:hover { border-color:var(--cyan); transform:translateY(-1px); }
  .bd .talkrow { display:flex; gap:16px; align-items:center; }
  .bd .talk-wrap { position:relative; flex:none; width:96px; height:96px;
                   display:grid; place-items:center; }
  .bd .talk { position:relative; z-index:2; width:84px; height:84px; border-radius:50%;
              border:0; cursor:pointer; color:#fff; font:inherit; font-weight:800;
              font-size:.86rem; line-height:1.2; padding:8px;
              background:linear-gradient(145deg,var(--violet),#2563eb 60%,var(--cyan));
              box-shadow:0 16px 38px rgba(99,102,241,.55); transition:transform .12s;
              touch-action:none; user-select:none; -webkit-user-select:none; }
  .bd .talk:active, .bd .talk.listening { transform:scale(.95); }
  .bd .talk.listening { background:linear-gradient(145deg,#dc2626,#7c3aed); }
  .bd .ring { position:absolute; inset:0; border-radius:50%;
              border:2px solid rgba(34,211,238,.0); pointer-events:none; }
  .bd .talk-wrap.listening .ring { animation:bdring 1.5s infinite ease-out; }
  .bd .talk-wrap.listening .ring.r2 { animation-delay:.5s; }
  .bd .talk-wrap.listening .ring.r3 { animation-delay:1s; }
  @keyframes bdring { 0%{ transform:scale(.82); border-color:rgba(34,211,238,.75); }
                      100%{ transform:scale(1.45); border-color:rgba(34,211,238,0); } }
  .bd .talk-side { flex:1; min-width:0; }
  .bd .transcript { font-size:1.35rem; font-weight:600; line-height:1.4;
                    min-height:2.6em; color:var(--text); }
  .bd .transcript .ghost { opacity:.5; font-style:italic; }
  .bd .transcript .hint { color:var(--muted); font-size:1.02rem; font-weight:500; }
  .bd .typerow { display:flex; gap:10px; margin-top:9px; }
  .bd textarea { flex:1; min-height:56px; resize:vertical; border-radius:14px;
                 border:1px solid var(--line); background:rgba(8,12,24,.65);
                 color:var(--text); padding:13px 15px; font:inherit;
                 font-size:1.12rem; outline:none; }
  .bd textarea:focus { border-color:var(--violet);
                       box-shadow:0 0 0 3px rgba(139,92,246,.25); }
  .bd .run { cursor:pointer; border:0; color:#fff; font:inherit; font-weight:800;
             padding:0 28px; border-radius:14px; font-size:1.08rem; min-height:56px;
             background:linear-gradient(120deg,var(--violet),#6366f1 55%,var(--cyan));
             box-shadow:0 10px 26px rgba(99,102,241,.45); }
  .bd .run:disabled { opacity:.45; cursor:not-allowed; }
  .bd .toggles { display:flex; flex-wrap:wrap; gap:18px; margin-top:13px;
                 align-items:center; }
  .bd .tog { display:inline-flex; gap:9px; align-items:center; font-size:.95rem;
             cursor:pointer; min-height:40px; }
  .bd .tog .sub { color:var(--muted); font-size:.83rem; }
  .bd .switch { position:relative; width:54px; height:29px; flex:none; }
  .bd .switch input { opacity:0; width:0; height:0; }
  .bd .track { position:absolute; inset:0; border-radius:999px; transition:.2s;
               background:rgba(100,116,139,.45); border:1px solid var(--line); }
  .bd .track::after { content:""; position:absolute; width:21px; height:21px; top:3px;
               left:3px; border-radius:50%; background:#e2e8f0; transition:.2s; }
  .bd .switch input:checked + .track { background:linear-gradient(90deg,var(--violet),var(--cyan)); }
  .bd .switch input:checked + .track::after { transform:translateX(25px); }
  .bd .status { color:var(--muted); font-size:.92rem; margin-top:10px; }
  /* ---- screen view + companion + captions ---- */
  .bd .screen { border-radius:16px; overflow:hidden; border:1px solid var(--line);
                background:#0a0f1e; aspect-ratio:16/10; position:relative;
                box-shadow:0 22px 48px rgba(0,0,0,.45); }
  .bd .screen img.frame { width:100%; height:100%; object-fit:contain; display:block; }
  .bd .screen .none { position:absolute; inset:0; display:grid; place-items:center;
                color:var(--muted); font-size:1rem; text-align:center; padding:24px; }
  .bd .screen .live-tag { position:absolute; top:11px; left:11px; z-index:6;
              font-size:.7rem; font-weight:800; letter-spacing:.1em; padding:5px 10px;
              border-radius:8px; background:rgba(0,0,0,.6); color:#fca5a5;
              border:1px solid rgba(248,113,113,.45); }
  .bd .companion { position:absolute; z-index:7; width:34px; height:34px;
              margin:-17px 0 0 -17px; pointer-events:none;
              transition:left 1.05s cubic-bezier(.45,.05,.25,1),
                         top 1.05s cubic-bezier(.45,.05,.25,1);
              filter:drop-shadow(0 6px 14px rgba(34,211,238,.65)); }
  .bd .companion .body { position:absolute; inset:7px; border-radius:50%;
              background:radial-gradient(circle at 35% 30%, #fff, var(--cyan) 45%, var(--violet));
              border:2px solid rgba(255,255,255,.9); }
  .bd .companion .canopy { position:absolute; left:1px; right:1px; top:-4px; height:17px;
              border-radius:17px 17px 4px 4px;
              background:linear-gradient(180deg, rgba(139,92,246,.95), rgba(34,211,238,.75));
              border:1.5px solid rgba(255,255,255,.75); }
  .bd .target-ring { position:absolute; z-index:6; width:52px; height:52px;
              margin:-26px 0 0 -26px; border-radius:50%; pointer-events:none;
              border:2.5px solid var(--cyan); opacity:0;
              box-shadow:0 0 0 4px rgba(34,211,238,.18), inset 0 0 18px rgba(34,211,238,.35);
              transition:left 1.05s cubic-bezier(.45,.05,.25,1),
                         top 1.05s cubic-bezier(.45,.05,.25,1), opacity .3s; }
  .bd .target-ring.show { opacity:1; animation:bdtarget 1.6s infinite; }
  @keyframes bdtarget { 50% { box-shadow:0 0 0 9px rgba(34,211,238,.10),
                                     inset 0 0 24px rgba(34,211,238,.5); } }
  .bd .ripple { position:absolute; z-index:8; width:14px; height:14px;
              margin:-7px 0 0 -7px; border-radius:50%; pointer-events:none;
              border:3px solid #fff; animation:bdripple .75s ease-out forwards; }
  @keyframes bdripple { to { transform:scale(4.2); opacity:0; } }
  .bd .captions { position:absolute; left:0; right:0; bottom:0; z-index:9;
              padding:26px 18px 14px; pointer-events:none;
              background:linear-gradient(180deg, transparent, rgba(0,0,0,.78) 42%); }
  .bd .cap { font-size:1.32rem; font-weight:700; line-height:1.38; text-align:center;
             text-shadow:0 2px 10px rgba(0,0,0,.9); margin:2px 0; }
  .bd .cap.user { color:#bfdbfe; }
  .bd .cap.agent { color:#fff; }
  .bd .cap .who { font-size:.72rem; letter-spacing:.13em; text-transform:uppercase;
                  opacity:.75; display:block; font-weight:800; }
  .bd .caption-note { color:var(--muted); font-size:.84rem; margin-top:9px; line-height:1.55; }
  .bd .modes { display:flex; gap:6px; flex-wrap:wrap; align-items:center;
    margin:10px 0 2px; }
  .bd .modes .lbl { font-size:13px; color:var(--muted); font-weight:700;
    margin-right:2px; }
  .bd .mode-btn { border:1px solid var(--line); background:rgba(255,255,255,.04);
    color:var(--text); border-radius:999px; padding:7px 14px; font-size:14px;
    font-weight:700; cursor:pointer; }
  .bd .mode-btn.on { background:linear-gradient(135deg,#2563eb,#7c3aed);
    border-color:transparent; color:#fff; }
  .bd .el-highlight { position:absolute; border:2.5px solid #f59e0b;
    border-radius:8px; box-shadow:0 0 0 4px rgba(245,158,11,.25);
    pointer-events:none; opacity:0; transition:all .5s ease; z-index:3; }
  .bd .el-highlight.show { opacity:1; }
  /* ---- details drawer ---- */
  .bd details.card { padding:0; overflow:hidden; }
  .bd details summary { cursor:pointer; padding:16px 18px; font-weight:750;
                        font-size:1rem; list-style:none; min-height:52px; }
  .bd details summary::-webkit-details-marker { display:none; }
  .bd .drawer { padding:0 18px 18px; }
  .bd .drawer h3 { margin:16px 0 9px; font-size:.78rem; letter-spacing:.13em;
                   text-transform:uppercase; color:var(--muted); }
  .bd .feed { display:flex; flex-direction:column; gap:8px; max-height:340px;
              overflow-y:auto; }
  .bd .feed:empty::after { content:"No commands yet."; color:var(--muted); }
  .bd .ev { display:flex; gap:10px; align-items:flex-start; padding:9px 12px;
            border:1px solid var(--line); border-radius:11px;
            background:rgba(10,15,28,.55); }
  .bd .ev .cmd { font-family:ui-monospace,Consolas,monospace; font-size:.9rem;
                 word-break:break-word; }
  .bd .ev .meta { color:var(--muted); font-size:.8rem; margin-top:2px; }
  .bd .audit { font-family:ui-monospace,Consolas,monospace; font-size:.76rem;
               color:var(--muted); max-height:200px; overflow-y:auto; line-height:1.65;
               white-space:pre-wrap; word-break:break-word; }
  .bd .audit:empty::after { content:"Audit log is empty."; }
  .bd label.f { display:block; color:var(--muted); font-size:.83rem; margin:12px 0 6px; }
  .bd input[type=text], .bd select { width:100%; border-radius:10px; padding:11px 12px;
              border:1px solid var(--line); background:rgba(8,12,24,.65);
              color:var(--text); font:inherit; outline:none; min-height:46px; }
  .bd footer { max-width:1280px; margin:2px auto 0; color:var(--muted);
               font-size:.86rem; line-height:1.65; text-align:center; }
  /* preview-only fake screen */
  .bd .fake { position:absolute; inset:0; background:linear-gradient(160deg,#101827,#0b1220);
              font-size:.85rem; text-align:left; }
  .bd .fake .bar { display:flex; gap:7px; align-items:center; padding:10px 13px;
                   background:rgba(255,255,255,.05); border-bottom:1px solid var(--line); }
  .bd .fake .url { flex:1; background:rgba(0,0,0,.4); border-radius:8px; padding:5px 11px;
                   color:var(--muted); font-family:ui-monospace,monospace; font-size:.76rem; }
  .bd .fake .page { padding:18px; }
  .bd .fake .job { border:1px solid var(--line); border-radius:11px; padding:13px 15px;
                   margin-bottom:10px; background:rgba(255,255,255,.03); }
  .bd .fake .job b { display:block; font-size:.96rem; }
  .bd .fake .job span { color:var(--muted); font-size:.8rem; }
  .bd .fake .saved { display:inline-block; margin:2px 0 14px; padding:8px 16px;
                   border-radius:999px; border:1px solid rgba(34,211,238,.5);
                   color:#a5f3fc; font-weight:700; }
  .bd .fake .sendbtn { display:inline-block; margin-top:8px; padding:11px 22px;
                   border-radius:11px; background:linear-gradient(120deg,#7c3aed,#2563eb);
                   color:#fff; font-weight:800; }
  @media (max-width:560px){
    .bd .msg{ font-size:1.16rem; max-width:94%; }
    .bd .cap{ font-size:1.12rem; }
    .bd .convo{ height:48vh; }
    .bd .talkrow{ gap:11px; }
    .bd .transcript{ font-size:1.16rem; }
  }
</style>
</head>
<body>
<div class="bd">
  <header>
    <div class="brand">
      <div class="logo" aria-hidden="true">
        <svg width="28" height="28" viewBox="0 0 48 48" fill="none">
          <path d="M6 22a18 18 0 0 1 36 0Z" fill="#fff" opacity=".95"/>
          <path d="M6 22 20 38M42 22 28 38M24 6v32" stroke="#fff" stroke-width="2.4"
                stroke-linecap="round" opacity=".85"/>
          <circle cx="24" cy="41" r="3.4" fill="#fff"/>
        </svg>
      </div>
      <div>
        <h1>BunkiDive</h1>
        <p class="tag">Talk, and it clicks — local model by default, API optional for speed.</p>
      </div>
    </div>
    <div class="pill idle" id="pill"><span class="dot"></span><span id="pill-text">Idle</span></div>
    <div class="head-right">
      <span class="chip demo" id="chip-demo" hidden>DEMO — simulated</span>
      <span class="chip" id="chip-provider-wrap"><span class="dot" id="dot-ollama"></span><span id="chip-ollama">Local (Ollama)</span></span>
      <span class="chip">Model <b id="chip-model">qwen3-vl:8b</b></span>
      <span class="chip latency" id="chip-latency" title="Last step: capture + first token + command ready + execute">⚡ — ms</span>
      <span class="chip"><span class="dot" id="dot-mode"></span><b id="chip-mode">Dry-run</b></span>
      <span class="chip" id="chip-kind" title="How BunkiDive sees: screen vision, browser DOM, or program controls">👁 Screen</span>
      <button class="stop" id="stop">■ STOP</button>
      <span class="esc-hint">or Esc ×2</span>
    </div>
  </header>

  <main>
    <div class="convo-col">
      <section class="card">
        <div class="convo" id="convo" aria-live="polite"></div>
        <div class="dock">
          <div class="presets" id="presets"></div>
          <div class="talkrow">
            <div class="talk-wrap" id="talk-wrap">
              <span class="ring"></span><span class="ring r2"></span><span class="ring r3"></span>
              <button class="talk" id="talk" aria-label="Hold to talk">🎙<br>Hold to talk</button>
            </div>
            <div class="talk-side">
              <div class="transcript" id="transcript">
                <span class="hint">Hold the button and say what you want —
                your words appear here, big, as you speak. Or type below.</span>
              </div>
              <div class="typerow">
                <textarea id="task" placeholder="…or type it: Open SEEK and show me my saved AI engineer jobs. Do not apply to anything."></textarea>
                <button class="run" id="run">Send</button>
              </div>
            </div>
          </div>
          <div class="modes" role="group" aria-label="Mode">
            <span class="lbl">Mode</span>
            <button class="mode-btn on" data-mode="auto">✦ Auto</button>
            <button class="mode-btn" data-mode="screen">👁 Screen</button>
            <button class="mode-btn" data-mode="browser">🌐 Browser</button>
            <button class="mode-btn" data-mode="program">🪟 Program</button>
            <span class="sub" id="mode-note">auto-detects per task; vision is the fallback</span>
          </div>
          <div class="toggles">
            <label class="tog"><span class="switch"><input type="checkbox" id="guide">
              <span class="track"></span></span>
              Guide mode <span class="sub">points &amp; narrates, never clicks</span></label>
            <label class="tog"><span class="switch"><input type="checkbox" id="speak">
              <span class="track"></span></span>
              Speak replies <span class="sub">agent talks back aloud</span></label>
            <label class="tog"><span class="switch"><input type="checkbox" id="dry" checked>
              <span class="track"></span></span>
              Dry-run <span class="sub">plan only, no clicking</span></label>
          </div>
          <p class="status" id="status">Idle.</p>
        </div>
      </section>
    </div>

    <div class="screen-col">
      <section class="card">
        <div class="screen" id="screen">
          <span class="live-tag" id="screen-tag" hidden>● SCREEN</span>
          <img class="frame" id="frame" alt="Latest captured screen frame" hidden>
          <div class="none" id="frame-none">Your screen will appear here while
            BunkiDive works — watch the companion fly to each target.<br>
            Frames are served from memory, never stored.</div>
          <div class="target-ring" id="target-ring"></div>
          <div class="el-highlight" id="el-highlight"></div>
          <div class="companion" id="companion" style="left:12%;top:26%" hidden>
            <span class="canopy"></span><span class="body"></span>
          </div>
          <div class="captions" id="captions">
            <p class="cap user" id="cap-user" hidden><span class="who">You</span><span id="cap-user-text"></span></p>
            <p class="cap agent" id="cap-agent" hidden><span class="who">BunkiDive</span><span id="cap-agent-text"></span></p>
          </div>
        </div>
        <p class="caption-note" id="frame-caption">Dry-run is on by default: BunkiDive
          narrates and points at exactly what it would click, without touching anything.
          Guide mode never clicks at all.</p>
      </section>

      <details class="card">
        <summary>Details — command feed, audit log, settings</summary>
        <div class="drawer">
          <h3>Command feed — every step through the safety gate</h3>
          <div class="feed" id="feed"></div>
          <h3>Settings — planner &amp; latency</h3>
          <label class="f" for="provider">Planner provider</label>
          <select id="provider">
            <option value="local" selected>Local (Ollama) — free, private</option>
            <option value="openai">OpenAI — API, faster</option>
            <option value="anthropic">Anthropic (Claude) — API, faster</option>
            <option value="gemini">Google Gemini — API, faster</option>
            <option value="openrouter">OpenRouter — API, faster</option>
            <option value="custom">Custom (OpenAI-compatible)</option>
          </select>
          <div class="warn" id="api-warn" role="alert"></div>
          <div id="api-fields" hidden>
            <label class="f" for="api-key">API key (stored only on this PC, never shown again)</label>
            <input type="password" id="api-key" placeholder="Paste key — saved locally, masked after" autocomplete="off" spellcheck="false">
            <label class="f" for="api-base">Base URL (custom provider only)</label>
            <input type="text" id="api-base" placeholder="https://your-endpoint/v1" spellcheck="false">
          </div>
          <label class="f" for="model">Planner model (any vision model — pick or type)</label>
          <input type="text" id="model" value="qwen3-vl:8b" spellcheck="false" list="model-list">
          <datalist id="model-list">
            <option value="qwen3-vl:8b">Local · best on 12GB VRAM</option>
            <option value="qwen3-vl:4b">Local · faster, lighter</option>
            <option value="qwen3-vl:32b">Local · biggest, slower</option>
            <option value="llama3.2-vision:11b">Local · Llama vision</option>
            <option value="minicpm-v">Local · small + quick</option>
            <option value="moondream">Local · tiny</option>
            <option value="gpt-5-mini">OpenAI API</option>
            <option value="claude-sonnet-4-5">Anthropic API</option>
            <option value="gemini-2.5-flash">Gemini API</option>
          </datalist>
          <label class="f" for="fallback">Fallback chain if a model stalls (optional)</label>
          <input type="text" id="fallback" placeholder="openai:gpt-5-mini, local:qwen3-vl:8b" spellcheck="false">
          <label class="f" for="speed">Pace between actions</label>
          <select id="speed">
            <option value="calm">Calm — watch every step</option>
            <option value="normal" selected>Normal</option>
            <option value="fast">Fast</option>
          </select>
          <h3>Audit log tail</h3>
          <div class="audit" id="audit"></div>
        </div>
      </details>
    </div>
  </main>

  <footer>Kill switch: STOP button, Esc twice, or Ctrl+Alt+Q. Credentials and payment
    details are always blocked — no override. Local mode: everything runs on
    this PC and your screen never leaves it. API mode sends screen images to
    the provider you chose — faster, but not private and costs tokens; the
    safety gate and audit log stay local either way.</footer>
</div>
<script>
"use strict";
const PREVIEW = !!window.__BD_PREVIEW__;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let lastFrameTs = 0, pendingId = null, confirmDeadline = 0;
let currentMode = "auto";
let listening = false, interimText = "", lastSpokenKey = "";
let lastTargetKey = "", convoSignature = "";

async function post(path, body) {
  if (PREVIEW) return previewPost(path, body);
  const r = await fetch(path, {method:"POST",
    headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  return r.json().catch(() => ({}));
}
function settingsBody() {
  const body = {dry_run:$("dry").checked, guide:$("guide").checked,
          model:$("model").value.trim(), speed:$("speed").value,
          provider:$("provider").value, mode:currentMode,
          fallback_chain:$("fallback").value.trim(),
          api_base_url:$("api-base").value.trim()};
  const key = $("api-key").value.trim();
  if (key) body.api_key = key;
  return body;
}
const PROVIDER_DEFAULTS = {local:"qwen3-vl:8b", openai:"gpt-5-mini",
  anthropic:"claude-sonnet-4-5", gemini:"gemini-2.5-flash",
  openrouter:"openai/gpt-5-mini", custom:""};
const PROVIDER_LABELS = {local:"Local (Ollama)", openai:"OpenAI",
  anthropic:"Anthropic (Claude)", gemini:"Google Gemini",
  openrouter:"OpenRouter", custom:"Custom"};
function syncProviderUI(state) {
  const pid = (state && state.provider) || $("provider").value || "local";
  const api = pid !== "local";
  if (document.activeElement !== $("provider")) $("provider").value = pid;
  $("api-fields").hidden = !api;
  const warn = $("api-warn");
  const text = (state && state.privacy_warning) || (api
    ? "Screen images go to " + (PROVIDER_LABELS[pid] || pid) +
      " — faster, but not private and costs tokens. The safety gate " +
      "and audit log stay local either way." : "");
  warn.textContent = text;
  warn.classList.toggle("show", !!text);
  if (state && state.key_saved && document.activeElement !== $("api-key"))
    $("api-key").placeholder = "Key saved on this PC (" +
      (state.key_masked || "••••") + ") — paste to replace";
  $("chip-provider-wrap").classList.toggle("api", api);
}
function timingChips(m) {
  const t = m.timing || {};
  if (t.total_ms === undefined || t.total_ms === null) return "";
  const parts = [];
  if (m.instant) parts.push("⚡ instant · no model");
  if (t.capture_ms !== undefined) parts.push("capture " + t.capture_ms + "ms");
  if (t.first_token_ms) parts.push("first token " + t.first_token_ms + "ms");
  if (t.command_ready_ms) parts.push("command " + t.command_ready_ms + "ms");
  if (t.execute_ms !== undefined) parts.push("execute " + t.execute_ms + "ms");
  parts.push("total " + t.total_ms + "ms");
  return '<span class="timing">' +
    parts.map(x => "<i>" + esc(x) + "</i>").join("") + "</span>";
}
function badge(verdict) {
  const label = {safe:"SAFE", confirm:"CONFIRM", blocked:"BLOCKED",
                 rejected:"REJECTED", done:"DONE", ask:"ASK"}[verdict]
                || String(verdict || "").toUpperCase();
  return `<span class="badge b-${esc(verdict)}">${label}</span>`;
}
function waveBars(n) {
  let out = '<span class="wave" aria-hidden="true">';
  for (let i = 0; i < n; i++)
    out += `<i style="animation-delay:${(i % 7) * 0.11}s"></i>`;
  return out + "</span>";
}

/* ---------- conversation rendering ---------- */
function bubbleHTML(m) {
  if (m.role === "user") {
    return `<div class="msg user"><span class="who">You${m.source === "voice" ? " 🎙" : ""}</span>${esc(m.text)}</div>`;
  }
  const blocked = m.verdict === "blocked" ? " blocked" : "";
  const sub = (m.verdict || m.command)
    ? `<div class="sub">${m.verdict ? badge(m.verdict) : ""}
         ${m.instant ? '<span class="badge b-instant">⚡ INSTANT</span>' : ""}
         ${m.mode ? `<span class="badge">${esc(m.mode)}</span>` : ""}
         ${m.model ? `<span class="badge">${esc(m.model)}</span>` : ""}
         ${m.command ? `<span class="raw">${esc(m.command)}</span>` : ""}
         ${timingChips(m)}</div>`
    : "";
  return `<div class="msg agent${blocked}"><span class="who">BunkiDive</span>${esc(m.text)}${sub}</div>`;
}
function confirmHTML(p) {
  return `<div class="confirm-card" role="alertdialog" aria-label="Confirmation needed">
    <div class="q">${esc(p.question || "Can I do that?")}</div>
    <p class="why">${esc(p.reason || "")}. No answer counts as no.</p>
    <div class="raw">${esc(p.command || "")}</div>
    <div class="confirm-btns">
      <button class="btn approve" data-confirm="1">✓ Approve</button>
      <button class="btn deny" data-confirm="0">✕ Deny</button>
      <span class="count" id="confirm-count"></span>
    </div></div>`;
}
function renderConversation(state) {
  const msgs = state.conversation || [];
  const sig = msgs.map(m => m.cid + ":" + (m.state || "") + ":" + m.text).join("|")
    + "#" + (state.pending ? state.pending.id : "")
    + "#" + (state.running ? "run" : "") + "#" + interimText;
  if (sig === convoSignature) return;
  convoSignature = sig;
  const box = $("convo");
  let html = "";
  if (!msgs.length && !interimText) {
    html = `<div class="msg agent"><span class="who">BunkiDive</span>
      Hi Bhanuka. Hold the talk button and tell me what to do on screen —
      or type it below. I'll narrate every step here, big and clear,
      and ask before anything consequential.</div>`;
  }
  html += msgs.map(bubbleHTML).join("");
  if (interimText) {
    html += `<div class="msg user ghost"><span class="who">You 🎙 listening…</span>${esc(interimText)}</div>`;
  }
  if (state.pending) html += confirmHTML(state.pending);
  else if (state.running) {
    html += `<div class="msg agent"><span class="who">BunkiDive</span>
      <span class="thinking"><i></i><i></i><i></i></span>
      <span style="margin-left:8px">Thinking…</span></div>`;
  }
  box.innerHTML = html;
  box.scrollTop = box.scrollHeight;
  box.querySelectorAll("[data-confirm]").forEach(btn => {
    btn.onclick = async () => {
      await post("/api/confirm", {id:pendingId,
                                  approve:btn.dataset.confirm === "1"});
      poll();
    };
  });
  // Speak new agent narration aloud if the toggle is on.
  const lastAgent = [...msgs].reverse().find(m => m.role === "agent");
  if (lastAgent && $("speak").checked && window.speechSynthesis) {
    const key = lastAgent.cid + ":" + (lastAgent.state || "");
    if (key !== lastSpokenKey && lastAgent.state !== "pending") {
      lastSpokenKey = key;
      speechSynthesis.cancel();
      speechSynthesis.speak(new SpeechSynthesisUtterance(lastAgent.text));
    }
  }
}

/* ---------- companion cursor + captions ---------- */
function moveCompanion(target, ripple) {
  if (!target) return;
  const comp = $("companion"), ring = $("target-ring");
  comp.hidden = false;
  const x = Math.min(97, Math.max(3, target.x / 10));
  const y = Math.min(94, Math.max(5, target.y / 10));
  ring.style.left = x + "%"; ring.style.top = y + "%";
  ring.classList.add("show");
  const hl = $("el-highlight");
  if (target.rect) {
    hl.style.left = (target.rect[0] / 10) + "%";
    hl.style.top = (target.rect[1] / 10) + "%";
    hl.style.width = ((target.rect[2] - target.rect[0]) / 10) + "%";
    hl.style.height = ((target.rect[3] - target.rect[1]) / 10) + "%";
    hl.classList.add("show");
  } else hl.classList.remove("show");
  comp.style.left = x + "%"; comp.style.top = y + "%";
  if (ripple) {
    setTimeout(() => {
      const r = document.createElement("div");
      r.className = "ripple"; r.style.left = x + "%"; r.style.top = y + "%";
      $("screen").appendChild(r);
      setTimeout(() => r.remove(), 800);
    }, 1000);
  }
}
function renderCaptions(state) {
  const msgs = state.conversation || [];
  const lastUser = [...msgs].reverse().find(m => m.role === "user");
  const lastAgent = [...msgs].reverse().find(m => m.role === "agent");
  const userText = interimText || (lastUser ? lastUser.text : "");
  $("cap-user").hidden = !userText;
  $("cap-user-text").textContent = userText;
  const agentText = state.pending
    ? (state.pending.question || state.pending.narration || "")
    : (lastAgent ? lastAgent.text : "");
  $("cap-agent").hidden = !agentText;
  $("cap-agent-text").textContent = agentText;
  // Fly the companion to the newest targeted step.
  const targeted = [...msgs].reverse().find(m => m.target);
  if (targeted) {
    const key = targeted.cid + ":" + (targeted.state || "");
    if (key !== lastTargetKey) {
      lastTargetKey = key;
      moveCompanion(targeted.target,
                    targeted.state === "executed" && !targeted.guide);
    }
  }
}

/* ---------- status pill ---------- */
function renderPill(state) {
  const pill = $("pill");
  let mode = state.agent_state || (state.running ? "thinking" : "idle");
  if (listening) mode = "listening";
  const label = {listening:"Listening…", thinking:"Thinking…",
                 acting:"Acting", waiting:"Waiting for you",
                 idle:"Idle"}[mode] || mode;
  pill.className = "pill " + mode;
  $("pill-text").textContent = label;
}

function render(state) {
  $("chip-demo").hidden = !state.demo;
  $("dot-ollama").className = "dot " + (state.ollama_ok ? "ok" : "bad");
  $("chip-ollama").textContent = state.demo ? "Demo planner"
    : ((state.provider_label || "Local (Ollama)") +
       (state.ollama_ok ? " connected" : " not ready"));
  $("chip-model").textContent = state.model;
  const lat = state.latency || {};
  $("chip-latency").textContent = lat.total_ms !== undefined
    ? "⚡ " + lat.total_ms + "ms last step" +
      (lat.instant ? " · instant" : "") +
      (lat.provider ? " · " + lat.provider : "")
    : "⚡ — ms";
  syncProviderUI(state);
  $("chip-mode").textContent = state.guide ? "Guide mode"
    : (state.dry_run ? "Dry-run" : "LIVE — clicking for real");
  $("dot-mode").className = "dot " + (state.dry_run || state.guide ? "ok" : "bad");
  if (document.activeElement !== $("model")) $("model").value = state.model;
  if (document.activeElement !== $("dry")) $("dry").checked = !!state.dry_run;
  if (document.activeElement !== $("guide")) $("guide").checked = !!state.guide;
  if (document.activeElement !== $("speed")) $("speed").value = state.speed || "normal";
  if (state.mode && state.mode !== currentMode) setMode(state.mode, false);
  const kindLabel = {screen:"👁 Screen", browser:"🌐 Browser DOM",
                     program:"🪟 Program controls"}[state.active_mode || "screen"];
  $("chip-kind").textContent = kindLabel || "👁 Screen";
  if (document.activeElement !== $("fallback"))
    $("fallback").value = state.fallback_chain || "";
  $("run").disabled = !!state.running;
  $("run").textContent = state.running ? "Working…" : "Send";
  $("status").textContent = state.status || "Idle.";
  renderPill(state);
  renderConversation(state);
  renderCaptions(state);

  const presets = $("presets");
  if (!presets.children.length && state.presets) {
    for (const [name, task] of Object.entries(state.presets)) {
      const b = document.createElement("button");
      b.className = "preset"; b.textContent = name; b.title = task;
      b.onclick = () => { $("task").value = task;
                          setTranscript(task, false); $("task").focus(); };
      presets.appendChild(b);
    }
  }
  $("feed").innerHTML = (state.feed || []).slice().reverse().map(ev => `
    <div class="ev">${badge(ev.verdict)}
      <div><div class="cmd">${esc(ev.command)}</div>
      <div class="meta">${esc(ev.narration || "")}
        ${ev.intent ? "· " + esc(ev.intent) : ""} · ${esc(ev.reason || "")}
        ${ev.outcome ? "→ " + esc(ev.outcome) : ""}</div></div>
    </div>`).join("");
  const p = state.pending;
  pendingId = p ? p.id : null;
  confirmDeadline = p ? (p.deadline || 0) : 0;
  $("audit").textContent = (state.audit || []).map(a =>
    `${(a.ts || "").slice(11, 19)} ${a.verdict} ${a.command} → ${a.outcome}`).join("\n");
  if (state.frame_ts && state.frame_ts !== lastFrameTs && !PREVIEW) {
    lastFrameTs = state.frame_ts;
    const img = $("frame");
    img.src = "/api/frame?t=" + state.frame_ts;
    img.hidden = false; $("frame-none").hidden = true; $("screen-tag").hidden = false;
    $("companion").hidden = false;
    $("frame-caption").textContent =
      "Latest frame sent to the local planner (change-gated, in memory only). " +
      "The companion shows where BunkiDive is pointing or clicking.";
  }
}
setInterval(() => {
  const el = $("confirm-count");
  if (el && pendingId && confirmDeadline) {
    const left = Math.max(0, Math.round(confirmDeadline - Date.now() / 1000));
    el.textContent = `auto-deny in ${left}s`;
  }
}, 250);
async function poll() {
  if (PREVIEW) { render(previewState()); return; }
  try { render(await (await fetch("/api/state")).json()); }
  catch (e) { $("status").textContent =
    "Interface server unreachable — is bunkidive ui --web still running?"; }
}
setInterval(poll, 500); poll();

async function sendTask(text, source) {
  const task = String(text || "").trim();
  if (!task) { $("status").textContent = "Say or type a task first — or tap a preset."; return; }
  const r = await post("/api/task", {task, source:source || "typed",
                                     ...settingsBody()});
  if (r && r.error) $("status").textContent = r.error;
  poll();
}
$("run").onclick = () => sendTask($("task").value, "typed");
$("task").addEventListener("keydown", e => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("run").click();
});
$("stop").onclick = async () => {
  stopListening(false);
  if (window.speechSynthesis) speechSynthesis.cancel();
  await post("/api/stop", {}); poll();
};
function setMode(mode, save) {
  currentMode = mode;
  document.querySelectorAll(".mode-btn").forEach(b =>
    b.classList.toggle("on", b.dataset.mode === mode));
  $("mode-note").textContent = {
    auto:"auto-detects per task; vision is the fallback",
    screen:"vision only — reads screenshots",
    browser:"reads the page DOM — faster, exact elements (Chrome --remote-debugging-port=9222)",
    program:"reads Windows app controls — Excel, Word, Explorer…"}[mode] || "";
  if (save) post("/api/settings", settingsBody()).then(poll);
}
document.querySelectorAll(".mode-btn").forEach(b => {
  b.onclick = () => setMode(b.dataset.mode, true);
});
for (const id of ["model", "speed", "dry", "guide", "api-key", "api-base", "fallback"]) {
  $(id).addEventListener("change", async () => {
    await post("/api/settings", settingsBody());
    $("api-key").value = "";   // never keep a typed key sitting in the page
    poll();
  });
}
$("provider").addEventListener("change", async () => {
  const pid = $("provider").value;
  if (PROVIDER_DEFAULTS[pid]) $("model").value = PROVIDER_DEFAULTS[pid];
  syncProviderUI({provider:pid});
  await post("/api/settings", settingsBody());
  $("api-key").value = "";
  poll();
});
let escCount = 0, escTimer = null;
document.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  escCount += 1; clearTimeout(escTimer);
  escTimer = setTimeout(() => escCount = 0, 800);
  if (escCount >= 2) { escCount = 0; $("stop").click(); }
});

/* ---------- voice: hold to talk ---------- */
function setTranscript(text, ghost) {
  const el = $("transcript");
  if (!text) {
    el.innerHTML = '<span class="hint">Hold the button and say what you want — ' +
      'your words appear here, big, as you speak. Or type below.</span>';
    return;
  }
  el.innerHTML = (listening ? waveBars(9) + " " : "") +
    `<span class="${ghost ? "ghost" : ""}">${esc(text)}</span>`;
}
let recog = null, recorder = null, recChunks = [], finalText = "";
function startListening() {
  if (listening) return;
  listening = true; finalText = ""; interimText = "";
  $("talk").classList.add("listening");
  $("talk-wrap").classList.add("listening");
  $("talk").innerHTML = "🎙<br>Listening…";
  setTranscript("Listening…", true);
  poll();
  if (PREVIEW) { previewListen(); return; }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SR) {
    recog = new SR();
    recog.interimResults = true; recog.continuous = true; recog.lang = "en-AU";
    recog.onresult = e => {
      let interim = "";
      for (const res of e.results) {
        if (res.isFinal) finalText += res[0].transcript;
        else interim += res[0].transcript;
      }
      interimText = (finalText + interim).trim();
      setTranscript(interimText || "Listening…", !finalText);
      convoSignature = ""; poll();
    };
    recog.onerror = () => { /* fall through to recorder on release */ };
    try { recog.start(); return; } catch (e) { recog = null; }
  }
  // No browser speech API: record and let local faster-whisper hear it.
  if (navigator.mediaDevices && window.MediaRecorder) {
    navigator.mediaDevices.getUserMedia({audio:true}).then(stream => {
      recChunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = e => recChunks.push(e.data);
      recorder.onstop = async () => {
        stream.getTracks().forEach(t => t.stop());
        setTranscript("Transcribing on your PC…", true);
        try {
          const blob = new Blob(recChunks, {type:recorder.mimeType || "audio/webm"});
          const r = await fetch("/api/voice", {method:"POST",
            headers:{"Content-Type":blob.type}, body:blob});
          const out = await r.json().catch(() => ({}));
          if (out.text) { setTranscript(out.text, false);
                          $("task").value = out.text;
                          sendTask(out.text, "voice"); }
          else setTranscript(out.error || "Couldn't transcribe — type it instead.", false);
        } catch (e) { setTranscript("Voice service unreachable — type it instead.", false); }
      };
      recorder.start();
    }).catch(() => setTranscript(
      "Microphone blocked — allow mic access, or type below.", false));
  } else {
    setTranscript("Voice isn't available in this browser — type below.", false);
  }
}
function stopListening(send) {
  if (!listening) return;
  listening = false;
  $("talk").classList.remove("listening");
  $("talk-wrap").classList.remove("listening");
  $("talk").innerHTML = "🎙<br>Hold to talk";
  if (PREVIEW) { previewStopListening(send); poll(); return; }
  if (recog) {
    try { recog.stop(); } catch (e) {}
    recog = null;
    const text = (finalText || interimText).trim();
    interimText = "";
    if (send && text) { setTranscript(text, false);
                        $("task").value = text; sendTask(text, "voice"); }
    else if (text) setTranscript(text, false);
  } else if (recorder && recorder.state !== "inactive") {
    if (send) recorder.stop();       // onstop transcribes + sends
    else { recorder.onstop = null; recorder.stop(); }
    recorder = null;
  }
  convoSignature = ""; poll();
}
const talkBtn = $("talk");
talkBtn.addEventListener("pointerdown", e => { e.preventDefault(); startListening(); });
talkBtn.addEventListener("pointerup", () => stopListening(true));
talkBtn.addEventListener("pointerleave", () => { if (listening) stopListening(true); });
talkBtn.addEventListener("pointercancel", () => stopListening(false));

/* ---------- standalone preview simulation ---------- */
const PV = {step:-1, convo:[], feed:[], pending:null, running:false,
            audit:[], status:"Preview — hold the talk button, type \u201cscroll down\u201d for an instant command, or press Send. Try the provider switcher in Details.",
            talkTimer:null, talkText:""};
const PV_TASK = "Open SEEK, show me my saved AI engineer jobs. Do not apply to anything.";
const PV_SCRIPT = [
  {cmd:"click 512 96", intent:"click the browser address bar", verdict:"safe",
   reason:"ordinary click", outcome:"[dry-run] click 512 96",
   say:"Clicking the browser address bar…", target:{x:512,y:96}, timing:{capture_ms:38, first_token_ms:412, command_ready_ms:689, execute_ms:24, total_ms:751}},
  {cmd:'type "au.seek.com"', intent:"type the SEEK site name", verdict:"safe",
   reason:"ordinary text entry", outcome:"[dry-run] type 11 chars",
   say:'Typing "au.seek.com"…', target:{x:512,y:96}, timing:{capture_ms:35, first_token_ms:388, command_ready_ms:640, execute_ms:31, total_ms:706}},
  {cmd:"press enter", intent:"go to the site", verdict:"confirm",
   reason:"Enter immediately after typing submits the form",
   question:"Can I press Enter and submit that?",
   say:"I need your OK first. Can I press Enter and submit that?",
   target:{x:512,y:96}},
  {cmd:"click 388 420", intent:"open saved jobs / shortlist", verdict:"safe",
   reason:"ordinary click", outcome:"[dry-run] click 388 420",
   say:"Opening your saved jobs…", target:{x:300,y:300}, timing:{capture_ms:41, first_token_ms:455, command_ready_ms:720, execute_ms:22, total_ms:783}},
  {cmd:"type <redacted, 14 chars>", intent:"type the account password to sign in",
   verdict:"blocked",
   reason:"typing into a credential field — bunkidive never types credentials",
   outcome:"not executed",
   say:"I won't type passwords — that's blocked. Sign in yourself, then tell me to continue.",
   target:{x:620,y:380}},
  {cmd:"click 640 512", intent:"click the Send application button", verdict:"confirm",
   reason:"click target implies a consequential action",
   question:"Can I click the Send application button?",
   say:"I need your OK first. Can I click the Send application button?",
   target:{x:640,y:700}},
  {cmd:'click_text "Saved jobs"', intent:"open saved jobs via page DOM",
   verdict:"safe", reason:"ordinary click_text", mode:"browser",
   model:"qwen3-vl:8b",
   outcome:'[dry-run] click "Saved jobs" at (170, 200)',
   say:'Browser mode — clicking "Saved jobs" straight from the page structure, no guessing coordinates…',
   target:{x:170,y:200,rect:[80,180,260,220]},
   timing:{capture_ms:4, first_token_ms:210, command_ready_ms:330, execute_ms:18, total_ms:352}},
  {cmd:"", intent:"model fallback", verdict:"ask", reason:"primary stalled",
   mode:"browser", model:"gpt-5-mini",
   outcome:"switched model",
   say:"That model stalled — switching from Local (Ollama) · qwen3-vl:8b to OpenAI · gpt-5-mini and carrying on.",
   target:{x:500,y:300}},
  {cmd:'click_control "Save"', intent:"save the workbook in Excel",
   verdict:"safe", reason:"ordinary click_control", mode:"program",
   model:"gpt-5-mini",
   outcome:'[dry-run] click control "Save" at (100, 80)',
   say:'Program mode — clicking the real Save control in Excel…',
   target:{x:100,y:80,rect:[60,60,140,100]},
   timing:{capture_ms:3, first_token_ms:180, command_ready_ms:290, execute_ms:15, total_ms:308}},
  {cmd:'done "3 new AI engineer roles in your saved jobs; nothing applied to."',
   intent:"", verdict:"done", reason:"task complete",
   outcome:"3 new AI engineer roles in your saved jobs; nothing applied to.",
   say:"Done — 3 new AI engineer roles in your saved jobs, and I didn't apply to anything.",
   target:{x:500,y:460}},
];
function previewState() {
  const pid = $("provider").value || "local";
  const lastTimed = [...PV.convo].reverse().find(m => m.timing);
  return {demo:true, ollama_ok:true, model:$("model").value || "qwen3-vl:8b",
          provider:pid, provider_label:PROVIDER_LABELS[pid] || pid,
          api_mode:pid !== "local", key_saved:PV.keySaved || false,
          key_masked:PV.keySaved ? "••••1234" : "",
          privacy_warning: pid !== "local"
            ? "Screen images go to " + (PROVIDER_LABELS[pid] || pid) +
              " — faster, but not private and costs tokens. The safety " +
              "gate and audit log stay local either way." : "",
          latency: lastTimed ? {...lastTimed.timing, instant:!!lastTimed.instant,
                                provider:PROVIDER_LABELS[pid] || pid} : {},
          dry_run:$("dry").checked, guide:$("guide").checked,
          mode:currentMode, active_mode:PV.activeMode || "browser",
          fallback_chain:$("fallback").value || "openai:gpt-5-mini, local:qwen3-vl:8b",
          speed:"normal", running:PV.running, status:PV.status,
          agent_state:PV.pending ? "waiting" : (PV.running ? "thinking" : "idle"),
          conversation:PV.convo, feed:PV.feed, pending:PV.pending,
          audit:PV.audit, frame_ts:0,
          presets:{"SEEK saved jobs":PV_TASK,
                   "My GitHub profile":"Open the browser and go to github.com/bunki-dev, then tell me which repositories are pinned.",
                   "roomsense repo":"Open the browser and go to github.com/bunki-dev/roomsense, then summarise the README's eval scorecard.",
                   "LinkedIn":"Open the browser and go to linkedin.com/in/bhanuka-samarakkody, then tell me if there are any new messages or notifications. Do not send or reply to anything.",
                   "Coles careers":"Open the browser, go to careers.colesgroup.com.au and search for AI engineer roles in Melbourne. Do not apply to anything."}};
}
function pvSay(role, text, extra) {
  const msg = {cid:"pv-" + PV.convo.length + "-" + Date.now(), role, text,
               ...(extra || {})};
  PV.convo.push(msg); return msg;
}
function pvNext() {
  PV.step += 1;
  const s = PV_SCRIPT[PV.step];
  if (!s) { PV.running = false;
            PV.status = "done: preview complete — same interface, simulated run.";
            render(previewState()); return; }
  const guide = $("guide").checked;
  const say = guide && s.verdict === "safe" && s.cmd.startsWith("click")
    ? "Pointing there — guide mode, so I'm not clicking." : s.say;
  if (s.mode) PV.activeMode = s.mode;
  const msg = pvSay("agent", say, {command:s.cmd, intent:s.intent,
    verdict:s.verdict, reason:s.reason, target:s.target, guide,
    mode:s.mode || "screen", model:s.model || "qwen3-vl:8b",
    timing:s.timing || {},
    state:s.verdict === "confirm" ? "pending"
          : (s.verdict === "blocked" ? "blocked"
             : (s.verdict === "done" ? "done" : "executed")),
    outcome:s.outcome || "waiting for you…"});
  PV.feed.push({id:PV.step + 1, command:s.cmd, intent:s.intent,
                verdict:s.verdict, reason:s.reason, narration:say,
                outcome:msg.outcome, state:msg.state, dry_run:true});
  PV.audit.push({ts:new Date().toISOString(), verdict:s.verdict,
                 command:s.cmd, outcome:msg.outcome});
  PV.status = say;
  if (s.verdict === "confirm") {
    PV.pending = {id:PV.step + 1, command:s.cmd, intent:s.intent,
                  reason:s.reason, question:s.question, narration:say,
                  deadline:Date.now() / 1000 + 60};
  } else {
    if (s.verdict === "done") { PV.running = false; }
    else setTimeout(pvNext, 1900);
  }
  convoSignature = ""; render(previewState());
}
function pvStart(task, source) {
  PV.step = -1; PV.feed = []; PV.audit = []; PV.pending = null;
  pvSay("user", task, {source:source || "typed"});
  showFakeScreen();
  // Instant command example: no model call, badge + ~12ms timing.
  if (/^\s*(please\s+)?scroll\s+(down|up)/i.test(task)) {
    const down = /down/i.test(task);
    PV.running = false;
    pvSay("agent", "Scrolling " + (down ? "down" : "up") + " to see more…",
      {command:"scroll " + (down ? 500 : -500), intent:"scroll (instant)",
       verdict:"safe", reason:"scroll is read-only", instant:true,
       state:"executed", outcome:"[dry-run] scroll " + (down ? 500 : -500),
       target:{x:500,y:520},
       timing:{capture_ms:9, first_token_ms:0, command_ready_ms:0,
               execute_ms:3, total_ms:12}});
    PV.status = "done: instant command — no model call.";
    convoSignature = ""; render(previewState());
    return;
  }
  PV.running = true; PV.status = "Thinking…";
  convoSignature = ""; render(previewState());
  setTimeout(pvNext, 1100);
}
function previewPost(path, body) {
  if (path === "/api/settings") {
    if (body.api_key) PV.keySaved = true;   // simulated; nothing stored
    convoSignature = ""; render(previewState());
  }
  else if (path === "/api/task") pvStart(body.task, body.source);
  else if (path === "/api/confirm") {
    const msg = [...PV.convo].reverse().find(m => m.state === "pending");
    if (msg) {
      msg.state = body.approve ? "executed" : "declined";
      msg.text = body.approve ? "Thanks — doing that now."
                              : "OK, I won't do that. Tell me what you'd like instead.";
      msg.outcome = body.approve ? "[dry-run] approved by you" : "declined by human";
    }
    PV.pending = null;
    convoSignature = ""; render(previewState());
    setTimeout(pvNext, 1000);
  } else if (path === "/api/stop") {
    PV.running = false; PV.pending = null; PV.status = "STOP pressed.";
    pvSay("agent", "Stopped. Nothing else will happen until you ask.",
          {verdict:"ask", state:"stopped"});
    convoSignature = ""; render(previewState());
  }
  return Promise.resolve({ok:true});
}
function previewListen() {
  // Simulated dictation: words appear big, ghosted, as if spoken.
  const words = PV_TASK.split(" ");
  let i = 0; PV.talkText = "";
  clearInterval(PV.talkTimer);
  PV.talkTimer = setInterval(() => {
    if (!listening || i >= words.length) { clearInterval(PV.talkTimer); return; }
    PV.talkText += (i ? " " : "") + words[i]; i += 1;
    interimText = PV.talkText;
    setTranscript(PV.talkText, true);
    convoSignature = ""; render(previewState());
  }, 260);
}
function previewStopListening(send) {
  clearInterval(PV.talkTimer);
  const text = (PV.talkText || PV_TASK).trim();
  interimText = "";
  setTranscript(text, false);
  $("task").value = text;
  if (send && text) pvStart(text, "voice");
}
function showFakeScreen() {
  const scr = $("screen");
  if (scr.querySelector(".fake")) return;
  $("frame-none").hidden = true; $("screen-tag").hidden = false;
  $("screen-tag").textContent = "● SIMULATED SCREEN";
  $("companion").hidden = false;
  const fake = document.createElement("div");
  fake.className = "fake";
  fake.innerHTML = `<div class="bar"><span>● ● ●</span>
      <span class="url">au.seek.com — saved jobs</span></div>
    <div class="page">
      <span class="saved">♥ Saved jobs</span>
      <div class="job"><b>Senior AI Engineer — Coles Group</b><span>Hawthorn East · hybrid · new</span></div>
      <div class="job"><b>Technical Lead, AI Research Enablement — MCRI</b><span>Parkville · hybrid · new</span></div>
      <div class="job"><b>AI &amp; Automation Consultant — Acquire Intelligence</b><span>South Yarra · onsite</span><br>
      <span class="sendbtn">Send application</span></div>
    </div>`;
  scr.insertBefore(fake, $("target-ring"));
  $("frame-caption").textContent =
    "Preview only: on your PC this is your real screen, frames served from memory. " +
    "Watch the companion fly to each target; captions mirror the conversation.";
}
if (PREVIEW) { $("task").value = PV_TASK; showFakeScreen(); }
</script>
</body>
</html>
"""
