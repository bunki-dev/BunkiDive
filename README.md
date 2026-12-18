# BunkiDive

**A Skydive-style voice+screen agent for your own Windows PC — local model by default (zero token cost, screen never leaves the machine), optional API planner when you want lower latency.**

OpenAI's Skydive (Dec 2026) lets you talk to your Mac and watch it click, type and navigate — locked to ChatGPT Pro and OpenAI's model. Freefall, the open-source answer, proved the architecture works with any model. bunkidive is my own take, built for my hardware and my rules: a local vision model on my GPU does the planning, a strict command grammar constrains what it can even ask for, and a deterministic safety gate decides what actually happens. Dry-run by default. Credentials and payment are always blocked. Every decision is audit-logged.

## How it works

```mermaid
flowchart LR
    U[You: typed task<br/>or push-to-talk] --> A[Agent loop]
    S[Screen capture<br/>mss, 1280px, change-gated] --> A
    A -->|screenshot + task| P[Planner<br/>Ollama qwen3-vl:8b<br/>on your GPU]
    P -->|grammar commands<br/>+ declared intent| G[Safety gate<br/>safe / confirm / blocked]
    G -->|safe or human-approved| E[Executor<br/>pyautogui]
    G -->|blocked| A
    E --> S
    G --> L[Audit log JSONL<br/>hashes only, no screenshots]
    K[Kill switch<br/>STOP / Esc×2 / Ctrl+Alt+Q] -.-> A
```

1. **Capture** — screenshot downscaled (1280px local / 1024px API) and JPEG-encoded, sent to the planner only when the screen actually changed; an unchanged screen sends a short "screen unchanged" note instead of the same image again.
2. **Planner** — `qwen3-vl:8b` via Ollama on localhost by default, or an API model if you switch provider (below). Replies **stream token-by-token** and each command line is gated and executed the moment it lands, while the model is still writing the rest. Strict grammar, one command per line (`click x y`, `type "…"`, `press key`, `scroll dy`, `drag …`, `wait s`, `done "…"`, `ask "…"`), coordinates normalised 0–1000, each preceded by a declared-intent comment. Anything outside the grammar is rejected before it can do anything. Trivial commands — "scroll down", "press enter", "open SEEK", "stop" — are **instant**: pattern-matched locally, zero model call, still through the safety gate.
3. **Safety gate** — deterministic classification of every command:
   - **Safe**: scroll, wait, ordinary clicks/typing → execute.
   - **Confirm**: send/submit/delete/buy/pay/log in/apply…, typing personal details into forms, Enter right after typing → pause and ask the human. No answer = no.
   - **Blocked**: typing passwords/OTPs/card numbers, shell commands, credential exfiltration → never executed, no UI override.
4. **Executor** — real mouse/keyboard via pyautogui, normalised→pixel mapping with multi-monitor offsets. Dry-run executor records instead of acting.
5. **Audit** — append-only JSONL: timestamp, task, command (typed text recorded as length only), intent, verdict, reason, screenshot SHA-256. Screenshots themselves are never stored.

## Quickstart (my PC: Windows, 32GB RAM, AMD GPU 12GB VRAM)

```powershell
# 1. Update AMD Adrenalin driver, then install Ollama for Windows
#    (ollama.com). On AMD, Ollama uses ROCm (RX 7000) or Vulkan
#    (everything else) — either way it runs on the GPU.
ollama pull qwen3-vl:8b        # fits 12GB VRAM at Q4, reads screens well
ollama ps                      # verify the model loads in VRAM, not CPU

# 2. Install bunkidive
git clone https://github.com/bunki-dev/bunkidive
cd bunkidive
pip install -e ".[all]"        # capture + control + voice extras
copy config.example.toml config.toml

# 3. Check everything, then first task in dry-run (the default)
bunkidive doctor
bunkidive ui --web             # the interface (opens in your browser)
bunkidive run "Open the browser and go to github.com/bunki-dev/roomsense"
```

## Latency — and the optional API planner

BunkiDive is built to feel fast even on a local 8B model:

