"""``backend bench``: time video generation requests through the production pipeline.

Each run goes through the same steps, using the same code, as a real intro video:

1. **upload**: the local reference files go to MinIO (``ObjectStore.put_file``).
2. **presign**: SigV4 GET URLs on the public endpoint (``ObjectStore.presign``).
3. **submit**: ``build_payload`` plus ``OpenRouterVideoClient.submit``.
4. **generation**: from submit until ``status == "completed"``. The first poll comes
   ``VIDEO_POLL_INTERVAL_SECONDS`` after submit, and retries back off with
   ``min(interval * 2**attempts, 300)``, the same as ``worker.process``.
5. **download**: the clip read in full the way the user's browser gets it. When the
   completed job has ``urls``, that is ``public_video_url``: the pre-signed link the
   ``<video>`` element plays, fetched with no API key and following its redirect to
   storage (``delivery = "public"``). Without ``urls`` the app falls back to its
   ``/stream`` proxy, so the bench does what ``_fetch_clip`` does: ``video_url`` plus
   ``open_stream`` with the key (``delivery = "proxy"``).

What differs from production (benchmark only, production code is unchanged):

* Prompt, model, duration, resolution, aspect ratio and audio can be overridden per
  benchmark. They are applied to a copy of ``Settings``, so ``build_payload`` still
  builds the payload.
* Extra photos and every video go to OpenRouter's ``input_references``. The first
  photo stays ``frame_images[0]`` (``first_frame``), as in production. OpenRouter
  documents that ``frame_images`` wins when both are sent, so with
  ``first_frame: false`` every photo is sent as a reference instead.

Inputs come from ``--config`` (YAML or JSON) and/or flags. Flags win over the file,
and the file wins over ``.env``. Results are written to ``<output_file>.json`` and
``<output_file>.md``, and a summary is printed to the console.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import mimetypes
import statistics
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import anyio
import httpx

from app.config import Settings
from app.storage import ObjectStore, _segment
from app.video_client import (
    OpenRouterVideoClient,
    PermanentError,
    build_payload,
    completed_cost,
)

logger = logging.getLogger("app.bench")

STAGES = ("upload", "presign", "submit", "generation", "download")
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v", ".mkv"}
BACKOFF_CAP_SECONDS = 300  # worker.process


# --- configuration -----------------------------------------------------------------
@dataclass
class BenchConfig:
    photos: list[str] = field(default_factory=list)
    videos: list[str] = field(default_factory=list)
    prompt: str | None = None
    count: int = 1
    output_file: str = "bench-results/bench.json"
    model: str | None = None
    duration: int | None = None
    resolution: str | None = None
    aspect_ratio: str | None = None
    generate_audio: bool | None = None
    poll_interval: float | None = None
    max_wait: int | None = None
    first_frame: bool = True
    reupload_each_run: bool = False
    keep_clips: str | None = None
    env_file: str | None = None


_CONFIG_KEYS = {f for f in BenchConfig.__dataclass_fields__}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="backend bench",
        description="Time video generation through the video-intro pipeline.",
    )
    p.add_argument("--config", help="YAML or JSON file with the same keys as the flags")
    p.add_argument("--photo", dest="photos", action="append", help="local path or s3://key")
    p.add_argument("--video", dest="videos", action="append", help="local path or s3://key")
    p.add_argument("--prompt")
    p.add_argument("--prompt-file", help="read the prompt from this file")
    p.add_argument("--count", type=int)
    p.add_argument("--output-file", dest="output_file")
    p.add_argument("--model")
    p.add_argument("--duration", type=int)
    p.add_argument("--resolution")
    p.add_argument("--aspect-ratio", dest="aspect_ratio")
    p.add_argument("--audio", dest="generate_audio", action="store_true", default=None)
    p.add_argument("--no-audio", dest="generate_audio", action="store_false")
    p.add_argument("--poll-interval", dest="poll_interval", type=float)
    p.add_argument("--max-wait", dest="max_wait", type=int)
    p.add_argument(
        "--no-first-frame",
        dest="first_frame",
        action="store_false",
        default=None,
        help="send every photo as input_references instead of first_frame",
    )
    p.add_argument("--reupload-each-run", action="store_true", default=None)
    p.add_argument("--keep-clips", help="save each clip into this directory")
    p.add_argument("--env-file", help="env file instead of the project .env")
    return p


def _read_config_file(path: str) -> dict[str, Any]:
    text = Path(path).read_text(encoding="utf-8")
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - pyyaml ships with fastapi[standard]
            raise SystemExit("PyYAML is not installed; use a JSON config") from exc
        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise SystemExit(f"{path}: the config must be a mapping")
    data = {k.replace("-", "_"): v for k, v in data.items()}
    unknown = set(data) - _CONFIG_KEYS - {"prompt_file"}
    if unknown:
        raise SystemExit(f"{path}: unknown keys {sorted(unknown)}")
    base = Path(path).resolve().parent
    if "prompt_file" in data:
        data["prompt"] = (base / data.pop("prompt_file")).read_text(encoding="utf-8").strip()
    # Relative media paths are relative to the config file.
    for key in ("photos", "videos"):
        items = data.get(key) or []
        if isinstance(items, str):
            items = [items]
        data[key] = [i if i.startswith("s3://") else str(base / i) for i in items]
    return data


def parse_args(argv: list[str]) -> BenchConfig:
    args = _parser().parse_args(argv)
    merged: dict[str, Any] = _read_config_file(args.config) if args.config else {}
    flags = {k: v for k, v in vars(args).items() if v is not None and k in _CONFIG_KEYS}
    if args.prompt_file:
        flags["prompt"] = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    merged.update(flags)
    cfg = BenchConfig(**merged)
    if cfg.count < 1:
        raise SystemExit("count must be at least 1")
    if not cfg.photos and not cfg.videos:
        raise SystemExit("give at least one --photo or --video")
    if cfg.first_frame and not cfg.photos:
        cfg.first_frame = False
    return cfg


def bench_settings(cfg: BenchConfig, base: Settings | None = None) -> Settings:
    """The project settings (``.env``) with this benchmark's overrides on top."""

    if base is None:
        base = Settings(_env_file=cfg.env_file) if cfg.env_file else Settings()
    overrides = {
        "video_prompt": cfg.prompt,
        "video_model_name": cfg.model,
        "video_duration_seconds": cfg.duration,
        "video_resolution": cfg.resolution,
        "video_aspect_ratio": cfg.aspect_ratio,
        "video_generate_audio": cfg.generate_audio,
        "video_poll_interval_seconds": cfg.poll_interval,
        "video_max_wait_seconds": cfg.max_wait,
    }
    return base.model_copy(update={k: v for k, v in overrides.items() if v is not None})


