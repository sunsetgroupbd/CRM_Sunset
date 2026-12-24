import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { REFRESH_COOKIE, crossSiteRejection, serverApiUrl } from "@/lib/server-auth";

export async function POST(request: Request) {
  const blocked = crossSiteRejection(request);
  if (blocked) return blocked;
  const cookieStore = await cookies();
  const refreshToken = cookieStore.get(REFRESH_COOKIE)?.value;
  const authorization = request.headers.get("authorization");

  if (refreshToken) {
    try {
      await fetch(`${serverApiUrl}/auth/logout`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          ...(authorization ? { Authorization: authorization } : {}),
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
        cache: "no-store",
      });
    } catch {
      // Clearing the browser cookie still signs the person out locally.
    }
  }

  const response = NextResponse.json({ message: "You have been signed out." });
  response.cookies.delete(REFRESH_COOKIE);
  return response;
}