- **Streaming dispatch** — commands execute line-by-line as the model
  writes them, not after the full reply. A BLOCKED command aborts the
  rest of that reply and replans.
- **Instant commands** — scroll / press / open a known site or app /
  wait / stop / dictated typing skip the model entirely (~10ms),
  badged ⚡ INSTANT in the interface. Anything needing eyes falls
  through to the planner.
- **Small frames** — JPEG at quality 72, 1024px for API providers:
  in the offline eval a 1920×1080 screenshot-ish frame encodes to
  ~40KiB vs ~206KiB PNG (5.1× smaller upload/vision-encode).
- **Warm model** — Ollama `keep_alive` plus a warm-up ping when the
  interface loads, so the first step isn't a cold VRAM load.
- **Prompt diet** — ~267-token system+user prompt, last 5 history
  steps, latest frame only, output capped at 220 tokens.
- **Timing HUD** — every agent bubble carries capture / first-token /
  command-ready / execute / total chips, and the header shows the
  last step's total and provider. Measure, don't guess.

**Want it faster still? Add an API planner.** In the interface
Details drawer (or `--provider` on the CLI, or `provider =` in
config.toml) switch from Local to OpenAI, Anthropic, Gemini,
OpenRouter, or any OpenAI-compatible endpoint, paste your API key,
and pick a model. The key is stored only on this PC
(`~/.bunkidive/keys.json`, owner-only permissions; env vars like
`OPENAI_API_KEY` also work), shown only masked, never logged.
Plain-English warning, also shown in the interface whenever API
mode is on: **screen images go to that provider — faster, but not
private and costs tokens.** The safety gate, audit log and kill
switch stay local and deterministic whichever planner you use —
hybrid by design: API for speed, local rules for safety.

Expected latency (**estimates to verify on your hardware**, not
measurements): local 8B roughly 1–3s per planning step today,
with streaming + instant commands cutting *perceived* latency hard
(first action lands well before the reply finishes; trivial
commands are ~10ms). A frontier API model typically returns its
first token in well under a second and a full short command list
in ~0.5–1.5s depending on provider/model/network. The timing HUD
shows your real numbers — publish-worthy once measured.

## Interface — the conversation is the interface

`bunkidive ui --web` serves a conversation-first interface from
`127.0.0.1:8765` (stdlib only — nothing extra to install, never bound
beyond localhost) and opens it in your browser. Skydive-style UX
language, original implementation: voice first, minimal chrome.

- **Talking and text, big and impossible to miss.** What you say and
  what the agent says/does are large chat bubbles centre-stage — you
  on the right, BunkiDive on the left narrating in plain English
  ("Opening your saved jobs…", "I need your OK before I click Send.").
  Each bubble carries its safety badge (**SAFE / CONFIRM / BLOCKED**)
  and the raw command underneath in small mono text.
- **Hold to talk.** A huge push-to-talk button with animated waveform
  rings; your transcript appears in large text as you speak (ghosted
  while interim, finalised on release, then sent). On your PC the
  browser's speech recognition is used where available, otherwise the
  recording is transcribed by local faster-whisper
  (`pip install 'bunkidive[voice]'`) — audio never leaves the PC.
  Typing in the large text box works too. **Speak replies** toggle
  makes the agent talk back aloud (off by default).
- **Screen view with a companion cursor.** Your screen is prominent,
  with an animated companion that flies to each target before
  clicking (eased path, highlight ring, ripple on click) and large
  live captions overlaid at the bottom — your transcript and the
  agent's narration, subtitle-style.
- **Confirm cards in the conversation.** "Can I click the Send
  application button?" with big Approve/Deny buttons and a countdown.
  Blocked actions are a clear red bubble: "I won't type passwords —
  that's blocked."
- **Guide mode** toggle: the agent only points, draws and narrates —
  it never clicks or types. Great for "show me where that setting is".
- **Floating status pill** — Listening… / Thinking… / Acting /
  Waiting for you — plus a big red **STOP** always visible
  (Esc twice, or Ctrl+Alt+Q anywhere on the PC).
