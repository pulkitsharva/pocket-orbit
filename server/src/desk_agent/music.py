"""Apple Music now-playing metadata, artwork and explicit seeking.

A tiny Swift helper talks to the local MediaRemote framework, so no Apple
Events/Automation prompt is needed and playback is never started.  Song
metadata and artwork are never logged.  The device-facing JSON intentionally
contains only what the screen displays.
"""
import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import settings

logger = logging.getLogger("uvicorn.error.desk_agent")

ART_SIZE = 140
ART_BYTES = ART_SIZE * ART_SIZE * 2
MAX_ARTWORK_SOURCE_BYTES = 8 * 1024 * 1024
STATUS_CACHE_SECONDS = 1.5
MAX_CACHED_ARTWORK = 4

_cache_lock = threading.Lock()
_cache: dict | None = None
_cache_at = 0.0
_artwork_lock = threading.Lock()
_artworks: "OrderedDict[str, bytes]" = OrderedDict()
_helper_lock = threading.Lock()
_helper_build_failed = False


class MusicUnavailable(Exception):
    """The helper or macOS now-playing service cannot be reached."""


class MusicSeekError(Exception):
    """The helper rejected a seek without crashing or timing out."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _timeout():
    try:
        return max(1.0, min(15.0, float(os.getenv("DESK_AGENT_MUSIC_TIMEOUT", "6"))))
    except ValueError:
        return 6.0


def _helper_path():
    global _helper_build_failed
    override = os.getenv("DESK_AGENT_MUSIC_HELPER", "").strip()
    if override:
        candidate = Path(override).expanduser()
        return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None
    bundled = Path(__file__).resolve().parents[2] / "bin" / "music_helper"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return bundled
    source = Path(__file__).resolve().with_name("music_helper.swift")
    if not source.is_file() or _helper_build_failed:
        return None
    target = settings.STATE_DIR / "music_helper"
    if target.is_file() and os.access(target, os.X_OK):
        return target
    swiftc = shutil.which("swiftc")
    if not swiftc:
        _helper_build_failed = True
        return None
    with _helper_lock:
        if target.is_file() and os.access(target, os.X_OK):
            return target
        if _helper_build_failed:
            return None
        try:
            settings.STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            partial = target.with_name(f".music_helper-{os.getpid()}")
            result = subprocess.run([swiftc, "-O", str(source), "-o", str(partial)],
                                    capture_output=True, timeout=180, check=False)
            if result.returncode != 0 or not partial.is_file():
                _helper_build_failed = True
                logger.warning("stage=music event=helper_build_failed")
                return None
            os.chmod(partial, 0o700)
            os.replace(partial, target)
            return target
        except (OSError, subprocess.TimeoutExpired):
            _helper_build_failed = True
            logger.warning("stage=music event=helper_build_error")
            return None


def _run_helper(args, timeout=None):
    helper = _helper_path()
    if not helper:
        raise MusicUnavailable()
    try:
        result = subprocess.run([str(helper), *args], capture_output=True, text=True,
                                timeout=timeout or _timeout(), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MusicUnavailable() from exc
    if result.returncode != 0:
        raise MusicUnavailable()
    try:
        data = json.loads(result.stdout.strip() or "{}")
    except (ValueError, TypeError) as exc:
        raise MusicUnavailable() from exc
    if not isinstance(data, dict):
        raise MusicUnavailable()
    return data


def clear_cache():
    global _cache, _cache_at
    with _cache_lock:
        _cache = None
        _cache_at = 0.0


def _current_raw():
    global _cache, _cache_at
    now = time.monotonic()
    with _cache_lock:
        if _cache is not None and STATUS_CACHE_SECONDS > 0 and now - _cache_at < STATUS_CACHE_SECONDS:
            return dict(_cache), _cache_at
    raw = _run_helper(["nowplaying"])
    if raw.get("state") not in ("playing", "paused", "stopped"):
        raw = {"state": "unavailable"}
    fetched_at = time.monotonic()
    if STATUS_CACHE_SECONDS > 0 and raw.get("state") in ("playing", "paused", "stopped"):
        with _cache_lock:
            _cache = dict(raw)
            _cache_at = fetched_at
    return raw, fetched_at


def _number(value, default=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    value = float(value)
    return value if math.isfinite(value) else default


def _text(value, limit=200):
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split())
    return cleaned[:limit]


def status():
    """Return sanitized now-playing status with latency-compensated elapsed time."""
    try:
        raw, fetched_at = _current_raw()
    except MusicUnavailable:
        return {"state": "unavailable"}
    state = raw.get("state")
    if state not in ("playing", "paused"):
        return {"state": "stopped", "playing": False}
    playing = state == "playing" and bool(raw.get("playing"))
    state = "playing" if playing else "paused"
    duration = max(0.0, min(_number(raw.get("duration")), 24 * 3600.0))
    elapsed = max(0.0, _number(raw.get("elapsed")))
    rate = max(0.0, min(_number(raw.get("rate"), 1.0 if playing else 0.0), 2.0))
    if playing:
        elapsed += max(0.0, time.monotonic() - fetched_at) * rate
    if duration > 0:
        elapsed = min(elapsed, duration)
    digest = raw.get("artwork_digest")
    artwork_id = digest if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{16}", digest) else None
    return {
        "state": state,
        "playing": playing,
        "title": _text(raw.get("title")),
        "artist": _text(raw.get("artist")),
        "duration": round(duration, 3),
        "elapsed": round(elapsed, 3),
        "can_seek": bool(raw.get("can_seek")) and duration > 0,
        "artwork_id": artwork_id,
    }


def _bmp_to_rgb565(data: bytes, width: int = ART_SIZE, height: int = ART_SIZE):
    """Convert a 24/32-bit uncompressed BMP (as written by sips) to RGB565 LE."""
    if len(data) < 54 or data[:2] != b"BM":
        return None
    offset = struct.unpack_from("<I", data, 10)[0]
    header_size = struct.unpack_from("<I", data, 14)[0]
    if header_size < 40:
        return None
    bmp_width, bmp_height = struct.unpack_from("<ii", data, 18)
    planes, bpp = struct.unpack_from("<HH", data, 26)
    compression = struct.unpack_from("<I", data, 30)[0]
    if (bmp_width != width or abs(bmp_height) != height or planes != 1 or
            bpp not in (24, 32) or compression != 0):
        return None
    top_down = bmp_height < 0
    step = bpp // 8
    row_stride = ((width * step + 3) // 4) * 4
    if offset + row_stride * height > len(data):
        return None
    out = bytearray(width * height * 2)
    for y in range(height):
        source_y = y if top_down else height - 1 - y
        row = offset + source_y * row_stride
        for x in range(width):
            pixel = row + x * step
            blue, green, red = data[pixel], data[pixel + 1], data[pixel + 2]
            value = ((red & 0xF8) << 8) | ((green & 0xFC) << 3) | (blue >> 3)
            struct.pack_into("<H", out, (y * width + x) * 2, value)
    return bytes(out)


def artwork(artwork_id: str):
    """Return cached 140x140 RGB565 artwork bytes, or None when unavailable."""
    if not isinstance(artwork_id, str) or not re.fullmatch(r"[0-9a-f]{16}", artwork_id):
        return None
    with _artwork_lock:
        cached = _artworks.get(artwork_id)
        if cached is not None:
            _artworks.move_to_end(artwork_id)
            return cached
    try:
        with tempfile.TemporaryDirectory(prefix="desk-music-") as temp_dir:
            directory = Path(temp_dir)
            raw_path = directory / "artwork.bin"
            raw = _run_helper(["nowplaying", "--artwork-out", str(raw_path)])
            if raw.get("artwork_digest") != artwork_id or not raw_path.is_file():
                return None
            if raw_path.stat().st_size > MAX_ARTWORK_SOURCE_BYTES:
                return None
            mime = raw.get("artwork_mime")
            suffix = ".jpg" if mime == "image/jpeg" else ".png" if mime == "image/png" else ".bin"
            source = directory / ("artwork" + suffix)
            raw_path.replace(source)
            bmp_path = directory / "artwork.bmp"
            try:
                result = subprocess.run(
                    ["/usr/bin/sips", "-s", "format", "bmp",
                     "--resampleHeightWidth", str(ART_SIZE), str(ART_SIZE),
                     str(source), "--out", str(bmp_path)],
                    capture_output=True, timeout=5, check=False)
            except (OSError, subprocess.TimeoutExpired):
                return None
            if result.returncode != 0 or not bmp_path.is_file():
                return None
            if bmp_path.stat().st_size > 2 * 1024 * 1024:
                return None
            pixels = _bmp_to_rgb565(bmp_path.read_bytes())
    except (MusicUnavailable, OSError):
        return None
    if pixels is None or len(pixels) != ART_BYTES:
        return None
    with _artwork_lock:
        _artworks[artwork_id] = pixels
        _artworks.move_to_end(artwork_id)
        while len(_artworks) > MAX_CACHED_ARTWORK:
            _artworks.popitem(last=False)
    return pixels


def seek(position):
    """Seek Apple Music to an absolute position in seconds."""
    if (isinstance(position, bool) or not isinstance(position, (int, float)) or
            not math.isfinite(position) or not 0 <= position <= 24 * 3600):
        raise ValueError("Position must be a finite number of seconds.")
    raw = _run_helper(["seek", f"{float(position):.3f}"])
    if raw.get("ok") is True:
        clear_cache()
        return True
    raise MusicSeekError(raw.get("error") if isinstance(raw.get("error"), str) else "failed")
