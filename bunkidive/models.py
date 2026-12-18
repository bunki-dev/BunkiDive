"""Model capability matrix for BunkiDive planners.

Different vision models want different frame sizes, speak different
coordinate dialects, and tolerate different prompt shapes. This module
is the single place that knowledge lives, so the planner, the UI and
the grounding normaliser (see :mod:`bunkidive.grounding`) can all ask
"how do I talk to this model?" instead of hard-coding per-model quirks.

Nothing here touches the network, the filesystem or API keys: it is a
pure description of models plus pure helper functions, so it is safe
to import anywhere and trivial to test. Provider ids match
:mod:`bunkidive.providers` (``local`` is Ollama; the rest are opt-in
APIs whose keys stay on this PC, masked and never logged).
"""
from __future__ import annotations

from dataclasses import dataclass, replace

__all__ = [
    "ModelProfile",
    "MODEL_MATRIX",
    "profile_for",
    "matrix_for_ui",
    "parse_fallback_chain",
    "format_fallback_chain",
    "probe_verdict",
]

# Provider ids, mirroring bunkidive.providers.PROVIDERS. Duplicated as
# plain strings (rather than imported) so this module stays dependency
# free and importable on its own; providers.py remains the authority
# for endpoints, keys and privacy notes.
_LOCAL = "local"
_API_PROVIDERS = ("openai", "anthropic", "gemini", "openrouter", "custom")
_PROVIDER_ALIASES = {"ollama": "local", "claude": "anthropic",
                     "google": "gemini"}
_PROVIDER_LABELS = {
    "local": "Local (Ollama)",
    "openai": "OpenAI",
    "anthropic": "Anthropic (Claude)",
    "gemini": "Google Gemini",
    "openrouter": "OpenRouter",
    "custom": "Custom (OpenAI-compatible)",
}
# Default model per provider when none is named (mirrors providers.py).
_DEFAULT_MODELS = {
    "local": "qwen3-vl:8b",
    "openai": "gpt-5-mini",
    "anthropic": "claude-sonnet-4-5",
    "gemini": "gemini-2.5-flash",
    "openrouter": "openai/gpt-5-mini",
    "custom": "",
}


@dataclass(frozen=True)
class ModelProfile:
    """How to talk to one planner model.

    Attributes:
        provider: Provider id (``local``, ``openai``, ...).
        model: Model name as the provider knows it.
        label: Human-readable name for the UI.
        frame_long_edge: Long edge, in pixels, to scale screen frames
            to before sending them to this model.
        coord_format: Coordinate dialect the model is asked to emit:
            ``"norm1000"`` (ints 0-1000, BunkiDive's canonical space),
            ``"unit"`` (floats 0.0-1.0), ``"pixels"`` (frame pixels)
            or ``"json"`` (a JSON object with x/y in 0-1000).
        prompt_style: ``"compact"``, ``"verbose"`` or ``"json"`` —
            how much instruction scaffolding the planner prompt uses.
        max_tokens: Output token budget for one planner reply.
        thinking: Whether to request extended thinking/reasoning
            where the provider supports it. Off for local models:
            it costs seconds per step and grounding rarely benefits.
        vision: Whether the model can see screen frames at all.
        notes: Plain-English note shown in the UI / docs.
    """

    provider: str
    model: str
    label: str
    frame_long_edge: int
    coord_format: str      # "norm1000" | "unit" | "pixels" | "json"
    prompt_style: str      # "compact" | "verbose" | "json"
    max_tokens: int
    thinking: bool
    vision: bool
    notes: str = ""


