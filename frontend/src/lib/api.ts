export type Me = { id: string; name: string | null; email: string | null; portal_origin: string };

export type VideoStatus = "none" | "pending" | "processing" | "completed" | "failed" | "expired";

export type MyVideo = {
  status: VideoStatus;
  video_url: string | null;
  photo_url: string | null;
  message: string;
  created_at: string | null;
  completed_at: string | null;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

/** 401 = no (or ended) session: restart the silent SSO sign-in inside the frame. */
function signIn(): never {
  const here = `${window.location.pathname}${window.location.search}`;
  window.location.assign(`/api/v1/auth/login?return_to=${encodeURIComponent(here)}`);
  throw new ApiError(401, "Signing in…");
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    credentials: "same-origin",
    cache: "no-store",
    ...init,
  });
  if (response.status === 401) signIn();
  if (!response.ok) {
    let detail = `Request failed (${response.status}).`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

export const api = {
  me: () => request<Me>("/me"),
  myVideo: () => request<MyVideo>("/intro/my-video"),
  staticIntro: () => request<{ url: string }>("/intro/static"),
  uploadPhoto: (file: File) => {
    const body = new FormData();
    body.append("photo", file);
    return request<MyVideo>("/intro/photo", { method: "POST", body });
  },
};

/** Tell the portal the app rendered (else it shows "not showing?" after 8 s). */
export function postToPortal(origin: string, message: Record<string, unknown>) {
  if (!origin || window.parent === window) return;
  try {
    window.parent.postMessage(message, new URL(origin).origin);
  } catch {
    /* bad origin: ignore */
  }
}
