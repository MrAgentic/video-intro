from app.api import sniff_image
from app.auth import safe_path
from app.config import Settings
from app.storage import photo_key
from app.video_client import OpenRouterVideoClient, build_payload, completed_cost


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


def test_public_video_url():
    c = OpenRouterVideoClient(Settings(_env_file=None))
    absolute = "https://openrouter.ai/api/v1/videos/media/tok"
    assert c.public_video_url({"urls": [absolute]}) == absolute
    assert c.public_video_url({"urls": ["/api/v1/videos/media/tok"]}) == absolute
    assert c.public_video_url({"urls": ["https://evil.test/x.mp4"]}) is None
    for body in ({}, {"urls": []}, {"urls": [" "]}, {"urls": [1]}, {"urls": "x"}):
        assert c.public_video_url(body) is None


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


class _FakeDb:
    def __init__(self, session=None):
        self.added, self.committed, self._session = [], False, session

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        pass

    async def commit(self):
        self.committed = True

    async def get(self, _model, _key):
        return self._session


def _request(cookies=None):
    from starlette.requests import Request

    cookie = "; ".join(f"{k}={v}" for k, v in (cookies or {}).items())
    headers = [(b"cookie", cookie.encode())] if cookie else []
    return Request({"type": "http", "headers": headers})


async def test_login_without_sso_creates_anonymous_session(monkeypatch):
    from app import auth
    from app.db import Session, User

    s = Settings(_env_file=None, sso_enabled=False)
    monkeypatch.setattr(auth, "get_settings", lambda: s)
    db = _FakeDb()
    response = await auth.login(_request(), return_to="/x?y=1", db=db)

    assert response.status_code == 302 and response.headers["location"] == "/x?y=1"
    user, session = db.added
    assert isinstance(user, User) and user.sso_sub.startswith("anon:")
    assert isinstance(session, Session) and session.user_id == user.id
    assert session.token_expires_at == session.expires_at  # never refreshed
    assert db.committed
    assert f"{s.session_cookie_name}={session.id}" in response.headers["set-cookie"]


async def test_login_without_sso_keeps_live_session(monkeypatch):
    from datetime import timedelta

    from app import auth
    from app.db import Session, utcnow

    s = Settings(_env_file=None, sso_enabled=False)
    monkeypatch.setattr(auth, "get_settings", lambda: s)
    db = _FakeDb(Session(id="abc", expires_at=utcnow() + timedelta(days=1)))
    response = await auth.login(_request({s.session_cookie_name: "abc"}), return_to="//evil", db=db)

    assert response.headers["location"] == "/" and not db.added
    assert "set-cookie" not in response.headers