MODEL_MATRIX: tuple[ModelProfile, ...] = (
    # ---------------------------------------------------------- local
    ModelProfile(
        provider="local", model="qwen3-vl:4b",
        label="Qwen3-VL 4B (local)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=False, vision=True,
        notes="Small and fast; good on modest GPUs. Thinking off — "
              "it only adds latency to grounding.",
    ),
    ModelProfile(
        provider="local", model="qwen3-vl:8b",
        label="Qwen3-VL 8B (local)", frame_long_edge=1280,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=False, vision=True,
        notes="Default local planner. Native 0-1000 grounding; "
              "thinking off for low latency.",
    ),
    ModelProfile(
        provider="local", model="qwen3-vl:32b",
        label="Qwen3-VL 32B (local)", frame_long_edge=1280,
        coord_format="norm1000", prompt_style="verbose",
        max_tokens=320, thinking=False, vision=True,
        notes="Most accurate local option, needs a big GPU or patience. "
              "Thinking off for low latency.",
    ),
    ModelProfile(
        provider="local", model="llama3.2-vision:11b",
        label="Llama 3.2 Vision 11B (local)", frame_long_edge=1024,
        coord_format="pixels", prompt_style="verbose",
        max_tokens=320, thinking=False, vision=True,
        notes="Grounds in frame pixels rather than 0-1000; the "
              "grounding normaliser converts. Needs verbose prompts.",
    ),
    ModelProfile(
        provider="local", model="minicpm-v",
        label="MiniCPM-V (local)", frame_long_edge=1024,
        coord_format="unit", prompt_style="compact",
        max_tokens=220, thinking=False, vision=True,
        notes="Lightweight; emits 0.0-1.0 unit coordinates.",
    ),
    ModelProfile(
        provider="local", model="moondream",
        label="Moondream (local)", frame_long_edge=896,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=False, vision=True,
        notes="Tiny and very fast, weaker grounding — fine for simple "
              "screens, expect replans on dense UIs.",
    ),
    # ------------------------------------------------------------ API
    # API profiles are opt-in speed options: frames leave this PC.
    # The safety gate and audit log stay local either way.
    ModelProfile(
        provider="openai", model="gpt-5-mini",
        label="GPT-5 mini (OpenAI)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=True, vision=True,
        notes="Fast API planner; screen images go to OpenAI.",
    ),
    ModelProfile(
        provider="anthropic", model="claude-sonnet-4-5",
        label="Claude Sonnet 4.5 (Anthropic)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="verbose",
        max_tokens=320, thinking=True, vision=True,
        notes="Strong grounding and instruction following; screen "
              "images go to Anthropic.",
    ),
    ModelProfile(
        provider="gemini", model="gemini-2.5-flash",
        label="Gemini 2.5 Flash (Google)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=True, vision=True,
        notes="Low-latency API planner; screen images go to Google.",
    ),
    ModelProfile(
        provider="openrouter", model="openai/gpt-5-mini",
        label="GPT-5 mini (OpenRouter)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="compact",
        max_tokens=220, thinking=True, vision=True,
        notes="GPT-5 mini via OpenRouter; screen images go to the "
              "routed provider.",
    ),
    ModelProfile(
        provider="custom", model="",
        label="Custom (OpenAI-compatible)", frame_long_edge=1024,
        coord_format="norm1000", prompt_style="json",
        max_tokens=320, thinking=False, vision=True,
        notes="Your own OpenAI-compatible endpoint — set the base URL "
              "and model; vision depends on what you point it at.",
    ),
)


def _canonical_provider(provider_id: str | None) -> str:
    pid = (provider_id or _LOCAL).strip().lower()
    return _PROVIDER_ALIASES.get(pid, pid)


