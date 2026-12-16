import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import test from "node:test";
import { POST } from "./app/api/ask/route.ts";

test("public proxy rejects scope changes before calling the private API", async (t) => {
  const origin = "https://demo.example.invalid";
  process.env.NEXT_PUBLIC_KC_DEMO = "public";
  process.env.KC_PUBLIC_ORIGIN = origin;
  process.env.KC_CUSTOMER_TOKEN = randomUUID();
  delete process.env.KC_DEMO_TOKENS;
  const upstream = t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "http://127.0.0.1:8000/demo/ask");
    assert.ok(init.headers.Authorization === "Bearer " + process.env.KC_CUSTOMER_TOKEN);
    assert.deepEqual(Object.keys(JSON.parse(init.body)).sort(), ["include_sources", "language", "question", "stream"]);
    return new Response("event: done\n\n");
  });
  const ask = (fields, from = origin) => {
    const body = JSON.stringify({ tenant: "oakline", role: "customer", question: "Returns?", language: "en", ...fields });
    return POST(new Request(origin + "/api/ask", {
      method: "POST", body,
      headers: { host: "demo.example.invalid", origin: from, "content-type": "application/json",
        "content-length": String(Buffer.byteLength(body)) },
    }));
  };
  assert.equal((await ask({ role: "staff" })).status, 403);
  assert.equal((await ask({ tenant: "lale" })).status, 403);
  assert.equal((await ask({}, "https://other.invalid")).status, 403);
  assert.equal((await ask({ question: "x".repeat(17000) })).status, 413);
  assert.equal(upstream.mock.callCount(), 0);
  assert.equal((await ask({})).status, 200);
  process.env.KC_DEMO_TOKENS = "{}";
  assert.equal((await ask({})).status, 403);
  assert.equal(upstream.mock.callCount(), 1);
});
