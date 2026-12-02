import { NextResponse, type NextRequest } from "next/server";

/**
 * Cheap gate: no session cookie at all means "not signed in", so start the SSO
 * sign-in right away (a normal navigation inside the iframe -- silent, because the
 * user is already signed in to the portal). The backend stays the real check.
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
