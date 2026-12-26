import { test } from "node:test";
import assert from "node:assert/strict";
import { GET } from "../app/api/hm/conversations/[id]/events/route.js";

test("SSE gateway converts upstream 429 into a safe cooldown event", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: "private diagnostic" }), {
    status: 429, headers: { "Retry-After": "37" }
  });
  try {
    const response = await GET(new Request("http://localhost/api/hm/conversations/example/events"), {
      params: Promise.resolve({ id: "example" })
    });
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("content-type"), "text/event-stream");
    const body = await response.text();
    assert.equal(body, 'event: rate.limited\ndata: {"retry_after":37}\n\n');
    assert.ok(!body.includes("private diagnostic"));
  } finally {
    globalThis.fetch = original;
  }
});