# --- references --------------------------------------------------------------------
@dataclass
class Reference:
    kind: str  # "image" | "video"
    source: str  # local path or s3://key
    content_type: str | None = None
    suffix: str = ""
    size_bytes: int | None = None
    key: str | None = None  # object key once uploaded

    @property
    def local(self) -> bool:
        return not self.source.startswith("s3://")


def inspect_references(cfg: BenchConfig, settings: Settings) -> list[Reference]:
    """Check every input the way the upload endpoint would, before any money is spent."""

    from app.api import sniff_image  # same magic-byte rule as POST /intro/photo

    refs: list[Reference] = []
    for i, src in enumerate(cfg.photos):
        ref = Reference("image", src)
        if ref.local:
            data = Path(src).read_bytes()
            sniffed = sniff_image(data)
            if sniffed is None:
                raise SystemExit(f"{src}: not a JPEG, PNG or WebP image")
            ref.content_type, ref.suffix = sniffed
            ref.size_bytes = len(data)
            if i == 0 and cfg.first_frame and len(data) > settings.max_photo_bytes:
                raise SystemExit(f"{src}: larger than MAX_PHOTO_BYTES ({settings.max_photo_bytes})")
        else:
            ref.key = src.removeprefix("s3://")
        refs.append(ref)
    for src in cfg.videos:
        ref = Reference("video", src)
        if ref.local:
            path = Path(src)
            ref.suffix = path.suffix.lower()
            if ref.suffix not in VIDEO_SUFFIXES:
                raise SystemExit(f"{src}: expected one of {sorted(VIDEO_SUFFIXES)}")
            ref.content_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
            ref.size_bytes = path.stat().st_size
        else:
            ref.key = src.removeprefix("s3://")
        refs.append(ref)
    return refs


