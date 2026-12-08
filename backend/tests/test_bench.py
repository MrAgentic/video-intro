import json

import pytest

from app import bench
from app.config import Settings
from app.video_client import PermanentError, RetryableError

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 64


def _settings(**kw) -> Settings:
    base = {
        "_env_file": None,
        "openrouter_api_key": "sk-test",
        "minio_endpoint_url": "https://s3.test",
        "minio_bucket": "b",
        "minio_access_key": "a",
        "minio_secret": "s",
        "video_poll_interval_seconds": 10,
        "video_max_wait_seconds": 600,
    }
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def media(tmp_path):
    photo = tmp_path / "p.jpg"
    photo.write_bytes(JPEG)
    photo2 = tmp_path / "p2.jpg"
    photo2.write_bytes(JPEG)
    video = tmp_path / "ref.mp4"
    video.write_bytes(b"\x00" * 100)
    return photo, photo2, video


def test_parse_args_flags_override_config(tmp_path, media):
    photo, _, video = media
    cfg_file = tmp_path / "b.yaml"
    cfg_file.write_text(
        "photos: [p.jpg]\nvideos: [ref.mp4]\ncount: 5\nmodel: m/config\nprompt: from file\n"
    )
    cfg = bench.parse_args(["--config", str(cfg_file), "--count", "2", "--no-audio"])
    assert cfg.count == 2
    assert cfg.model == "m/config"
    assert cfg.prompt == "from file"
    assert cfg.generate_audio is False
    assert cfg.photos == [str(photo)]
    assert cfg.videos == [str(video)]


def test_parse_args_validation(tmp_path):
    with pytest.raises(SystemExit):
        bench.parse_args(["--count", "1"])  # no media
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"photos": ["x.jpg"], "nope": 1}))
    with pytest.raises(SystemExit):
        bench.parse_args(["--config", str(bad)])
    # Only videos: there is no first frame.
    assert bench.parse_args(["--video", "s3://k.mp4"]).first_frame is False


def test_bench_settings_overrides_only_given_values():
    base = _settings(video_model_name="env/model", video_resolution="720p")
    cfg = bench.BenchConfig(photos=["x"], model="cli/model", prompt="hi")
    s = bench.bench_settings(cfg, base)
    assert s.video_model_name == "cli/model"
    assert s.video_prompt == "hi"
    assert s.video_resolution == "720p"


def test_extend_payload_keeps_production_first_frame():
    s = _settings()
    urls = [("image", "https://u/1"), ("image", "https://u/2"), ("video", "https://u/v")]
    p = bench.extend_payload(s, urls, first_frame=True)
    assert p["frame_images"] == [
        {"type": "image_url", "image_url": {"url": "https://u/1"}, "frame_type": "first_frame"}
    ]
    assert p["input_references"] == [
        {"type": "image_url", "image_url": {"url": "https://u/2"}},
        {"type": "video_url", "video_url": {"url": "https://u/v"}},
    ]
    p = bench.extend_payload(s, urls[:1], first_frame=True)
    assert "input_references" not in p
    p = bench.extend_payload(s, urls, first_frame=False)
    assert "frame_images" not in p and len(p["input_references"]) == 3


def test_inspect_references_rejects_bad_files(tmp_path, media):
    photo, _, video = media
    s = _settings()
    refs = bench.inspect_references(bench.BenchConfig(photos=[str(photo)], videos=[str(video)]), s)
    assert [(r.kind, r.content_type, r.suffix) for r in refs] == [
        ("image", "image/jpeg", ".jpg"),
        ("video", "video/mp4", ".mp4"),
    ]
    gif = tmp_path / "x.gif"
    gif.write_bytes(b"GIF89a")
    with pytest.raises(SystemExit):
        bench.inspect_references(bench.BenchConfig(photos=[str(gif)]), s)


def test_percentiles_and_describe():
    assert bench.percentile([1, 2, 3, 4], 50) == 2.5
    assert bench.percentile([10], 95) == 10
    assert bench.percentile([], 50) is None
    d = bench.describe([1.0, 2.0, 3.0, 4.0, 100.0])
    assert d["min"] == 1.0 and d["max"] == 100.0 and d["p50"] == 3.0 and d["mean"] == 22.0


# --- full run against fakes -----------------------------------------------------------
class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    async def sleep(self, seconds):
        self.t += seconds


class FakeStore:
    def __init__(self):
        self.uploaded = []

    def missing(self, *, public=False):
        return []

    async def put_file(self, path, *, key, content_type):
        self.uploaded.append((path, key, content_type))
        return key

    def presign(self, key):
        return f"https://s3.test/{key}?X-Amz-Signature=secret"


class FakeResponse:
    status_code = 200

    async def aiter_bytes(self):
        yield b"a" * 10
        yield b"b" * 5

    async def aclose(self):
        pass


class FakeHttp:
    async def aclose(self):
        pass


