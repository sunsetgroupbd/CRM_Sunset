import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import {
  REFRESH_COOKIE,
  cookieOptions,
  crossSiteRejection,
  readJson,
  serverApiUrl,
  unauthorized,
} from "@/lib/server-auth";

export async function POST(request: Request) {
  const blocked = crossSiteRejection(request);
  if (blocked) return blocked;
  const cookieStore = await cookies();
  const refreshToken = cookieStore.get(REFRESH_COOKIE)?.value;
  if (!refreshToken) {
    return unauthorized("Your session has expired. Please sign in again.");
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${serverApiUrl}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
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
    const response = NextResponse.json(data, { status: upstream.status });
    response.cookies.delete(REFRESH_COOKIE);
    return response;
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
