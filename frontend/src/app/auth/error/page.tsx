const REASONS: Record<string, string> = {
  state_mismatch: "Your sign-in link expired or was opened twice.",
  expired: "Your sign-in took too long.",
  code_rejected: "The sign-in service rejected the request.",
  invalid_token: "The sign-in service returned an invalid token.",
  sso_error: "The sign-in service reported an error, or you don't have access to this app.",
  sso_unavailable: "The sign-in service could not be reached.",
};

export default async function AuthErrorPage({
  searchParams,
}: {
  searchParams: Promise<{ reason?: string }>;
}) {
  const { reason } = await searchParams;
  return (
    <main>
      <div className="card">
        <h2>We couldn&apos;t sign you in</h2>
        <p className="muted">{REASONS[reason ?? ""] ?? "Something went wrong while signing in."}</p>
        {/* A plain link: sign-in must be a normal navigation, and never retries on its own. */}
        <a className="button primary" href="/api/v1/auth/login?return_to=/">
          Try again
        </a>
      </div>
    </main>
  );
}
