"""Screen capture with change gating.

Frames are downscaled to a 1280px long edge (plenty for an 8B vision
model, much faster than full-res) and only sent to the planner when the
screen actually changed — the change gate is what keeps a local model
feeling responsive instead of re-reading an identical screen every step.

`mss` and Pillow are optional extras; the change-detection and hashing
logic is pure stdlib and unit-tested headlessly.
"""
from __future__ import annotations

import base64
import hashlib
import io
from dataclasses import dataclass


@dataclass
class Frame:
    png_bytes: bytes
    width: int
    height: int
    # Geometry of the captured monitor in real pixels (for coord mapping)
    monitor_left: int = 0
    monitor_top: int = 0
    monitor_width: int = 0
    monitor_height: int = 0

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png_bytes).hexdigest()

    @property
    def b64(self) -> str:
        return base64.b64encode(self.png_bytes).decode("ascii")


def sample_signature(png_bytes: bytes, samples: int = 256) -> bytes:
    """Cheap perceptual signature: evenly spaced byte samples.

    Good enough to answer "did the screen change?" without decoding the
    image. Not a security hash — Frame.sha256 is for the audit log.
    """
    if not png_bytes:
        return b""
    step = max(1, len(png_bytes) // samples)
    return png_bytes[::step][:samples]


def changed_fraction(a: bytes, b: bytes) -> float:
    """Fraction of sampled positions that differ between two signatures."""
    if not a or not b:
        return 1.0
    n = min(len(a), len(b))
    if n == 0:
        return 1.0
    diff = sum(1 for i in range(n) if a[i] != b[i])
    return diff / n


class ChangeGate:
    """Decides whether a new frame is worth sending to the planner."""

    def __init__(self, threshold: float = 0.02):
        self.threshold = threshold
        self._last_sig: bytes | None = None

    def should_send(self, frame: Frame, force: bool = False) -> bool:
        sig = sample_signature(frame.png_bytes)
        if force or self._last_sig is None:
            self._last_sig = sig
            return True
        if changed_fraction(self._last_sig, sig) >= self.threshold:
            self._last_sig = sig
            return True
        return False

    def reset(self) -> None:
        self._last_sig = None


def downscale_png(png_bytes: bytes, long_edge: int = 1280) -> tuple[bytes, int, int]:
    """Downscale a PNG so its long edge is at most `long_edge` px.

    Uses Pillow when available; without it, returns the original bytes
    (width/height 0 = unknown). Pillow is in the [capture] extra.
    """
    try:
        from PIL import Image
    except ImportError:
        return png_bytes, 0, 0
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = img.size
    scale = min(1.0, long_edge / max(w, h))
    if scale < 1.0:
        img = img.resize((round(w * scale), round(h * scale)))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), img.size[0], img.size[1]


class ScreenCapture:
    """mss-backed capture. Import is lazy so the core runs headless."""

    def __init__(self, monitor: int = 1, long_edge: int = 1280):
        try:
            import mss
        except ImportError as exc:
            raise RuntimeError(
                "mss is not installed — run: pip install 'bunkidive[capture]'"
            ) from exc
        self._mss = mss.mss()
        self._monitor_index = monitor
        self._long_edge = long_edge

    def grab(self) -> Frame:
        mon = self._mss.monitors[self._monitor_index]
        shot = self._mss.grab(mon)
        import mss.tools
        raw_png = mss.tools.to_png(shot.rgb, shot.size)
        png, w, h = downscale_png(raw_png, self._long_edge)
        return Frame(
            png_bytes=png,
            width=w or shot.size[0],
            height=h or shot.size[1],
            monitor_left=mon["left"],
            monitor_top=mon["top"],
            monitor_width=mon["width"],
            monitor_height=mon["height"],
        )
