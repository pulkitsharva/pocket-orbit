import json
import struct
import time

import pytest
from fastapi.testclient import TestClient

from desk_agent import main, music


@pytest.fixture(autouse=True)
def reset_music_state(monkeypatch):
    monkeypatch.setattr(music, "STATUS_CACHE_SECONDS", 0)
    music.clear_cache()
    music._artworks.clear()
    yield
    music.clear_cache()
    music._artworks.clear()


def test_status_sanitizes_metadata_and_has_no_private_fields(monkeypatch):
    raw = {
        "state": "playing", "playing": True,
        "title": "  Line one\nline two  ", "artist": "Some Artist",
        "album": "Private Album Name", "duration": 240.5, "elapsed": 10.2,
        "rate": 1.0, "can_seek": True, "unique_id": "secret-id",
        "artwork_available": True, "artwork_digest": "0123456789abcdef",
    }
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: dict(raw))
    result = music.status()
    assert result == {
        "state": "playing", "playing": True, "title": "Line one line two",
        "artist": "Some Artist", "duration": 240.5, "elapsed": 10.2,
        "can_seek": True, "artwork_id": "0123456789abcdef",
    }
    assert "album" not in result and "unique_id" not in result and "rate" not in result


def test_status_treats_stopped_paused_unavailable_and_bad_artwork(monkeypatch):
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {"state": "stopped", "playing": False})
    assert music.status() == {"state": "stopped", "playing": False}
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {
        "state": "playing", "playing": True, "title": "Song", "artist": "Artist",
        "duration": 100, "elapsed": 20, "rate": 1, "can_seek": True,
        "artwork_digest": "not-a-digest",
    })
    result = music.status()
    assert result["state"] == "playing" and result["artwork_id"] is None
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {
        "state": "paused", "playing": False, "title": "Song", "artist": "Artist",
        "duration": 100, "elapsed": 20, "rate": 0, "can_seek": True, "artwork_digest": None,
    })
    paused = music.status()
    assert paused["state"] == "paused" and paused["playing"] is False and paused["artwork_id"] is None
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {"state": "weird"})
    assert music.status() == {"state": "stopped", "playing": False}

    def unavailable(args, timeout=None):
        raise music.MusicUnavailable()
    monkeypatch.setattr(music, "_run_helper", unavailable)
    assert music.status() == {"state": "unavailable"}


def test_status_caches_and_extrapolates_elapsed_for_playing_only(monkeypatch):
    monkeypatch.setattr(music, "STATUS_CACHE_SECONDS", 10)
    calls = []

    def helper(args, timeout=None):
        calls.append(args)
        return {"state": "playing", "playing": True, "title": "T", "artist": "A",
                "duration": 30, "elapsed": 20, "rate": 1, "can_seek": True,
                "artwork_digest": None}

    monkeypatch.setattr(music, "_run_helper", helper)
    first = music.status()
    assert first["elapsed"] == pytest.approx(20, abs=0.05)
    time.sleep(0.06)
    second = music.status()
    assert len(calls) == 1
    assert second["elapsed"] >= 20.04  # interpolated while cached, clamped to duration
    assert second["elapsed"] <= 30
    time.sleep(0.06)
    assert music.status()["elapsed"] < 30  # still clamped
    music.clear_cache()
    music.status()
    assert len(calls) == 2


def test_seek_passes_validated_position_and_clears_cache(monkeypatch):
    calls = []

    def helper(args, timeout=None):
        calls.append(args)
        if args[0] == "seek":
            return {"ok": True}
        return {"state": "playing", "playing": True, "title": "T", "artist": "A",
                "duration": 100, "elapsed": 5, "rate": 1, "can_seek": True,
                "artwork_digest": None}

    monkeypatch.setattr(music, "STATUS_CACHE_SECONDS", 10)
    monkeypatch.setattr(music, "_run_helper", helper)
    music.status()
    assert music.seek(42.25) is True
    assert calls[-1] == ["seek", "42.250"]
    music.status()  # cache was cleared by seek, so helper is called again
    assert len(calls) == 3
    for bad in (-1, float("nan"), float("inf"), "10", True):
        with pytest.raises(ValueError):
            music.seek(bad)


def test_seek_errors_map_to_typed_errors(monkeypatch):
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {"ok": False, "error": "not_music"})
    with pytest.raises(music.MusicSeekError) as error:
        music.seek(10)
    assert error.value.code == "not_music"

    def unavailable(args, timeout=None):
        raise music.MusicUnavailable()
    monkeypatch.setattr(music, "_run_helper", unavailable)
    with pytest.raises(music.MusicUnavailable):
        music.seek(10)


