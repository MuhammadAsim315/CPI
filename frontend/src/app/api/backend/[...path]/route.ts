import { NextRequest, NextResponse } from "next/server";

import { forwardedFor, sameOrigin } from "@/lib/csrf";
import { API_PREFIX, BACKEND_URL, getToken } from "@/lib/server";

/**
 * Backend-for-frontend proxy: /api/backend/<path> -> FastAPI /api/v1/<path>.
 * Adds the Authorization header from the httpOnly cookie, so the browser never
 * handles the JWT. Request and response bodies are streamed (PDF uploads and
 * downloads are not buffered in memory).
 */
async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (path.some((p) => p === ".." || p === "." || p.includes("\\"))) {
    return NextResponse.json({ error: { code: "bad_path", message: "Invalid path" } }, { status: 400 });
  }
  if (req.method !== "GET" && req.method !== "HEAD" && !sameOrigin(req)) {
    return NextResponse.json({ error: { code: "bad_origin", message: "Cross-site request rejected" } }, { status: 403 });
  }
  const token = await getToken();
  if (!token) {
    return NextResponse.json({ error: { code: "unauthorized", message: "Please log in" } }, { status: 401 });
  }

  const target = `${BACKEND_URL}${API_PREFIX}/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers: Record<string, string> = { Authorization: `Bearer ${token}`, ...forwardedFor(req) };
  for (const h of ["content-type", "content-length", "accept"]) {
    const v = req.headers.get(h);
    if (v) headers[h] = v;
  }
  const hasBody = !["GET", "HEAD"].includes(req.method);

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? req.body : undefined,
      // @ts-expect-error -- required by Node fetch for streaming request bodies
      duplex: hasBody ? "half" : undefined,
      cache: "no-store",
    });
  } catch {
    return NextResponse.json(
      { error: { code: "backend_unavailable", message: "The server is unavailable. Please try again shortly." } },
      { status: 503 },
    );
  }

  const out = new Headers();
  for (const h of ["content-type", "content-disposition", "location", "x-request-id"]) {
    const v = upstream.headers.get(h);
    if (v) out.set(h, v);
  }
  out.set("Cache-Control", "no-store");
  return new NextResponse(upstream.status === 204 ? null : upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
