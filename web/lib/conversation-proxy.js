const rawApiTarget =
  process.env.HM_API_INTERNAL ||
  (process.env.NODE_ENV === "development" ? "http://127.0.0.1:8000" : "http://api:8000");
const apiTarget = /^https?:\/\//.test(rawApiTarget)
  ? rawApiTarget.replace(/\/+$/, "")
  : `https://${rawApiTarget.replace(/\/+$/, "")}`;

export async function proxyConversationEvents(request, id, agencySlug) {
  const url = new URL(request.url);
  const prefix = agencySlug ? `/api/hm/agencies/${encodeURIComponent(agencySlug)}` : "/api/hm";
  const targetUrl = `${apiTarget}${prefix}/conversations/${encodeURIComponent(id)}/events${url.search}`;

  const forwardHeaders = new Headers();
  for (const [key, value] of request.headers.entries()) {
    if (key.toLowerCase() !== "host") {
      forwardHeaders.set(key, value);
    }
  }

  // Root buyer streams need the reviewed public host just like scoped ones.
  // The API honors this header only when the proxy is explicitly trusted.
  forwardHeaders.set("x-forwarded-host", url.host);

  try {
    const upstream = await fetch(targetUrl, {
      method: "GET",
      headers: forwardHeaders,
      cache: "no-store",
      signal: request.signal,
    });

    if (!upstream.ok) {
      if (upstream.status === 429) {
        const retryAfter = Number(upstream.headers.get("retry-after")) || 60;
        return new Response(`event: rate.limited\ndata: ${JSON.stringify({ retry_after: retryAfter })}\n\n`, {
          headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "Content-Encoding": "identity" }
        });
      }
      return new Response(upstream.body, {
        status: upstream.status,
        headers: {
          "Content-Type": upstream.headers.get("content-type") || "application/json",
          ...(upstream.headers.get("retry-after") ? { "Retry-After": upstream.headers.get("retry-after") } : {}),
        },
      });
    }

    return new Response(upstream.body, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        "Content-Encoding": "none",
      },
    });
  } catch (err) {
    console.error("SSE proxy route error:", err);
    return new Response(JSON.stringify({ code: 503, message: "Dịch vụ phát luồng tạm thời gián đoạn." }), {
      status: 503,
      headers: { "Content-Type": "application/json" },
    });
  }
}
