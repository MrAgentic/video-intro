import { NextResponse, type NextRequest } from "next/server";

/**
 * Cheap gate: no session cookie at all means "no session yet", so go to
 * /auth/login right away. With SSO off (the default) the backend answers with an
 * anonymous session at once; with SSO on it runs the silent sign-in inside the
 * portal's iframe. The backend stays the real check.
 */
const SESSION_COOKIE = "vi_session";

export function middleware(request: NextRequest) {
  if (request.cookies.has(SESSION_COOKIE)) return NextResponse.next();
  const { pathname, search } = request.nextUrl;
  const login = request.nextUrl.clone();
  login.pathname = "/api/v1/auth/login";
  login.search = `?return_to=${encodeURIComponent(`${pathname}${search}`)}`;
  return NextResponse.redirect(login);
}

export const config = {
  matcher: ["/((?!api/|_next/|auth/|signed-out|favicon\\.ico|.*\\.[a-zA-Z0-9]+$).*)"],
};
