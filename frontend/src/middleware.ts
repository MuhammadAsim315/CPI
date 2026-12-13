import { NextRequest, NextResponse } from "next/server";

const SESSION_COOKIE = "cpi_session";
const PROTECTED = ["/admin", "/library"];
const AUTH_PAGES = ["/login", "/signup"];

/**
 * Fast routing guard only (cookie presence). Real authorisation happens on the
 * server: the portal layout validates the session with the backend, admin
 * pages check is_admin, and the backend enforces every permission again.
 */
export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const hasSession = Boolean(req.cookies.get(SESSION_COOKIE)?.value);

  if (PROTECTED.some((p) => pathname === p || pathname.startsWith(`${p}/`)) && !hasSession) {
    const url = new URL("/login", req.url);
    url.searchParams.set("next", pathname);
    return NextResponse.redirect(url);
  }
  if (AUTH_PAGES.includes(pathname) && hasSession) {
    return NextResponse.redirect(new URL("/library", req.url));
  }
  return NextResponse.next();
}

export const config = { matcher: ["/admin/:path*", "/library/:path*", "/login", "/signup"] };
