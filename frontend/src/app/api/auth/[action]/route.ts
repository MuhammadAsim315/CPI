import { NextRequest, NextResponse } from "next/server";

import { sameOrigin } from "@/lib/csrf";
import { API_PREFIX, BACKEND_URL, SESSION_COOKIE, cookieOptions, gatewayHeaders, getToken } from "@/lib/server";
import type { TokenOut } from "@/lib/types";

const TOKEN_ACTIONS = new Set(["login", "signup", "signup-organization"]);

/**
 * POST /api/auth/{login|signup|signup-organization|logout}
 * Calls the backend and keeps the JWT in an httpOnly cookie. The token itself
 * is NEVER returned to browser JavaScript - only the user profile is.
 */
export async function POST(req: NextRequest, ctx: { params: Promise<{ action: string }> }) {
  const { action } = await ctx.params;
  if (!sameOrigin(req)) {
    return NextResponse.json({ error: { code: "bad_origin", message: "Cross-site request rejected" } }, { status: 403 });
  }

  if (action === "logout") {
    const token = await getToken();
    if (token) {
      // Revoke server-side too, so a copied token is useless after logout.
      await fetch(`${BACKEND_URL}${API_PREFIX}/auth/logout`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, ...gatewayHeaders(req) },
      }).catch(() => undefined);
    }
    const res = NextResponse.json({ ok: true });
    res.cookies.set(SESSION_COOKIE, "", { ...cookieOptions(0) });
    return res;
  }

  if (!TOKEN_ACTIONS.has(action)) {
    return NextResponse.json({ error: { code: "not_found", message: "Unknown action" } }, { status: 404 });
  }

  let backend: Response;
  try {
    backend = await fetch(`${BACKEND_URL}${API_PREFIX}/auth/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...gatewayHeaders(req) },
      body: await req.text(),
    });
  } catch {
    return NextResponse.json(
      { error: { code: "backend_unavailable", message: "The server is unavailable. Please try again shortly." } },
      { status: 503 },
    );
  }
  const body = await backend.json().catch(() => ({}));
  if (!backend.ok) return NextResponse.json(body, { status: backend.status });

  const data = body as TokenOut;
  const res = NextResponse.json({ user: data.user }, { status: backend.status });
  res.cookies.set(SESSION_COOKIE, data.access_token, cookieOptions(data.expires_in));
  return res;
}