def reference_key(settings: Settings, bench_id: str, suffix: str) -> str:
    return (
        f"{_segment(settings.minio_root_prefix)}/bench/{_segment(bench_id)}/{uuid4().hex}{suffix}"
    )


async def upload_references(
    store: ObjectStore, settings: Settings, refs: list[Reference], bench_id: str
) -> list[Reference]:
    out = []
    for ref in refs:
        if not ref.local:
            out.append(ref)
            continue
        key = reference_key(settings, bench_id, ref.suffix)
        await store.put_file(ref.source, key=key, content_type=ref.content_type or "")
        out.append(
            Reference(ref.kind, ref.source, ref.content_type, ref.suffix, ref.size_bytes, key)
        )
    return out


def extend_payload(
    settings: Settings, urls: list[tuple[str, str]], *, first_frame: bool
) -> dict[str, Any]:
    """``build_payload`` (production) plus ``input_references`` for the rest.

    ``urls`` is ``[(kind, presigned_url), ...]`` in input order, with photos first.
    """

    if first_frame:
        kind, first = urls[0]
        assert kind == "image"
        payload = build_payload(settings, first)
        rest = urls[1:]
    else:
        payload = build_payload(settings, "")
        del payload["frame_images"]
        rest = urls
    refs = [
        {"type": "image_url", "image_url": {"url": url}}
        if kind == "image"
        else {"type": "video_url", "video_url": {"url": url}}
        for kind, url in rest
    ]
    if refs:
        payload["input_references"] = refs
    return payload


# --- one run -----------------------------------------------------------------------
@dataclass
class RunResult:
    run_index: int
    status: str = "pending"  # ok | failed | timeout
    error: str | None = None
    job_id: str | None = None
    started_at: str = ""
    stages: dict[str, float | None] = field(default_factory=lambda: dict.fromkeys(STAGES))
    total_s: float | None = None
    poll_count: int = 0
    retries: int = 0
    status_timeline: list[dict[str, Any]] = field(default_factory=list)
    cost: float | None = None
    clip_bytes: int | None = None
    clip_path: str | None = None
    delivery: str | None = None  # public (pre-signed urls[0]) | proxy (keyed unsigned URL)


Sleep = Callable[[float], Awaitable[None]]
Stream = tuple[httpx.AsyncClient, httpx.Response]
OpenPublic = Callable[[str, Settings], Awaitable[Stream]]


async def open_public(url: str, settings: Settings) -> Stream:
    """Fetch a pre-signed clip URL as the browser does: no API key, redirects followed."""

    timeout = httpx.Timeout(
        settings.video_read_timeout_seconds, connect=settings.video_connect_timeout_seconds
    )
    http = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
    try:
        return http, await http.send(http.build_request("GET", url), stream=True)
    except BaseException:
        await http.aclose()
        raise


class _Timeout(Exception):
    pass


async def _with_retries(
    what: Callable[[], Awaitable[Any]], settings: Settings, result: RunResult, sleep: Sleep
) -> Any:
    """Retry the way the worker does: anything but ``PermanentError`` is retried with
    ``min(interval * 2**attempts, 300)``, up to ``VIDEO_MAX_ATTEMPTS`` per job."""

    while True:
        try:
            return await what()
        except PermanentError:
            raise
        except Exception as exc:
            result.retries += 1
            if result.retries >= settings.video_max_attempts:
                raise
            backoff = min(
                settings.video_poll_interval_seconds * (2**result.retries), BACKOFF_CAP_SECONDS
            )
            logger.warning(
                "bench run %d: retry %d in %ss: %s", result.run_index, result.retries, backoff, exc
            )
            await sleep(backoff)