def _synthetic_bmp(width=140, height=140, top_down=False, red=255, green=128, blue=64):
    row_stride = ((width * 3 + 3) // 4) * 4
    pixels = bytearray(row_stride * height)
    for y in range(height):
        for x in range(width):
            # BMP stores BGR
            offset = y * row_stride + x * 3
            pixels[offset:offset + 3] = bytes([blue, green, red])
    header = bytearray(54)
    header[0:2] = b"BM"
    struct.pack_into("<I", header, 2, 54 + len(pixels))
    struct.pack_into("<I", header, 10, 54)
    struct.pack_into("<I", header, 14, 40)
    struct.pack_into("<ii", header, 18, width, -height if top_down else height)
    struct.pack_into("<HH", header, 26, 1, 24)
    struct.pack_into("<I", header, 30, 0)
    struct.pack_into("<I", header, 34, len(pixels))
    return bytes(header + pixels)


def test_bmp_to_rgb565_converts_top_down_and_bottom_up():
    expected_pixel = ((255 & 0xF8) << 8) | ((128 & 0xFC) << 3) | (64 >> 3)
    for top_down in (False, True):
        bmp = _synthetic_bmp(top_down=top_down)
        pixels = music._bmp_to_rgb565(bmp)
        assert pixels is not None and len(pixels) == music.ART_BYTES
        assert struct.unpack_from("<H", pixels, 0)[0] == expected_pixel
        assert struct.unpack_from("<H", pixels, (140 * 140 - 1) * 2)[0] == expected_pixel
    assert music._bmp_to_rgb565(b"not a bmp") is None
    assert music._bmp_to_rgb565(_synthetic_bmp(width=100, height=100)) is None


def test_artwork_fetches_converts_caches_and_rejects_mismatch(monkeypatch, tmp_path):
    calls = []
    expected_pixel = ((200 & 0xF8) << 8) | ((100 & 0xFC) << 3) | (50 >> 3)

    def helper(args, timeout=None):
        calls.append(args)
        out = args[args.index("--artwork-out") + 1]
        with open(out, "wb") as stream:
            stream.write(b"\xff\xd8fake-jpeg-data")
        return {"state": "playing", "playing": True, "duration": 100, "elapsed": 1,
                "artwork_mime": "image/jpeg", "artwork_digest": "abcdef0123456789"}

    def fake_run(cmd, **kwargs):
        if cmd[0] == "/usr/bin/sips":
            out = cmd[cmd.index("--out") + 1]
            with open(out, "wb") as stream:
                stream.write(_synthetic_bmp(red=200, green=100, blue=50))
            return type("Result", (), {"returncode": 0})()
        raise AssertionError("unexpected command")

    monkeypatch.setattr(music, "_run_helper", helper)
    monkeypatch.setattr(music.subprocess, "run", fake_run)
    first = music.artwork("abcdef0123456789")
    assert first is not None and len(first) == music.ART_BYTES
    assert struct.unpack_from("<H", first, 0)[0] == expected_pixel
    # Cached: no new helper call.
    second = music.artwork("abcdef0123456789")
    assert second == first and len(calls) == 1
    # Wrong id / malformed ids never invoke the helper or sips.
    assert music.artwork("0000000000000000") is None
    assert music.artwork("../bad") is None
    assert music.artwork(None) is None


def test_artwork_returns_none_on_missing_or_failed_conversion(monkeypatch):
    monkeypatch.setattr(music, "_run_helper", lambda args, timeout=None: {
        "state": "playing", "playback": True, "artwork_digest": None})
    assert music.artwork("abcdef0123456789") is None

    def helper(args, timeout=None):
        out = args[args.index("--artwork-out") + 1]
        with open(out, "wb") as stream:
            stream.write(b"\xff\xd8fake")
        return {"artwork_mime": "image/jpeg", "artwork_digest": "abcdef0123456789"}

    def failing_sips(cmd, **kwargs):
        return type("Result", (), {"returncode": 1})()

    monkeypatch.setattr(music, "_run_helper", helper)
    monkeypatch.setattr(music.subprocess, "run", failing_sips)
    assert music.artwork("abcdef0123456789") is None


def test_music_endpoints_status_artwork_and_seek(monkeypatch):
    monkeypatch.setattr(main, "ENABLE_MUSIC", True)

    def fake_status():
        return {"state": "playing", "playing": True, "title": "Fictional Song",
                "artist": "Fictional Artist", "duration": 120.0, "elapsed": 3.0,
                "can_seek": True, "artwork_id": "0123456789abcdef"}

    monkeypatch.setattr(music, "status", fake_status)
    monkeypatch.setattr(music, "artwork", lambda artwork_id: b"\x01\x02" * 100 if artwork_id == "0123456789abcdef" else None)

    def fake_seek(position):
        if position == 999:
            raise music.MusicSeekError("unsupported")
        if position == 998:
            raise music.MusicUnavailable()
        return True

    monkeypatch.setattr(music, "seek", fake_seek)
    with TestClient(main.app) as client:
        response = client.get("/v1/device/music")
        assert response.status_code == 200
        assert response.json()["title"] == "Fictional Song"
        art = client.get("/v1/device/music/artwork/0123456789abcdef")
        assert art.status_code == 200 and art.content == b"\x01\x02" * 100
        assert art.headers["content-type"] == "application/octet-stream"
        assert client.get("/v1/device/music/artwork/ffffffffffffffff").status_code == 404
        assert client.post("/v1/device/music/seek", json={"position": 12.5}).json() == {"ok": True, "position": 12.5}
        assert client.post("/v1/device/music/seek", json={"position": 999}).status_code == 409
        assert client.post("/v1/device/music/seek", json={"position": 998}).status_code == 503
        assert client.post("/v1/device/music/seek", json={"position": -1}).status_code == 422
        assert client.post("/v1/device/music/seek", json={"position": "abc"}).status_code == 422


def test_music_endpoints_disabled_by_default(monkeypatch):
    monkeypatch.setattr(main, "ENABLE_MUSIC", False)
    with TestClient(main.app) as client:
        assert client.get("/v1/device/music").json() == {"state": "unavailable"}
        assert client.get("/v1/device/music/artwork/0123456789abcdef").status_code == 404
        assert client.post("/v1/device/music/seek", json={"position": 1}).status_code == 503


def test_music_endpoints_require_lan_auth(monkeypatch):
    monkeypatch.setattr(main, "ENABLE_MUSIC", True)
    monkeypatch.setattr(main, "LAN_TOKEN", "x" * 64)
    monkeypatch.setattr(main, "LAN_NETWORK", "192.168.4.0/24")
    with TestClient(main.app) as client:
        assert client.get("/v1/device/music").status_code == 403