class FakeClient:
    def __init__(self, statuses, submit_errors=(), public_url=None):
        self.statuses = list(statuses)
        self.submit_errors = list(submit_errors)
        self.payloads = []
        self.public_url = public_url
        self.streamed = []

    async def submit(self, payload):
        if self.submit_errors:
            raise self.submit_errors.pop(0)
        self.payloads.append(payload)
        return "job-1"

    async def poll(self, job_id):
        status = self.statuses.pop(0)
        if isinstance(status, Exception):
            raise status
        body = {"status": status}
        if status == "completed":
            body["usage"] = {"cost": 0.25}
        return body

    def video_url(self, job_id, completed):
        return f"https://openrouter.test/videos/{job_id}/content"

    def public_video_url(self, completed):
        return self.public_url

    async def open_stream(self, url, range_header):
        self.streamed.append(url)
        return FakeHttp(), FakeResponse()


async def _no_public(url, settings):
    raise AssertionError("the pre-signed URL must not be fetched without urls")


async def _run(client, cfg=None, settings=None, clock=None, open_public_url=_no_public):
    clock = clock or FakeClock()
    settings = settings or _settings()
    cfg = cfg or bench.BenchConfig(photos=["s3://k/p.jpg"], videos=["s3://k/v.mp4"])
    refs = bench.inspect_references(cfg, settings)
    return await bench.run_once(
        1,
        cfg,
        settings,
        FakeStore(),
        refs,
        bench_id="b",
        client=client,
        sleep=clock.sleep,
        clock=clock,
        open_public_url=open_public_url,
    )


async def test_run_once_times_every_stage():
    client = FakeClient(["queued", "in_progress", "in_progress", "completed"])
    r = await _run(client)
    assert r.status == "ok", r.error
    assert r.job_id == "job-1"
    assert r.poll_count == 4
    assert r.stages["generation"] == 40.0  # 4 polls x 10 s interval
    assert r.stages["upload"] is None  # uploaded once, outside the run
    assert [e["status"] for e in r.status_timeline] == ["queued", "in_progress", "completed"]
    assert r.cost == 0.25 and r.clip_bytes == 15
    # No urls in the completed body: the keyed proxy fallback, like the API's /stream.
    assert r.delivery == "proxy"
    assert client.streamed == ["https://openrouter.test/videos/job-1/content"]
    p = client.payloads[0]
    assert p["frame_images"][0]["image_url"]["url"].startswith("https://s3.test/k/p.jpg")
    assert p["input_references"][0]["type"] == "video_url"


async def test_run_once_downloads_the_presigned_url_like_the_browser():
    public = "https://openrouter.test/api/v1/videos/media/tok"
    client = FakeClient(["completed"], public_url=public)
    opened = []

    async def open_public_url(url, settings):
        opened.append(url)
        return FakeHttp(), FakeResponse()

    r = await _run(client, open_public_url=open_public_url)
    assert r.status == "ok", r.error
    assert r.delivery == "public" and r.clip_bytes == 15
    assert opened == [public]
    assert client.streamed == []  # the API key is never used for the download


async def test_run_once_retries_like_the_worker():
    client = FakeClient(
        [RetryableError("busy"), "completed"], submit_errors=[RetryableError("429")]
    )
    r = await _run(client)
    assert r.status == "ok", r.error
    assert r.retries == 2
    # submit backoff 10*2**1=20, then poll: 10 interval + 10*2**2=40 backoff
    assert r.stages["submit"] == 20.0
    assert r.stages["generation"] == 50.0


async def test_run_once_records_failures_and_timeouts():
    r = await _run(FakeClient([PermanentError("moderation")]))
    assert r.status == "failed" and "moderation" in r.error and r.total_s is not None

    r = await _run(FakeClient(["queued"] * 100), settings=_settings(video_max_wait_seconds=25))
    assert r.status == "timeout"


async def test_run_bench_writes_reports(tmp_path, media, monkeypatch):
    photo, _, _ = media
    out = tmp_path / "out" / "res.json"
    cfg = bench.BenchConfig(photos=[str(photo)], count=2, output_file=str(out))
    clock = FakeClock()
    monkeypatch.setattr(bench, "OpenRouterVideoClient", lambda s: FakeClient(["completed"]))
    monkeypatch.setattr(bench.anyio, "sleep", clock.sleep)
    store = FakeStore()
    report = await bench.run_bench(cfg, _settings(), store)

    assert len(store.uploaded) == 1  # shared across runs
    assert report["summary"]["ok"] == 2
    assert report["summary"]["cost_total"] == 0.5
    data = json.loads(out.read_text())
    assert data["meta"]["count"] == 2 and len(data["runs"]) == 2
    text = out.read_text() + out.with_suffix(".md").read_text()
    assert "X-Amz-Signature" not in text and "sk-test" not in text
    assert "## Summary" in out.with_suffix(".md").read_text()