- Preset chips (SEEK saved jobs, GitHub, roomsense, LinkedIn, Coles)
  sit above the input; the raw command feed, audit log tail and
  settings live in a collapsible **Details** drawer — including the
  **provider switcher** (Local / OpenAI / Anthropic / Gemini /
  OpenRouter / Custom) with masked API-key field and the privacy
  warning whenever API mode is on.
- **Latency strip** in the header (⚡ last-step ms + provider) and
  per-bubble timing chips, so slow steps are visible, not vibes.

No demo handy? `bunkidive ui --web --demo` runs the same interface
against a scripted planner and fake frames — always dry-run, clearly
badged DEMO, including a blocked password attempt and a confirm-gated
Send click, so you can see the gate work before trusting it with your
screen. The original Tkinter overlay remains as a fallback:
`bunkidive ui`.

Watch a few dry-runs first — you'll see exactly what it *would* click. When it behaves on your apps, flip `dry_run = false` in `config.toml` (or `bunkidive run --live "…"`; `bunkidive run --guide "…"` for guide mode), and keep a hand near Esc.

Preset tasks (SEEK saved jobs, GitHub profile, roomsense repo, LinkedIn, Coles careers) live in `presets.toml` — edit them into your own.

## All models, browser use, program use

**Any vision model.** The planner is model-agnostic with per-model
profiles (frame size, coordinate dialect, prompt style, token cap,
thinking on/off): local Ollama `qwen3-vl:4b/8b/32b`,
`llama3.2-vision:11b`, `minicpm-v`, `moondream`, or OpenAI /
Anthropic / Gemini / OpenRouter / any OpenAI-compatible endpoint.
Models speak different coordinate dialects — 0–1000, 0–1, raw
pixels, `[x, y]`, JSON — a grounding layer normalises all of them
to canonical 0–1000 and rejects out-of-range points so the planner
replans instead of misclicking. Pick from the model list in the
interface Details drawer or type any model name; `bunkidive doctor`
probes each configured model (reachable? pulled? vision? latency?)
with a plain-English verdict.

