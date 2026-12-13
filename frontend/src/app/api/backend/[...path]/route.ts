import { NextRequest, NextResponse } from "next/server";

import { sameOrigin } from "@/lib/csrf";
import { API_PREFIX, BACKEND_URL, gatewayHeaders, getToken } from "@/lib/server";

// Serverless platforms cap request bodies (Vercel: 4.5 MB). Reject larger uploads with a clear
// JSON error instead of the platform's generic one. 0 = no limit (local / Docker).
const MAX_BODY_BYTES = Number(process.env.PROXY_MAX_BODY_MB ?? (process.env.VERCEL ? "4.4" : "0")) * 1024 * 1024;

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
  if (MAX_BODY_BYTES && Number(req.headers.get("content-length") ?? 0) > MAX_BODY_BYTES) {
    const mb = (MAX_BODY_BYTES / 1024 / 1024).toFixed(1);
    return NextResponse.json(
      { error: { code: "payload_too_large", message: `Files larger than ${mb} MB cannot be uploaded on this deployment.` } },
      { status: 413 },
    );
  }
  const token = await getToken();
  if (!token) {
    return NextResponse.json({ error: { code: "unauthorized", message: "Please log in" } }, { status: 401 });
  }

  const target = `${BACKEND_URL}${API_PREFIX}/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers: Record<string, string> = { Authorization: `Bearer ${token}`, ...gatewayHeaders(req) };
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
