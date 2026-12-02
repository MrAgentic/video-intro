from app.api import sniff_image
from app.auth import safe_path
from app.config import Settings
from app.storage import photo_key
from app.video_client import build_payload, completed_cost


def test_sniff_image():
    assert sniff_image(b"\xff\xd8\xff\xe0rest") == ("image/jpeg", ".jpg")
    assert sniff_image(b"\x89PNG\r\n\x1a\nxxxx") == ("image/png", ".png")
    assert sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == ("image/webp", ".webp")
    assert sniff_image(b"GIF89a") is None
    assert sniff_image(b"<svg>") is None


def test_safe_path():
    assert safe_path("/x?y=1") == "/x?y=1"
    for bad in ["https://evil.test", "//evil.test", "/\\evil.test", "", None, "x"]:
        assert safe_path(bad) == "/"


def test_keys():
    assert photo_key("video-intro", "u1", ".jpg").startswith("video-intro/users/u1/photos/")
    assert photo_key("video-intro", "u/../1", ".png").startswith("video-intro/users/u-..-1/photos/")


def test_payload():
    s = Settings(_env_file=None, video_model_name="alibaba/wan-3.0-prime")
    p = build_payload(s, "https://s3/x.jpg?sig")
    assert p["model"] == "alibaba/wan-3.0-prime"
    assert p["frame_images"][0] == {
        "type": "image_url",
        "image_url": {"url": "https://s3/x.jpg?sig"},
        "frame_type": "first_frame",
    }
    assert completed_cost({"usage": {"cost": 0.5}}) == 0.5
    assert completed_cost({"usage": {"cost": True}}) is None


def test_issuer_trailing_slash():
    s = Settings(_env_file=None, sso_url="https://sso.example.com/", sso_app_slug="intro")
    assert s.issuer == "https://sso.example.com/application/o/intro/"


def test_parse_range():
    from app.video_cache import parse_range

    assert parse_range(None, 100) is None
    assert parse_range("bytes=0-", 100) == (0, 99)
    assert parse_range("bytes=10-19", 100) == (10, 19)
    assert parse_range("bytes=90-500", 100) == (90, 99)
    assert parse_range("bytes=-10", 100) == (90, 99)
    assert parse_range("bytes=100-", 100) is False
    assert parse_range("bytes=0-1,5-6", 100) is None


async def test_clip_cache_fetches_once():
    import asyncio

    from app.video_cache import ClipCache

    cache, calls = ClipCache(), []

    async def fetch():
        calls.append(1)
        await asyncio.sleep(0.01)
        return b"clip"

    results = await asyncio.gather(*(cache.get_or_fetch("v", fetch) for _ in range(5)))
    assert results == [b"clip"] * 5 and len(calls) == 1