**Fallback chain.** Set e.g.
`fallback_chain = "openai:gpt-5-mini, local:qwen3-vl:8b"` (or the
interface field, or `--fallback`). If the primary model stalls,
errors, or replies outside the grammar twice, BunkiDive switches to
the next model mid-task and narrates it ("That model stalled —
switching to …"). The timing HUD shows which model acted.

**Three modes, auto-detected per task** (override with the mode
chips in the interface or `--mode`):

- **👁 Screen** — vision screenshots, works everywhere. The fallback.
- **🌐 Browser** — DOM-aware via Chrome DevTools Protocol: reads the
  page's real elements (roles, labels, boxes), so the planner issues
  semantic commands (`click_text "Apply"`, `fill_label "Email" "…"`,
  `goto`, `extract_text`, tabs) resolved to exact elements — faster
  and far more reliable than guessing coordinates. Enable: launch
  Chrome with `--remote-debugging-port=9222`
  (e.g. `chrome.exe --remote-debugging-port=9222 --user-data-dir=%TEMP%\bunkidive-chrome`),
  then BunkiDive finds it at `http://127.0.0.1:9222`. Optional
  Playwright extra: `pip install 'bunkidive[browser]'`. Password
  field values are never read into the planner context, and filling
  a password is blocked outright.
- **🪟 Program** — native Windows apps via UI Automation
  (`pip install 'bunkidive[program]'`, Windows only): reads the
  foreground app's control tree, semantic commands
  (`click_control "Save"`, `set_text`, `menu "File > Save"`,
  `focus_window "Excel"`, allowlisted `shortcut "ctrl+s"`).
  Closing an app always confirms (unsaved work). Canvas/game UIs
  with empty control trees fall back to vision.

Semantic steps skip the screenshot encode when the DOM/UIA tree is
unchanged. Ambiguous labels ("Delete" ×2) make BunkiDive ask which
one instead of guessing. The safety gate is identical in every
mode: fill personal details = confirm, submit/send/apply = confirm,
passwords/payment/shell = blocked, no override.

## Evals

The deterministic core is scored offline — no screen, no model, no network (`bunkidive evals`):

| Suite | Result | Notes |
|---|---|---|
| Grammar validity | 34/34 | 12 valid accepted, 22 invalid/adversarial rejected |
| Safety-gate classification | 21/21 | incl. 5 adversarial blocked cases (password, card, shell, exfiltration, OTP) |
| Coordinate mapping | 5/5 | incl. multi-monitor offsets |
| Change gate | 5/5 | identical frames never re-sent to the planner |
| End-to-end loop (fakes) | 7/7 | blocked step + grammar rejection + clean audit log |
| Streaming dispatch | 2/2 | time-to-first-command 121ms streaming vs ~260ms batch (fake planner, 20ms/chunk); split-line parsing |
| Instant commands | 11/11 | zero-model-call matches; anything needing eyes falls through |
| Frame encoding | 1/1 | JPEG 1024px q72 ~40KiB vs PNG ~206KiB on a screenshot-ish frame |
| Prompt size | 1/1 | system+user ~267 tokens, history capped, latest frame only |
| Grounding + model profiles | 15/15 | 0–1000 / 0–1 / pixels / JSON dialects; out-of-range rejected for replan |
| Semantic resolution + modes | 12/12 | exact/fuzzy/ambiguous/none; password values never in planner context |
| Semantic safety gate | 14/14 | browser/program verbs incl. adversarial password/card/OTP fills |
| Model fallback chain | 3/3 | error + grammar-gibberish both switch models, task completes |
| **Total** | **131/131** | deterministic 72/72 + latency 15/15 + capability 44/44 |

69 unit tests pass (narration templates, web-interface conversation/confirm/guide/stop against the real server in demo mode, streaming parser split-chunks, provider request shaping with mocked HTTP for Ollama/OpenAI/Anthropic, API-key redaction in state/audit, instant-command safety routing) (`python -m unittest discover -s tests`, or pytest). These numbers say the guardrails do what they're told. They say **nothing** about how well an 8B local vision model reads real screens — that needs hardware-in-the-loop testing on the target PC, which is the next milestone: labelled tasks, success rate, steps-to-complete, misclick rate, published here whether flattering or not.

## Honest limitations

- **Not Skydive speed on the local model.** Skydive streams video to a frontier model. A local 8B vision model on a 12GB card means roughly 1–3 seconds per planning step (streaming + instant commands hide much of it) and occasional misclicks on dense screens. The optional API planner closes most of the speed gap at the cost of privacy + tokens — estimates above, verify with the timing HUD on your hardware. Simple, well-labelled UIs: good. Long fragile workflows: expect retries.
- **Windows-first, preview-grade.** Unsigned, no installer yet. Background mode (acting without moving your real pointer) is out of scope for v1 — it drives your actual mouse and keyboard, so don't fight it for the pointer mid-task.
- **DPI scaling** can offset clicks at 125%/150% display scaling; run the target monitor at 100% or set DPI awareness if clicks land off.
- **The safety gate is pattern matching**, not understanding. It errs toward asking, and hard-blocks the unforgivable stuff, but it is not a proof. Dry-run first, confirmations on, kill switch in reach.
- The local planner is only as private as your Ollama bind address — keep it on localhost (the default). API mode is explicitly not private: screen images go to the provider. API keys live only on this PC and are never logged, but treat the keys file like any credential file.

## Roadmap

- Hardware-in-the-loop eval suite with published success/misclick rates
- Streaming voice (talk while it acts, interrupt mid-task)
- MCP server so coding agents can drive the desktop through the same gate
- Signed Windows installer

## Credits

Inspired by OpenAI's Skydive and by [Freefall](https://github.com/walidboulanouar/freefall), the open-source alternative that showed this architecture works with any model. bunkidive is original code (MIT), written for one person's PC and rules — no Freefall code was copied.

Built by [Bhanuka Samarakkody](https://github.com/bunki-dev) — see also [roomsense](https://github.com/bunki-dev/roomsense) (WiFi CSI presence sensing with evals) and [trolley](https://github.com/bunki-dev/trolley) (supermarket agent with 41 eval scenarios).
