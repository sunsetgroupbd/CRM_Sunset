import type { MetadataRoute } from "next";

import { SITE_URL } from "@/lib/site";

// Only the sign-in page is public. Everything else needs an account and stays out of search results.
export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: "*", allow: ["/login", "/icon.png", "/brand/"], disallow: ["/"] },
    sitemap: `${SITE_URL}/sitemap.xml`,
    host: SITE_URL,
  };
}
