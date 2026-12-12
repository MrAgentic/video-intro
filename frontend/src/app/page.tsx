"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, postToPortal, type Me, type MyVideo } from "@/lib/api";

type Step = 1 | 2 | 3;

const STEPS: { n: Step; label: string }[] = [
  { n: 1, label: "1. Your photo" },
  { n: 2, label: "2. Welcome" },
  { n: 3, label: "3. Your video" },
];

/** Seconds before the end of the welcome intro when "Next" becomes clickable (from .env). */
const INTRO_UNLOCK_BEFORE_END_S = (() => {
  const n = Number(process.env.INTRO_UNLOCK_BEFORE_END_S);
  return Number.isFinite(n) && n >= 0 ? n : 10;
})();

const MAX_BYTES = 10 * 1024 * 1024;
const ACCEPT = ["image/jpeg", "image/png", "image/webp"];

export default function OnboardingPage() {
  const [me, setMe] = useState<Me | null>(null);
  const [step, setStep] = useState<Step>(1);
  const [hasVideoRequest, setHasVideoRequest] = useState(false);
  const [bootError, setBootError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [profile, video] = await Promise.all([api.me(), api.myVideo()]);
        if (cancelled) return;
        setMe(profile);
        setHasVideoRequest(video.status !== "none");
        postToPortal(profile.portal_origin, { type: "wise:ready" });
        postToPortal(profile.portal_origin, { type: "wise:title", title: "Welcome intro" });
      } catch (error) {
        if (!cancelled && !(error instanceof ApiError && error.status === 401)) {
          setBootError(error instanceof Error ? error.message : "Something went wrong.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (bootError) {
    return (
      <main>
        <div className="card">
          <h2>We could not load your onboarding</h2>
          <p className="muted">{bootError}</p>
          <button className="primary" onClick={() => window.location.reload()}>
            Try again
          </button>
        </div>
      </main>
    );
  }

  if (!me) {
    return (
      <main>
        <div className="status" role="status">
          <div className="spinner" aria-hidden />
          <span className="muted">Loading…</span>
        </div>
      </main>
    );
  }

  return (
    <main>
      <h1>Welcome{me.name ? `, ${me.name.split(" ")[0]}` : ""}!</h1>
      <p className="muted">Let&apos;s make a personal intro video, just for you.</p>

      <ol className="steps" aria-label="Progress">
        {STEPS.map((s) => (
          <li
            key={s.n}
            className={s.n === step ? "active" : s.n < step ? "done" : ""}
            aria-current={s.n === step ? "step" : undefined}
          >
            {s.label}
          </li>
        ))}
      </ol>

      {step === 1 && (
        <PhotoStep
          canSkip={hasVideoRequest}
          onUploaded={() => {
            setHasVideoRequest(true);
            setStep(2);
          }}
          onSkip={() => setStep(3)}
        />
      )}
      {step === 2 && <IntroStep onNext={() => setStep(3)} />}
      {step === 3 && <MyVideoStep onRestart={() => setStep(1)} onBack={() => setStep(2)} />}
    </main>
  );
}

/* ---------------------------------------------------------------- step 1 */

function PhotoStep({
  canSkip,
  onUploaded,
  onSkip,
}: {
  canSkip: boolean;
  onUploaded: () => void;
  onSkip: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => () => void (preview && URL.revokeObjectURL(preview)), [preview]);

  const choose = (candidate: File | undefined) => {
    setError(null);
    if (!candidate) return;
    if (!ACCEPT.includes(candidate.type)) {
      setError("Please choose a JPEG, PNG or WebP photo.");
      return;
    }
    if (candidate.size > MAX_BYTES) {
      setError("The photo must be 10 MB or smaller.");
      return;
    }
    setFile(candidate);
    setPreview(URL.createObjectURL(candidate));
  };

  const upload = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      await api.uploadPhoto(file);
      onUploaded();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed, please retry.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card" aria-labelledby="photo-title">
      <h2 id="photo-title">Upload your photo</h2>
      <p className="muted">
        A clear, front-facing photo of just you works best: good light, face fully visible.
      </p>

      <label
        className={`dropzone${over ? " over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          choose(e.dataTransfer.files[0]);
        }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {preview ? <img src={preview} alt="Your selected photo" /> : null}
        <span>{preview ? "Choose a different photo" : "Click to choose a photo, or drop it here"}</span>
        <span className="muted" style={{ fontSize: "0.85rem" }}>
          JPEG, PNG or WebP · up to 10 MB
        </span>
        <input
          ref={input}
          className="sr-only"
          type="file"
          accept={ACCEPT.join(",")}
          onChange={(e) => choose(e.target.files?.[0])}
        />
      </label>

      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}

      <div className="actions">
        {canSkip && (
          <button onClick={onSkip} disabled={busy}>
            Skip to my video
          </button>
        )}
        <button className="primary" onClick={upload} disabled={!file || busy}>
          {busy ? "Uploading…" : "Upload & continue"}
        </button>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- step 2 */

function IntroStep({ onNext }: { onNext: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [canProceed, setCanProceed] = useState(false);

  const checkUnlock = (v: HTMLVideoElement) => {
    if (Number.isFinite(v.duration) && v.duration - v.currentTime <= INTRO_UNLOCK_BEFORE_END_S) {
      setCanProceed(true);
    }
  };

  useEffect(() => {
    api
      .staticIntro()
      .then((r) => setUrl(r.url))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the intro."));
  }, []);

  return (
    <section className="card" aria-labelledby="intro-title">
      <h2 id="intro-title">Welcome aboard</h2>
      <p className="muted">
        Your personal video is being created in the background. Enjoy this short intro meanwhile.
      </p>
      {url ? (
        <video
          src={url}
          controls
          autoPlay
          playsInline
          preload="auto"
          onLoadedMetadata={(e) => checkUnlock(e.currentTarget)}
          onTimeUpdate={(e) => checkUnlock(e.currentTarget)}
          onEnded={onNext}
          onError={() => setCanProceed(true)}
        />
      ) : error ? (
        <div className="notice error" role="alert">
          {error}
        </div>
      ) : (
        <div className="status" role="status">
          <div className="spinner" aria-hidden />
          <span className="muted">Loading the intro…</span>
        </div>
      )}
      <div className="actions">
        <button className="primary" onClick={onNext} disabled={!canProceed && !error}>
          Next: my video
        </button>
      </div>
    </section>
  );
}

/* ---------------------------------------------------------------- step 3 */

const AUTO_REFRESH_MS = 30_000;

function MyVideoStep({ onRestart, onBack }: { onRestart: () => void; onBack: () => void }) {
  const [video, setVideo] = useState<MyVideo | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  const load = useCallback(async () => {
    setChecking(true);
    setError(null);
    try {
      setVideo(await api.myVideo());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not check your video.");
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const inProgress = video?.status === "pending" || video?.status === "processing";
  useEffect(() => {
    if (!inProgress) return;
    const timer = window.setInterval(() => void load(), AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [inProgress, load]);

  return (
    <section className="card" aria-labelledby="mine-title">
      <h2 id="mine-title">Your personal intro</h2>

      {!video && !error && (
        <div className="status" role="status">
          <div className="spinner" aria-hidden />
          <span className="muted">Checking your video…</span>
        </div>
      )}

      {error && (
        <div className="notice error" role="alert">
          {error}
        </div>
      )}

      {video?.status === "completed" && video.video_url && (
        <>
          <p>{video.message}</p>
          <video
            src={video.video_url}
            controls
            autoPlay
            playsInline
            preload="auto"
            onError={() => {
              // The provider's link may have expired: re-check once per URL, so the
              // status switches to "expired" instead of a dead player.
              if (failedUrl === video.video_url) return;
              setFailedUrl(video.video_url);
              void load();
            }}
          />
        </>
      )}

      {inProgress && (
        <>
          <div className="status" role="status">
            <div className="spinner" aria-hidden />
            <span>{video?.message}</span>
          </div>
          <div className="notice">
            <strong>Tip:</strong> generation usually takes a few minutes. You can leave this page
            and come back later. Your video will be waiting for you here.
          </div>
        </>
      )}

      {(video?.status === "failed" || video?.status === "none") && (
        <div className={`notice${video.status === "failed" ? " error" : ""}`}>{video.message}</div>
      )}

      <div className="actions">
        <button onClick={onBack}>Back</button>
        {inProgress && (
          <button className="primary" onClick={() => void load()} disabled={checking}>
            {checking ? "Checking…" : "Check again"}
          </button>
        )}
        {(video?.status === "failed" || video?.status === "none" || video?.status === "completed") && (
          <button className={video.status === "completed" ? "" : "primary"} onClick={onRestart}>
            {video.status === "completed" ? "Make a new one" : "Upload a photo"}
          </button>
        )}
      </div>
    </section>
  );
}
