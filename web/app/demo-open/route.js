import { NextResponse } from "next/server";

// Local only. The web process posts the demo password to the API, which never
// puts the password in the browser. The route 404s unless the portfolio flag
// and the password are set on this process. Leave both unset on Railway.
export async function GET(request) {
  if (process.env.CROSSR_PORTFOLIO_DEMO !== "1" || !process.env.CROSSR_DEMO_PASSWORD) {
    return new NextResponse("Not found", { status: 404 });
  }
  const api = process.env.API_INTERNAL || "http://127.0.0.1:8000";
  const opened = await fetch(`${api}/api/auth/demo-login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: process.env.CROSSR_DEMO_PASSWORD }),
    cache: "no-store",
  });
  if (!opened.ok) {
    return new NextResponse("Not found", { status: 404 });
  }
  // nextUrl can rewrite 127.0.0.1 to localhost. Those are different cookie
  // hosts, so a redirect to localhost drops the session the browser just stored.
  const host = request.headers.get("host") || "127.0.0.1:3000";
  const destination = new URL(`http://${host}/`);
  const response = NextResponse.redirect(destination);
  const raw = opened.headers.get("set-cookie") || "";
  const token = /crossr_session=([^;]+)/.exec(raw)?.[1];
  if (!token) {
    return new NextResponse("Not found", { status: 404 });
  }
  response.cookies.set("crossr_session", token, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24,
  });
  return response;
}
