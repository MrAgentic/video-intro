import type { NextConfig } from "next";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

// The repo-root .env is the single source of configuration; Next only reads its
// own folder, so pick the two values it needs from there (process env wins).
function rootEnv(name: string): string | undefined {
  if (process.env[name]) return process.env[name];
  const file = resolve(process.cwd(), "..", ".env");
  if (!existsSync(file)) return undefined;
  for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
    const match = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
    if (match && match[1] === name) return match[2]!.replace(/^["']|["']$/g, "");
  }
  return undefined;
}

const BACKEND_URL =
  rootEnv("BACKEND_URL") ?? `http://127.0.0.1:${rootEnv("API_PORT") ?? "8008"}`;
// Only the SSO portal may frame this app (it runs inside the superapp's iframe).
const ssoUrl = rootEnv("SSO_URL");
const SSO_ORIGIN = ssoUrl ? new URL(ssoUrl).origin : "";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: "standalone",
  // Inlined into the browser bundle at build time (restart `next dev` / rebuild to change).
  env: {
    INTRO_UNLOCK_BEFORE_END_S: rootEnv("INTRO_UNLOCK_BEFORE_END_S") || "10",
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          {
            key: "Content-Security-Policy",
            value: `frame-ancestors 'self'${SSO_ORIGIN ? ` ${SSO_ORIGIN}` : ""}`,
          },
        ],
      },
    ];
  },
  // Same-origin API: the browser only talks to Next, which proxies to FastAPI, so
  // the session cookie is first-party inside the portal's iframe.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
};

export default nextConfig;
