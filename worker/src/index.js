// Cloudflare Worker proxy for fetching Bambu Lab US store
// Fetches directly from us.store and prevents redirect-follow to ca.store

const ALLOWED_ORIGINS = new Set([
  "https://us.store.bambulab.com",
  "https://ca.store.bambulab.com",
]);

const SECRET_HEADER = "X-Proxy-Secret";

export default {
  async fetch(request, env) {
    if (request.headers.get(SECRET_HEADER) !== env.PROXY_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    const url = new URL(request.url);
    const targetUrl = url.searchParams.get("url");

    if (!targetUrl) {
      return new Response("Missing ?url= parameter", { status: 400 });
    }

    try {
      const parsed = new URL(targetUrl);
      if (!ALLOWED_ORIGINS.has(parsed.origin)) {
        return new Response("URL not allowed", { status: 403 });
      }
    } catch {
      return new Response("Invalid URL", { status: 400 });
    }

    // Use redirect: "manual" to catch any geo-redirect
    const resp = await fetch(targetUrl, {
      headers: {
        "User-Agent":
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept":
          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
      },
      redirect: "manual",
    });

    const colo = request.cf?.colo || "unknown";
    const status = resp.status;

    if ([301, 302, 307, 308].includes(status)) {
      const location = resp.headers.get("Location") || "";
      // Got redirected - return diagnostic info
      return Response.json({
        error: "redirect",
        from: targetUrl,
        to: location,
        status,
        colo,
      }, { status: 302 });
    }

    const body = await resp.text();
    return new Response(body, {
      status: resp.status,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "X-Worker-Colo": colo,
      },
    });
  },
};
