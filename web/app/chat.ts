export type Claim = { text: string; chunk_ids: string[] };
export type Reply = {
  status: "answered" | "insufficient_evidence";
  claims: Claim[];
  sources: Record<string, string>;
};
export type Query = {
  tenant: string;
  role: string;
  language: string;
  question: string;
};
export async function ask(
  input: Query,
  signal: AbortSignal,
  onClaim: (claim: Claim) => void,
): Promise<Reply> {
  const res = await fetch("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
    signal,
  });
  if (!res.ok || !res.body)
    throw new Error(res.status === 401 ? "expired" : "unavailable");
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error("interrupted");
      buffer = (buffer + value).replaceAll("\r\n", "\n");
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const lines = buffer.slice(0, end).split("\n");
        buffer = buffer.slice(end + 2);
        const event = lines
          .find((line) => line.startsWith("event:"))
          ?.slice(6)
          .trim();
        const data = lines
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5))
          .join("\n");
        if (event === "error") throw new Error("unavailable");
        if (event === "claim") onClaim(JSON.parse(data));
        if (event === "done") {
          const result: Reply = JSON.parse(data);
          if (
            !Array.isArray(result.claims) ||
            !result.sources ||
            !["answered", "insufficient_evidence"].includes(result.status)
          )
            throw new Error("invalid");
          return result;
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}