def _default_profile(provider: str, model: str) -> ModelProfile:
    """Sensible profile for a model that is not in the matrix."""
    if provider == _LOCAL:
        return ModelProfile(
            provider=provider, model=model,
            label=f"{model} (local)" if model else "Local (Ollama)",
            frame_long_edge=1024, coord_format="norm1000",
            prompt_style="compact", max_tokens=220, thinking=False,
            vision=True,
            notes="Not in the model matrix — using local defaults "
                  "(1024px frames, 0-1000 coordinates). Probe it to "
                  "check it can see the screen.",
        )
    if provider == "custom":
        base = next(p for p in MODEL_MATRIX if p.provider == "custom")
        return replace(base, model=model,
                       label=f"Custom ({model})" if model else base.label)
    label = _PROVIDER_LABELS.get(provider, provider)
    return ModelProfile(
        provider=provider, model=model,
        label=f"{model} ({label})" if model else label,
        frame_long_edge=1024, coord_format="norm1000",
        prompt_style="compact", max_tokens=220, thinking=False,
        vision=True,
        notes="Not in the model matrix — using API defaults "
              "(1024px frames, 0-1000 coordinates).",
    )


def profile_for(provider_id: str | None, model: str | None) -> ModelProfile:
    """Profile for ``model`` on ``provider_id``; never raises.

    Resolution order:

    1. Exact match in :data:`MODEL_MATRIX` (case-insensitive).
    2. Fuzzy prefix match within the provider, so a quantised or
       dated variant inherits its base model's profile while keeping
       the requested model name — e.g. ``qwen3-vl:8b-instruct-q4``
       gets the ``qwen3-vl:8b`` profile. The character after the
       matched prefix must be a separator (``-``, ``_``, ``:``, ``.``)
       so ``qwen3-vl:8bb`` does not silently match ``qwen3-vl:8b``.
       A bare family name (``qwen3-vl``) resolves to the provider's
       default model when that is one of the candidates.
    3. A sensible default for the provider kind: local models get
       1024px frames and 0-1000 coordinates with thinking off; API
       models get 1024px frames and 0-1000 coordinates.

    An empty ``model`` means the provider's default model. Unknown
    providers are treated as API providers rather than raising, so a
    typo in config degrades to a probe failure, not a crash.
    """
    provider = _canonical_provider(provider_id)
    requested = (model or "").strip()
    if not requested:
        requested = _DEFAULT_MODELS.get(provider, "")

    candidates = [p for p in MODEL_MATRIX if p.provider == provider]
    lowered = requested.lower()

    for profile in candidates:
        if profile.model.lower() == lowered:
            # Keep the requested spelling (it is what gets sent).
            return replace(profile, model=requested)

    # Fuzzy: longest matrix model that prefixes the request.
    prefix_matches = [
        p for p in candidates
        if p.model
        and lowered.startswith(p.model.lower())
        and len(lowered) > len(p.model)
        and lowered[len(p.model)] in "-_:. "
    ]
    if prefix_matches:
        best = max(prefix_matches, key=lambda p: len(p.model))
        return replace(best, model=requested)

    # Fuzzy the other way: bare family name, e.g. "qwen3-vl".
    family_matches = [
        p for p in candidates
        if p.model
        and p.model.lower().startswith(lowered)
        and len(p.model) > len(lowered)
        and p.model[len(lowered)] in "-_:. "
    ]
    if family_matches:
        default_model = _DEFAULT_MODELS.get(provider, "")
        for profile in family_matches:
            if profile.model == default_model:
                return replace(profile, model=requested)
        return replace(family_matches[0], model=requested)

    return _default_profile(provider, requested)


def matrix_for_ui() -> list[dict]:
    """The model matrix as JSON-safe dicts for the web UI."""
    return [
        {
            "provider": p.provider,
            "model": p.model,
            "label": p.label,
            "frame_long_edge": p.frame_long_edge,
            "coord_format": p.coord_format,
            "vision": p.vision,
            "notes": p.notes,
        }
        for p in MODEL_MATRIX
    ]


