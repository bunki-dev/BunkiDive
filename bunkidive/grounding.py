"""Coordinate dialect normalisation for planner output.

BunkiDive's canonical coordinate space is integers 0-1000 on both
axes (see :mod:`bunkidive.grammar`): the model never needs to know
the real screen resolution, and the executor scales 0-1000 to the
actual display. But vision models each speak their own dialect —
Qwen grounds natively in 0-1000, MiniCPM-V in 0.0-1.0 unit floats,
Llama 3.2 Vision in frame pixels, and any of them may wrap a point
in JSON or brackets on a bad day. Which dialect to *ask* for is
recorded per model in :mod:`bunkidive.models`; this module is the
forgiving reader that converts whatever came back into canonical
``click X Y`` / ``drag X1 Y1 X2 Y2`` lines before the strict grammar
and the safety gate see them.

Policy on out-of-range values — clamp the trivial, reject the rest:

* Slight overshoot is clamped: a unit coordinate of 1.0001, or a
  pixel coordinate within 1% past the frame edge, is rounding noise
  and becomes 1000.
* Big errors raise :class:`GroundingError` so the agent replans
  instead of clicking somewhere silently wrong: negative values,
  a 0-1000 coordinate of 1004 with no frame size to reinterpret it
  as pixels, a unit coordinate of 1.5, NaN/inf, non-numeric junk.
"""
from __future__ import annotations

import json
import math
import re

__all__ = [
    "GroundingError",
    "normalise_point",
    "parse_point_text",
    "normalise_line",
]

COORD_MIN, COORD_MAX = 0, 1000

# How far past the edge still counts as rounding noise (1%).
_OVERSHOOT = 0.01

_FORMATS = {"norm1000", "unit", "pixels", "json"}
_FORMAT_ALIASES = {
    "norm": "norm1000", "normalized": "norm1000",
    "normalised": "norm1000", "0-1000": "norm1000",
    "0-1": "unit", "fraction": "unit",
    "pixel": "pixels", "px": "pixels",
}

