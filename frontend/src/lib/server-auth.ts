import { NextResponse } from "next/server";

export const REFRESH_COOKIE = "sunset_refresh";
export const COOKIE_MAX_AGE = 60 * 60 * 24 * 7;

export const serverApiUrl = (
  process.env.API_URL ??
  process.env.NEXT_PUBLIC_API_URL ??
  "http://localhost:8000/api/v1"
).replace(/\/$/, "");

/**
 * The refresh cookie is marked Secure only when the site is actually served over HTTPS.
 * Browsers silently drop Secure cookies on plain http://IP:port, which would make every
 * sign-in bounce straight back to the login page. COOKIE_SECURE=true/false overrides.
 */
function isSecureRequest(request: Request) {
  const override = process.env.COOKIE_SECURE?.trim().toLowerCase();
  if (override === "true") return true;
  if (override === "false") return false;
  const forwarded = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim().toLowerCase();
  if (forwarded) return forwarded === "https";
  try {
    return new URL(request.url).protocol === "https:";
  } catch {
    return false;
  }
}

export function cookieOptions(request: Request) {
  return {
    httpOnly: true,
    sameSite: "lax" as const,
    secure: isSecureRequest(request),
    path: "/",
    maxAge: COOKIE_MAX_AGE,
  };
}

export async function readJson(response: Request | Response) {
  try {
    return await response.json();
  } catch {
    return { detail: "The server returned an unexpected response." };
  }
}

/**
 * Cross-site check for the cookie-based auth routes. Browsers send Sec-Fetch-Site and Origin
 * on POST; anything not from this site is refused. Requests with neither header come from
 * non-browser clients, which cannot ride on a visitor's cookie, so they are let through.
 */
export function crossSiteRejection(request: Request): NextResponse | null {
  const site = request.headers.get("sec-fetch-site");
  if (site) {
    return site === "same-origin" ? null : forbidden();
  }
  const origin = request.headers.get("origin");
  if (!origin) return null;
  const host = (request.headers.get("x-forwarded-host") ?? request.headers.get("host") ?? "")
    .split(",")[0]
    .trim()
    .toLowerCase();
  try {
    return new URL(origin).host.toLowerCase() === host ? null : forbidden();
  } catch {
    return forbidden();
  }
}

function forbidden() {
  return NextResponse.json(
    { detail: "This request was blocked.", code: "cross_site_request" },
    { status: 403 },
  );
}

export function unauthorized(detail = "Please sign in to continue.") {
  return NextResponse.json({ detail, code: "not_authenticated" }, { status: 401 });
}