def parse_fallback_chain(text: str | None) -> list[tuple[str, str]]:
    """Parse a fallback chain like ``"openai:gpt-5-mini, local:qwen3-vl:8b"``.

    Each entry is ``provider:model`` split on the *first* colon only,
    because model names contain colons and slashes themselves
    (``qwen3-vl:8b``, ``openai/gpt-5-mini``). A bare provider
    (``"local"``) is allowed and means that provider's default model,
    returned as ``("local", "")``. Entries are separated by commas
    (semicolons and newlines also work). Empty input gives ``[]``.
    """
    if not text:
        return []
    chain: list[tuple[str, str]] = []
    for entry in str(text).replace(";", ",").replace("\n", ",").split(","):
        entry = entry.strip()
        if not entry:
            continue
        provider, sep, model = entry.partition(":")
        provider = provider.strip().lower()
        if not provider:
            raise ValueError(f"fallback entry has no provider: {entry!r}")
        chain.append((provider, model.strip() if sep else ""))
    return chain


def format_fallback_chain(chain) -> str:
    """Render a fallback chain back to text; inverse of the parser.

    ``format_fallback_chain(parse_fallback_chain(text))`` round-trips
    for canonical input. Entries with no model render as the bare
    provider name.
    """
    parts = []
    for provider, model in chain or []:
        provider = str(provider).strip().lower()
        model = str(model or "").strip()
        parts.append(f"{provider}:{model}" if model else provider)
    return ", ".join(parts)


def probe_verdict(provider_id: str | None, model: str | None, *,
                  reachable: bool, model_present: bool | None,
                  latency_ms: float | None,
                  vision: bool | None) -> dict:
    """Plain-English verdict for a provider/model probe. Pure function.

    Takes the raw probe facts and returns
    ``{"ok": bool, "verdict": str, "latency_ms": float | None}``.
    ``None`` facts mean "not checked" and are reported as unverified
    rather than assumed good. ``ok`` is only true when the provider
    answered, the model is present (or unchecked), and vision is
    supported (or unchecked) — a reachable text-only model is not ok
    for screen tasks, and a slow-but-working model is ok with a
    warning in the wording.
    """
    provider = _canonical_provider(provider_id)
    label = _PROVIDER_LABELS.get(provider, provider)
    name = (model or "").strip() or _DEFAULT_MODELS.get(provider, "")
    display = name or label

    if not reachable:
        if provider == _LOCAL:
            verdict = ("Can't reach Ollama — is it running on this PC? "
                       "Start Ollama and probe again.")
        else:
            verdict = (f"Can't reach {label} — check the internet "
                       f"connection, base URL and API key, then probe "
                       f"again.")
        return {"ok": False, "verdict": verdict,
                "latency_ms": latency_ms}

    if model_present is False:
        if provider == _LOCAL:
            verdict = (f"Ollama is reachable but {display} isn't "
                       f"installed — run: ollama pull {display}")
        else:
            verdict = (f"{label} is reachable but model {display} "
                       f"wasn't found — check the model name and that "
                       f"your key has access to it.")
        return {"ok": False, "verdict": verdict,
                "latency_ms": latency_ms}

    if vision is False:
        verdict = (f"{display} answered but doesn't support vision, "
                   f"so screen tasks won't work — pick a vision model.")
        return {"ok": False, "verdict": verdict,
                "latency_ms": latency_ms}

    if latency_ms is None:
        verdict = f"Ready — {display} answered on {label}."
    elif latency_ms <= 1000:
        verdict = (f"Ready — {display} answered fast "
                   f"({latency_ms:.0f} ms).")
    elif latency_ms <= 3000:
        verdict = (f"Ready — {display} answered ok "
                   f"({latency_ms:.0f} ms); steps will feel measured.")
    else:
        verdict = (f"Ready but slow — {display} took "
                   f"{latency_ms:.0f} ms to answer; expect laggy steps "
                   f"or pick a smaller/faster model.")

    unverified = []
    if model_present is None:
        unverified.append("model presence")
    if vision is None:
        unverified.append("vision")
    if unverified:
        verdict += (" Not verified: " + " and ".join(unverified) + ".")

    return {"ok": True, "verdict": verdict, "latency_ms": latency_ms}