_NUMBER_RE = re.compile(
    r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


class GroundingError(ValueError):
    """A coordinate could not be normalised; the agent should replan."""


# ------------------------------------------------------------------ utils
def _canonical_fmt(fmt: str | None) -> str:
    name = (fmt or "norm1000").strip().lower()
    name = _FORMAT_ALIASES.get(name, name)
    if name not in _FORMATS:
        raise GroundingError(
            f"unknown coordinate format {fmt!r} — expected one of: "
            + ", ".join(sorted(_FORMATS)))
    return name


def _as_number(value, axis: str) -> tuple[float, bool]:
    """Return ``(float_value, was_float_like)`` or raise GroundingError.

    Float-likeness matters in the 0-1000 dialect: ``1.0`` is a unit
    coordinate (right/bottom edge) while ``1`` is a 0-1000 coordinate
    (near the left/top edge). Numeric strings keep the distinction
    via their spelling (``"1.0"`` vs ``"1"``).
    """
    if isinstance(value, bool) or value is None:
        raise GroundingError(f"{axis} coordinate is not a number: {value!r}")
    if isinstance(value, int):
        result, float_like = float(value), False
    elif isinstance(value, float):
        result, float_like = value, True
    elif isinstance(value, str):
        text = value.strip()
        if not _NUMBER_RE.match(text):
            raise GroundingError(
                f"{axis} coordinate is not a number: {value!r}")
        result = float(text)
        float_like = any(c in text for c in ".eE")
    else:
        try:
            result = float(value)
        except (TypeError, ValueError):
            raise GroundingError(
                f"{axis} coordinate is not a number: {value!r}")
        float_like = True
    if math.isnan(result) or math.isinf(result):
        raise GroundingError(f"{axis} coordinate is not finite: {value!r}")
    if result < 0:
        raise GroundingError(f"{axis} coordinate is negative: {value!r}")
    return result, float_like


def _frame_dim(value, axis: str) -> float:
    """Validate one frame dimension; 0/None means 'not supplied'."""
    if value is None:
        return 0.0
    try:
        dim = float(value)
    except (TypeError, ValueError):
        raise GroundingError(f"frame {axis} is not a number: {value!r}")
    if math.isnan(dim) or math.isinf(dim) or dim < 0:
        raise GroundingError(f"frame {axis} is invalid: {value!r}")
    return dim


def _round_clamp(value: float) -> int:
    """Round half up (coordinates are non-negative) and clamp 0-1000."""
    return max(COORD_MIN, min(COORD_MAX, int(math.floor(value + 0.5))))


def _from_unit(value: float, axis: str) -> int:
    if value > 1.0 + _OVERSHOOT:
        raise GroundingError(
            f"{axis} unit coordinate {value} is well past 1.0 — "
            f"wrong dialect or a bad guess; replan")
    return _round_clamp(value * 1000.0)


def _from_pixels(value: float, dim: float, axis: str) -> int:
    if dim <= 0:
        raise GroundingError(
            f"{axis} coordinate {value} looks like pixels but no "
            f"frame size was supplied to scale it")
    if value > dim * (1.0 + _OVERSHOOT):
        raise GroundingError(
            f"{axis} pixel coordinate {value} is well past the "
            f"frame edge ({dim:g}px); replan")
    return _round_clamp(value / dim * 1000.0)


def _from_norm1000(value: float, float_like: bool, dim: float,
                   axis: str) -> int:
    """One axis in the 0-1000 dialect, tolerating unit/pixel slips."""
    if float_like and value <= 1.0:
        # A float in 0.0-1.0 is the unit dialect (1.0 = far edge).
        # An int 0/1 stays a 0-1000 coordinate (near edge).
        return _from_unit(value, axis)
    if value <= COORD_MAX:
        return _round_clamp(value)
    # Past 1000: only believable as frame pixels, and only when the
    # frame size is known. 1004 with no frame size is a bad guess,
    # not something to silently clamp to the edge.
    return _from_pixels(value, dim, axis)


# ------------------------------------------------------------------ point
def normalise_point(x, y, frame_w=0, frame_h=0,
                    fmt: str = "norm1000") -> tuple[int, int]:
    """Normalise one point to canonical ints in 0-1000 on both axes.

    Args:
        x, y: Coordinates in the dialect named by ``fmt``. Ints,
            floats and numeric strings are accepted; booleans,
            NaN/inf, negatives and non-numeric values raise
            :class:`GroundingError`.
        frame_w, frame_h: Pixel size of the frame the model saw.
            Required for ``fmt="pixels"``; also lets a ``norm1000``
            value past 1000 be reinterpreted as pixels.
        fmt: ``"norm1000"`` (canonical; also accepts float unit
            values 0.0-1.0 per axis, since models slip dialects),
            ``"unit"`` (0.0-1.0 floats), ``"pixels"`` (frame pixels)
            or ``"json"`` (same numbers as ``norm1000``).

    Slight overshoot clamps (unit 1.0001 -> 1000; pixels within 1%
    past the frame edge -> 1000). Anything further out raises
    :class:`GroundingError` so the agent replans rather than
    clicking a silently-clamped wrong spot.

    Ambiguity note: in ``norm1000`` the int ``1`` means 1/1000 across
    while the float ``1.0`` means the far edge, and a pixel value
    that happens to fall inside 0-1000 is read as 0-1000 — pass
    ``fmt="pixels"`` (from the model profile) when the model is
    known to ground in pixels.
    """
    dialect = _canonical_fmt(fmt)
    width = _frame_dim(frame_w, "width")
    height = _frame_dim(frame_h, "height")
    xv, x_float = _as_number(x, "x")
    yv, y_float = _as_number(y, "y")

    if dialect == "unit":
        return _from_unit(xv, "x"), _from_unit(yv, "y")
    if dialect == "pixels":
        return (_from_pixels(xv, width, "x"),
                _from_pixels(yv, height, "y"))

    # norm1000 / json. If both axes are floats hugging 0-1 (allowing
    # the slight-overshoot clamp), the whole point is unit dialect —
    # this keeps (1.0001, 0.5) at the right edge instead of reading
    # x as the 0-1000 value 1.
    if (x_float and y_float
            and xv <= 1.0 + _OVERSHOOT and yv <= 1.0 + _OVERSHOOT):
        return _from_unit(xv, "x"), _from_unit(yv, "y")
    return (_from_norm1000(xv, x_float, width, "x"),
            _from_norm1000(yv, y_float, height, "y"))


def _parse_token(token: str, axis: str):
    """Parse a text token to int or float, preserving float-likeness."""
    text = token.strip()
    if not _NUMBER_RE.match(text):
        raise GroundingError(f"{axis} coordinate is not a number: {token!r}")
    if any(c in text for c in ".eE"):
        return float(text)
    return int(text)


def parse_point_text(text, frame_w=0, frame_h=0,
                     fmt: str = "norm1000") -> tuple[int, int]:
    """Parse a point written as text and normalise it to 0-1000 ints.

    Accepted shapes (coordinates in any dialect ``fmt`` allows)::

        "512 340"   "512,340"   "512, 340"   "[512, 340]"
        "(512,340)" '{"x": 512, "y": 340}'   "x=512 y=340"

    Floats work everywhere (``"0.512 0.340"`` is the unit dialect).
    Anything else — one number, three numbers, words — raises
    :class:`GroundingError`.
    """
    if not isinstance(text, str) or not text.strip():
        raise GroundingError(f"no point in text: {text!r}")
    stripped = text.strip()

    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            raise GroundingError(f"unparseable JSON point: {text!r}")
        if not isinstance(data, dict):
            raise GroundingError(f"JSON point is not an object: {text!r}")
        lowered = {str(k).lower(): v for k, v in data.items()}
        if "x" not in lowered or "y" not in lowered:
            raise GroundingError(
                f'JSON point needs "x" and "y": {text!r}')
        return normalise_point(lowered["x"], lowered["y"],
                               frame_w, frame_h, fmt)

    labelled = re.findall(r"([xy])\s*[:=]\s*([^\s,;]+)", stripped,
                          flags=re.IGNORECASE)
    if labelled:
        values = {}
        for axis, token in labelled:
            axis = axis.lower()
            if axis in values:
                raise GroundingError(f"duplicate {axis} in point: {text!r}")
            values[axis] = _parse_token(token, axis)
        # Nothing but the two labelled values may be present.
        residue = re.sub(r"[xy]\s*[:=]\s*[^\s,;]+", "", stripped,
                         flags=re.IGNORECASE).strip(" ,;[]()")
        if residue or set(values) != {"x", "y"}:
            raise GroundingError(f"unparseable point: {text!r}")
        return normalise_point(values["x"], values["y"],
                               frame_w, frame_h, fmt)

    inner = stripped
    if len(inner) >= 2 and (inner[0], inner[-1]) in (
            ("[", "]"), ("(", ")")):
        inner = inner[1:-1].strip()
    tokens = [t for t in re.split(r"[\s,;]+", inner) if t]
    if len(tokens) != 2:
        raise GroundingError(
            f"point needs exactly two coordinates: {text!r}")
    return normalise_point(_parse_token(tokens[0], "x"),
                           _parse_token(tokens[1], "y"),
                           frame_w, frame_h, fmt)


# ------------------------------------------------------------------- line
def _drag_points(rest: str, frame_w, frame_h, fmt) -> tuple:
    """Extract the two endpoints of a drag from its argument text."""
    stripped = rest.strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except ValueError:
            raise GroundingError(f"unparseable JSON drag: {rest!r}")
        if not isinstance(data, dict):
            raise GroundingError(f"JSON drag is not an object: {rest!r}")
        lowered = {str(k).lower(): v for k, v in data.items()}
        keys = ("x1", "y1", "x2", "y2")
        if not all(k in lowered for k in keys):
            raise GroundingError(
                f'JSON drag needs "x1", "y1", "x2", "y2": {rest!r}')
        start = normalise_point(lowered["x1"], lowered["y1"],
                                frame_w, frame_h, fmt)
        end = normalise_point(lowered["x2"], lowered["y2"],
                              frame_w, frame_h, fmt)
        return start, end

    labelled = re.findall(r"([xy][12])\s*[:=]\s*([^\s,;]+)", stripped,
                          flags=re.IGNORECASE)
    if labelled:
        values = {}
        for axis, token in labelled:
            axis = axis.lower()
            if axis in values:
                raise GroundingError(f"duplicate {axis} in drag: {rest!r}")
            values[axis] = _parse_token(token, axis)
        residue = re.sub(r"[xy][12]\s*[:=]\s*[^\s,;]+", "", stripped,
                         flags=re.IGNORECASE).strip(" ,;[]()")
        if residue or set(values) != {"x1", "y1", "x2", "y2"}:
            raise GroundingError(f"unparseable drag: {rest!r}")
        start = normalise_point(values["x1"], values["y1"],
                                frame_w, frame_h, fmt)
        end = normalise_point(values["x2"], values["y2"],
                              frame_w, frame_h, fmt)
        return start, end

    # "100 200 300 400", "100,200 300,400", "[100, 200] [300, 400]",
    # "(100,200) (300,400)" — brackets/commas are just separators.
    tokens = [t for t in re.split(r"[\s,;()\[\]]+", stripped) if t]
    if len(tokens) != 4:
        raise GroundingError(
            f"drag takes x1 y1 x2 y2, got: {rest!r}")
    numbers = [_parse_token(t, axis)
               for t, axis in zip(tokens, ("x1", "y1", "x2", "y2"))]
    start = normalise_point(numbers[0], numbers[1], frame_w, frame_h, fmt)
    end = normalise_point(numbers[2], numbers[3], frame_w, frame_h, fmt)
    return start, end


def normalise_line(line, frame_w=0, frame_h=0,
                   fmt: str = "norm1000") -> str:
    """Canonicalise one planner line's coordinates, if it has any.

    ``click``/``drag`` lines in any dialect (see
    :func:`parse_point_text` for the accepted shapes) come back as
    canonical ``"click X Y"`` / ``"drag X1 Y1 X2 Y2"`` with ints in
    0-1000, ready for the strict grammar. Every other line is
    returned unchanged apart from stripping surrounding whitespace —
    validating those is the grammar's job, not this module's.
    Malformed click/drag lines raise :class:`GroundingError`.
    """
    if not isinstance(line, str):
        raise GroundingError(f"planner line is not text: {line!r}")
    stripped = line.strip()
    if not stripped:
        return ""
    verb, _, rest = stripped.partition(" ")
    verb = verb.lower()
    # A verb glued to its arguments, e.g. "click[512,340]" or
    # 'click{"x":512,"y":340}'.
    if not rest:
        for candidate in ("click", "drag"):
            if verb.startswith(candidate) and len(verb) > len(candidate):
                rest = stripped[len(candidate):].strip()
                verb = candidate
                break
    if verb == "click":
        if not rest.strip():
            raise GroundingError("click takes x y")
        x, y = parse_point_text(rest, frame_w, frame_h, fmt)
        return f"click {x} {y}"
    if verb == "drag":
        if not rest.strip():
            raise GroundingError("drag takes x1 y1 x2 y2")
        (x1, y1), (x2, y2) = _drag_points(rest, frame_w, frame_h, fmt)
        return f"drag {x1} {y1} {x2} {y2}"
    return stripped