async def run_once(
    index: int,
    cfg: BenchConfig,
    settings: Settings,
    store: ObjectStore,
    refs: list[Reference],
    *,
    bench_id: str,
    client: OpenRouterVideoClient | None = None,
    sleep: Sleep | None = None,
    clock: Callable[[], float] = time.perf_counter,
    open_public_url: OpenPublic = open_public,
) -> RunResult:
    sleep = sleep or anyio.sleep
    result = RunResult(run_index=index, started_at=datetime.now(UTC).isoformat())
    client = client or OpenRouterVideoClient(settings)  # one per run: it caches polling_url
    t0 = clock()

    def stage(name: str, since: float) -> float:
        now = clock()
        result.stages[name] = round(now - since, 3)
        return now

    try:
        mark = t0
        if cfg.reupload_each_run:
            refs = await upload_references(store, settings, refs, bench_id)
            mark = stage("upload", mark)

        urls = [(r.kind, store.presign(r.key)) for r in refs if r.key]
        mark = stage("presign", mark)

        payload = extend_payload(settings, urls, first_frame=cfg.first_frame)
        result.job_id = await _with_retries(lambda: client.submit(payload), settings, result, sleep)
        mark = stage("submit", mark)
        submitted = mark

        last_status = None
        body: dict[str, Any] = {}
        while True:
            await sleep(settings.video_poll_interval_seconds)
            if clock() - submitted > settings.video_max_wait_seconds:
                raise _Timeout(f"not completed after {settings.video_max_wait_seconds}s")
            body = await _with_retries(lambda: client.poll(result.job_id), settings, result, sleep)
            result.poll_count += 1
            status = str(body.get("status") or "").lower()
            if status != last_status:
                result.status_timeline.append(
                    {"status": status, "at_s": round(clock() - submitted, 3)}
                )
                last_status = status
            if status == "completed":
                break
        mark = stage("generation", mark)

        result.cost = completed_cost(body)
        # The same choice as the API's my-video: the pre-signed URL when there is one.
        public_url = client.public_video_url(body)
        if public_url:
            result.delivery = "public"
            stream = await open_public_url(public_url, settings)
        else:
            result.delivery = "proxy"
            stream = await client.open_stream(client.video_url(result.job_id, body), None)
        result.clip_bytes, result.clip_path = await _read_clip(stream, cfg, result)
        stage("download", mark)
        result.status = "ok"
    except _Timeout as exc:
        result.status, result.error = "timeout", str(exc)
    except Exception as exc:
        result.status, result.error = "failed", f"{type(exc).__name__}: {exc}"
    result.total_s = round(clock() - t0, 3)
    return result


async def _read_clip(stream: Stream, cfg: BenchConfig, result: RunResult) -> tuple[int, str | None]:
    """Read the whole clip (optionally into ``keep_clips``); closes the stream."""

    http, upstream = stream
    path = None
    size = 0
    try:
        if upstream.status_code >= 400:
            raise PermanentError(f"clip download answered HTTP {upstream.status_code}")
        sink = None
        if cfg.keep_clips:
            Path(cfg.keep_clips).mkdir(parents=True, exist_ok=True)
            path = str(Path(cfg.keep_clips) / f"run{result.run_index:03d}-{result.job_id}.mp4")
            sink = await anyio.open_file(path, "wb")
        try:
            async for chunk in upstream.aiter_bytes():
                size += len(chunk)
                if sink:
                    await sink.write(chunk)
        finally:
            if sink:
                await sink.aclose()
    finally:
        await upstream.aclose()
        await http.aclose()
    return size, path


# --- reporting ---------------------------------------------------------------------
def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * pct / 100
    lo, hi = math.floor(rank), math.ceil(rank)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo), 3)


def describe(values: list[float]) -> dict[str, float | None]:
    if not values:
        return dict.fromkeys(("min", "mean", "p50", "p95", "max"))
    return {
        "min": round(min(values), 3),
        "mean": round(statistics.fmean(values), 3),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "max": round(max(values), 3),
    }


