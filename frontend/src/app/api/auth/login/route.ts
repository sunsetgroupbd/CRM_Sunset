import { NextResponse } from "next/server";

import {
  REFRESH_COOKIE,
  cookieOptions,
  crossSiteRejection,
  readJson,
  serverApiUrl,
} from "@/lib/server-auth";

export async function POST(request: Request) {
  const blocked = crossSiteRejection(request);
  if (blocked) return blocked;
  const body = await readJson(request);
  let upstream: Response;
  try {
    upstream = await fetch(`${serverApiUrl}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json(
      { detail: "Cannot reach the Sunset CRM API. Please try again.", code: "api_unavailable" },
      { status: 503 },
    );
  }

  const data = await readJson(upstream);
  if (!upstream.ok) {
    return NextResponse.json(data, { status: upstream.status });
  }

  const response = NextResponse.json({
    access_token: data.access_token,
    expires_in: data.expires_in,
    token_type: data.token_type,
    user: data.user,
  });
  response.cookies.set(REFRESH_COOKIE, data.refresh_token, cookieOptions(request));
  return response;
}
