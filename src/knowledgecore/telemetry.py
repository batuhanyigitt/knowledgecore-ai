"""Local JSON spans, with no request bodies, headers or exception messages."""

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from math import ceil
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from starlette.types import ASGIApp, Receive, Scope, Send


def record(span: ReadableSpan) -> str:
    assert span.context and span.end_time and span.start_time
    return (
        json.dumps(
            dict(
                name=span.name,
                trace_id=f"{span.context.trace_id:032x}",
                span_id=f"{span.context.span_id:016x}",
                parent=f"{span.parent.span_id:016x}" if span.parent else None,
                started_ns=span.start_time,
                ms=(span.end_time - span.start_time) / 1e6,
                failed=span.status.status_code == trace.StatusCode.ERROR,
                **dict(span.attributes or {}),
            )
        )
        + "\n"
    )


provider = TracerProvider()
if os.getenv("KC_TRACE") == "1":
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=sys.stderr, formatter=record)))
tracer = provider.get_tracer("knowledgecore")


@contextmanager
def stage(name: str) -> Iterator[trace.Span]:
    with tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as span:
        try:
            yield span
        except BaseException:
            span.set_status(trace.StatusCode.ERROR)
            raise


class AskTrace:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in ("/ask", "/demo/ask"):
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        with stage("ask") as root:
            root.set_attribute("request_id", request_id)

            async def emit(message):
                if message["type"] == "http.response.start":
                    code = message["status"]
                    root.set_attribute("http_status", code)
                    if code >= 400:
                        root.set_status(trace.StatusCode.ERROR)
                    headers = message["headers"]
                    if not any(key == b"x-request-id" for key, _ in headers):
                        headers.append((b"x-request-id", request_id.encode()))
                await send(message)

            await self.app(scope, receive, emit)


def summary(rows):
    for cache in ("miss", "hit"):
        group = [r for r in rows if r.get("name") == "ask" and r.get("cache") == cache and not r["failed"]]
        times = sorted(r["ms"] for r in group)
        n = len(times)
        if n:
            yield dict(
                cache=cache,
                n=n,
                p50_ms=times[ceil(n * 0.5) - 1],
                p95_ms=times[ceil(n * 0.95) - 1],
                api_usd_per_response=sum(r["api_usd"] for r in group) / n,
            )


if __name__ == "__main__":
    print(json.dumps(list(summary([json.loads(line) for line in sys.stdin if line.startswith("{")]))))