def summarize(runs: list[RunResult], upload_once_s: float | None) -> dict[str, Any]:
    ok = [r for r in runs if r.status == "ok"]
    stages = {}
    for name in STAGES:
        vals = [r.stages[name] for r in ok if r.stages.get(name) is not None]
        if name == "upload" and not vals and upload_once_s is not None:
            vals = [upload_once_s]
        stages[name] = describe(vals)
    costs = [r.cost for r in ok if r.cost is not None]
    return {
        "runs": len(runs),
        "ok": len(ok),
        "failed": sum(r.status == "failed" for r in runs),
        "timeout": sum(r.status == "timeout" for r in runs),
        "success_rate": round(len(ok) / len(runs), 3) if runs else None,
        "total_s": describe([r.total_s for r in ok if r.total_s is not None]),
        "stages_s": stages,
        "upload_once_s": upload_once_s,
        "cost_total": round(sum(costs), 4) if costs else None,
        "cost_mean": round(statistics.fmean(costs), 4) if costs else None,
        "delivery": {kind: sum(r.delivery == kind for r in ok) for kind in ("public", "proxy")},
    }


def _git_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            cwd=Path(__file__).resolve().parent,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def build_meta(
    cfg: BenchConfig, settings: Settings, refs: list[Reference], bench_id: str
) -> dict[str, Any]:
    prompt = settings.video_prompt
    return {
        "bench_id": bench_id,
        "created_at": datetime.now(UTC).isoformat(),
        "git_sha": _git_sha(),
        "model": settings.video_model_name,
        "prompt": prompt,
        "prompt_chars": len(prompt),
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16],
        "duration_s": settings.video_duration_seconds,
        "resolution": settings.video_resolution,
        "aspect_ratio": settings.video_aspect_ratio,
        "generate_audio": settings.video_generate_audio,
        "poll_interval_s": settings.video_poll_interval_seconds,
        "max_wait_s": settings.video_max_wait_seconds,
        "count": cfg.count,
        "first_frame": cfg.first_frame,
        "reupload_each_run": cfg.reupload_each_run,
        "references": [
            {
                "kind": r.kind,
                "source": r.source,
                "content_type": r.content_type,
                "bytes": r.size_bytes,
            }
            for r in refs
        ],
        "openrouter_host": urlparse(settings.openrouter_base_url).netloc,
    }


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def _table(headers: list[str], rows: list[list[Any]]) -> tuple[str, str]:
    """(plain text, markdown) renderings of one table."""

    cells = [[_fmt(c) for c in row] for row in rows]
    widths = [
        max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(headers)
    ]

    def line(r: list[str]) -> str:
        return "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True))

    text = "\n".join([line(headers), line(["-" * w for w in widths]), *map(line, cells)])
    md = "\n".join(
        [
            "| " + " | ".join(headers) + " |",
            "|" + "|".join("---" for _ in headers) + "|",
            *("| " + " | ".join(r) + " |" for r in cells),
        ]
    )
    return text, md


def _run_rows(runs: list[RunResult]) -> tuple[list[str], list[list[Any]]]:
    headers = ["run", "status", *STAGES, "total", "polls", "cost", "MB", "via", "job_id", "error"]
    rows = [
        [
            r.run_index,
            r.status,
            *(r.stages[s] for s in STAGES),
            r.total_s,
            r.poll_count,
            r.cost,
            round(r.clip_bytes / 1e6, 2) if r.clip_bytes else None,
            r.delivery,
            r.job_id,
            (r.error or "")[:80],
        ]
        for r in runs
    ]
    return headers, rows


