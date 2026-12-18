"""Screen capture with change gating + latency-tuned encoding.

Frames are downscaled (1280px long edge local, 1024px for API
providers) and JPEG-encoded — a screenshot JPEG at quality ~72 is
typically 5-10x smaller than the PNG, which is upload time on API
providers and vision-encode time locally. Frames are only sent to
the planner when the screen actually changed; an unchanged screen
sends a short "screen unchanged" note instead of the same image
again. Optionally, a crop of just the changed region rides along as
a second image so the model can read small text that moved.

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
    # Latency encoding: JPEG bytes actually sent to the planner
    # (falls back to the PNG when Pillow is unavailable).
    jpeg_bytes: bytes = b""
    crop_b64: str = ""        # optional changed-region crop, base64 JPEG

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png_bytes).hexdigest()

    @property
    def b64(self) -> str:
        return base64.b64encode(self.png_bytes).decode("ascii")

    @property
    def mime(self) -> str:
        return "image/jpeg" if self.jpeg_bytes else "image/png"

    @property
    def image_bytes(self) -> bytes:
        return self.jpeg_bytes or self.png_bytes

    @property
    def image_b64(self) -> str:
        return base64.b64encode(self.image_bytes).decode("ascii")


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

    def __init__(self, monitor: int = 1, long_edge: int = 1280,
                 jpeg_quality: int = 72):
        try:
            import mss
        except ImportError as exc:
            raise RuntimeError(
                "mss is not installed — run: pip install 'bunkidive[capture]'"
            ) from exc
        self._mss = mss.mss()
        self._monitor_index = monitor
        self._long_edge = long_edge
        self._jpeg_quality = jpeg_quality

    def grab(self) -> Frame:
        mon = self._mss.monitors[self._monitor_index]
        shot = self._mss.grab(mon)
        import mss.tools
        raw_png = mss.tools.to_png(shot.rgb, shot.size)
        png, w, h = downscale_png(raw_png, self._long_edge)
        jpeg, jw, jh = encode_jpeg(raw_png, self._long_edge,
                                   self._jpeg_quality)
        return Frame(
            png_bytes=png,
            jpeg_bytes=jpeg,
            width=w or shot.size[0],
            height=h or shot.size[1],
            monitor_left=mon["left"],
            monitor_top=mon["top"],
            monitor_width=mon["width"],
            monitor_height=mon["height"],
        )


def encode_jpeg(png_bytes: bytes, long_edge: int = 1280,
                quality: int = 72) -> tuple[bytes, int, int]:
    """Downscale + JPEG-encode a PNG screenshot for the planner.

    Returns (jpeg_bytes, width, height); (b"", 0, 0) without Pillow,
    in which case callers fall back to the PNG.
    """
    try:
        from PIL import Image
    except ImportError:
        return b"", 0, 0
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = img.size
    scale = min(1.0, long_edge / max(w, h))
    if scale < 1.0:
        img = img.resize((round(w * scale), round(h * scale)),
                         Image.BILINEAR)  # fast resize; plenty for a vision model
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(30, min(95, quality)),
             optimize=True)
    return buf.getvalue(), img.size[0], img.size[1]


def changed_bbox(old_png: bytes, new_png: bytes,
                 pad_frac: float = 0.04) -> tuple[int, int, int, int] | None:
    """Bounding box (normalised 0-1000) of what changed, or None.

    Pure-Pillow diff on a downscaled copy — cheap. Used for the
    optional changed-region crop; coordinates are in the same
    normalised space the planner clicks in.
    """
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return None
    try:
        a = Image.open(io.BytesIO(old_png)).convert("L")
        b = Image.open(io.BytesIO(new_png)).convert("L")
    except Exception:  # noqa: BLE001 - undecodable frame, no crop
        return None
    if a.size != b.size:
        return None
    w, h = a.size
    small = (min(320, w), max(1, round(h * min(320, w) / w)))
    diff = ImageChops.difference(a.resize(small), b.resize(small))
    bbox = diff.point(lambda v: 255 if v > 24 else 0).getbbox()
    if not bbox:
        return None
    x0, y0, x1, y1 = bbox
    pad_x, pad_y = pad_frac * small[0], pad_frac * small[1]
    return (
        max(0, round((x0 - pad_x) / small[0] * 1000)),
        max(0, round((y0 - pad_y) / small[1] * 1000)),
        min(1000, round((x1 + pad_x) / small[0] * 1000)),
        min(1000, round((y1 + pad_y) / small[1] * 1000)),
    )


def crop_jpeg_b64(png_bytes: bytes, bbox: tuple[int, int, int, int],
                  quality: int = 80) -> str:
    """JPEG of just the changed region, base64. '' without Pillow."""
    try:
        from PIL import Image
    except ImportError:
        return ""
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = img.size
    box = (round(bbox[0] / 1000 * w), round(bbox[1] / 1000 * h),
           round(bbox[2] / 1000 * w), round(bbox[3] / 1000 * h))
    if box[2] - box[0] < 24 or box[3] - box[1] < 24:
        return ""
    buf = io.BytesIO()
    img.crop(box).save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")
