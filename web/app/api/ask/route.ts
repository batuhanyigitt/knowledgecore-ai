export async function POST(request: Request) {
  const publicDemo = process.env.NEXT_PUBLIC_KC_DEMO === "public";
  const host = request.headers.get("host");
  if (
    !host ||
    (publicDemo
      ? !process.env.KC_CUSTOMER_TOKEN ||
        !!process.env.KC_DEMO_TOKENS ||
        process.env.KC_PUBLIC_ORIGIN !== "https://" + host ||
        request.headers.get("origin") !== process.env.KC_PUBLIC_ORIGIN
      : !process.env.KC_DEMO_TOKENS ||
        !!process.env.KC_PUBLIC_ORIGIN ||
        !["127.0.0.1:3000", "localhost:3000"].includes(host) ||
        request.headers.get("origin") !== "http://" + host) ||
    request.headers.get("content-type") !== "application/json"
  ) {
    return new Response(null, { status: 403 });
  }
  if (publicDemo) {
    const length = Number(request.headers.get("content-length"));
    if (!Number.isSafeInteger(length) || length < 1 || length > 16384)
      return new Response(null, { status: 413 });
  }
  const input = await request.json().catch(() => null);
  if (
    !input ||
    typeof input.question !== "string" ||
    input.question.length > 2000 ||
    !["oakline", "bergwerk", "lale"].includes(input.tenant) ||
    !["customer", "support_agent", "staff"].includes(input.role)
  )
    return new Response(null, { status: 400 });
  if (publicDemo && (input.tenant !== "oakline" || input.role !== "customer"))
    return new Response(null, { status: 403 });
  const token = publicDemo
    ? process.env.KC_CUSTOMER_TOKEN
    : JSON.parse(process.env.KC_DEMO_TOKENS!)[input.tenant + "/" + input.role];
  if (!token) return new Response(null, { status: 403 });
  try {
    const path = publicDemo ? "/demo/ask" : "/ask";
    const upstream = await fetch("http://127.0.0.1:8000" + path, {
      redirect: "error",
      method: "POST",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + token,
      },
      body: JSON.stringify({
        question: input.question,
        language: input.language,
        stream: true,
        include_sources: true,
      }),
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(180000)]),
    });
    if (!upstream.ok) return new Response(null, { status: upstream.status });
    return new Response(upstream.body, {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-store",
      },
    });
  } catch {
    return new Response(null, { status: 503 });
  }
}