def _summary_rows(summary: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    headers = ["stage (s)", "min", "mean", "p50", "p95", "max"]
    rows = [[name, *summary["stages_s"][name].values()] for name in STAGES]
    rows.append(["total", *summary["total_s"].values()])
    return headers, rows


def render_markdown(report: dict[str, Any], runs: list[RunResult]) -> str:
    meta, summary = report["meta"], report["summary"]
    _, runs_md = _table(*_run_rows(runs))
    _, sum_md = _table(*_summary_rows(summary))
    refs = "\n".join(
        f"- {r['kind']}: `{r['source']}` ({_fmt(r['bytes'])} bytes)" for r in meta["references"]
    )
    return f"""# Video generation benchmark `{meta["bench_id"]}`

- **Date:** {meta["created_at"]}  ·  **git:** `{meta["git_sha"]}`
- **Model:** `{meta["model"]}`  ·  {meta["duration_s"]}s · {meta["resolution"]} · \
{meta["aspect_ratio"]} · audio={meta["generate_audio"]}
- **Runs:** {summary["runs"]} (ok {summary["ok"]}, failed {summary["failed"]}, \
timeout {summary["timeout"]})  ·  **poll interval:** {meta["poll_interval_s"]}s
- **Cost:** total {_fmt(summary["cost_total"])}, mean {_fmt(summary["cost_mean"])}
- **Upload (once):** {_fmt(summary["upload_once_s"])}s
- **First frame:** {meta["first_frame"]}
- **Delivery:** {summary["delivery"]["public"]} pre-signed URL, \
{summary["delivery"]["proxy"]} keyed proxy fallback

## References
{refs}

## Prompt ({meta["prompt_chars"]} chars, sha256 `{meta["prompt_sha256"]}`)
```text
{meta["prompt"]}
```

## Summary (successful runs)
{sum_md}

## Runs
{runs_md}

Generation time is measured by polling, so it can be up to one poll interval \
({meta["poll_interval_s"]}s) longer than the provider's actual render time. \
Download is the clip as the browser gets it: the pre-signed URL (`public`) when \
OpenRouter returned one, else the keyed URL the API's `/stream` fallback uses (`proxy`).
"""


def write_reports(
    output_file: str, report: dict[str, Any], runs: list[RunResult]
) -> tuple[Path, Path]:
    json_path = Path(output_file)
    if json_path.suffix.lower() != ".json":
        json_path = json_path.with_suffix(".json")
    md_path = json_path.with_suffix(".md")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md_path.write_text(render_markdown(report, runs), encoding="utf-8")
    return json_path, md_path


def build_report(
    meta: dict[str, Any], runs: list[RunResult], upload_once_s: float | None
) -> dict[str, Any]:
    return {
        "meta": meta,
        "summary": summarize(runs, upload_once_s),
        "runs": [asdict(r) for r in runs],
    }


# --- entry point -------------------------------------------------------------------
async def run_bench(
    cfg: BenchConfig, settings: Settings, store: ObjectStore | None = None
) -> dict[str, Any]:
    store = store or ObjectStore(settings)
    if not settings.openrouter_api_key:
        raise SystemExit("OPENROUTER_API_KEY is missing from .env")
    missing = store.missing(public=True)
    if missing:
        raise SystemExit(f"object storage is not configured; missing {missing}")

    bench_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6]
    refs = inspect_references(cfg, settings)
    meta = build_meta(cfg, settings, refs, bench_id)
    print(
        f"bench {bench_id}: model={settings.video_model_name} runs={cfg.count} "
        f"refs={len(refs)} poll={settings.video_poll_interval_seconds}s"
    )

    upload_once_s = None
    if not cfg.reupload_each_run:
        t = time.perf_counter()
        refs = await upload_references(store, settings, refs, bench_id)
        upload_once_s = round(time.perf_counter() - t, 3)
        print(f"uploaded {sum(r.local for r in refs)} file(s) in {upload_once_s}s")

    runs: list[RunResult] = []
    for i in range(1, cfg.count + 1):
        r = await run_once(i, cfg, settings, store, refs, bench_id=bench_id)
        runs.append(r)
        stages = " ".join(f"{s}={_fmt(r.stages[s])}" for s in STAGES)
        print(
            f"[{i}/{cfg.count}] {r.status} total={_fmt(r.total_s)}s {stages} "
            f"via={r.delivery} job={r.job_id}" + (f" error={r.error}" if r.error else "")
        )
        # Partial results survive an interrupted benchmark.
        write_reports(cfg.output_file, build_report(meta, runs, upload_once_s), runs)

    report = build_report(meta, runs, upload_once_s)
    json_path, md_path = write_reports(cfg.output_file, report, runs)
    text, _ = _table(*_summary_rows(report["summary"]))
    s = report["summary"]
    print(f"\nsummary: {s['ok']}/{s['runs']} ok, cost total={_fmt(s['cost_total'])}\n{text}")
    print(f"\nwrote {json_path} and {md_path}")
    return report


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    cfg = parse_args(sys.argv[2:] if argv is None else argv)
    settings = bench_settings(cfg)
    anyio.run(run_bench, cfg, settings)
