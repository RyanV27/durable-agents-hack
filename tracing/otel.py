"""OpenTelemetry setup for the worker.

Spans go over OTLP/HTTP to OTEL_EXPORTER_OTLP_ENDPOINT (default http://localhost:4318,
Nasiko's bundled collector). An unreachable endpoint never breaks the caller: export
happens on the BatchSpanProcessor thread and failures are only counted.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

DEFAULT_ENDPOINT = "http://localhost:4318"

_lock = threading.Lock()
_provider: TracerProvider | None = None
_tracer: trace.Tracer = trace.get_tracer("fleet")
_stats = {"endpoint": None, "exported": 0, "failed": 0, "last_result": None, "last_error": None}


class _RecordingExporter(SpanExporter):
    """Delegates to the OTLP exporter and records the outcome; never raises."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            result = self._inner.export(spans)
        except Exception as e:  # noqa: BLE001
            _stats["last_error"] = f"{type(e).__name__}: {e}"
            result = SpanExportResult.FAILURE
        key = "exported" if result == SpanExportResult.SUCCESS else "failed"
        _stats[key] += len(spans)
        _stats["last_result"] = result.name
        return result

    def shutdown(self) -> None:
        try:
            self._inner.shutdown()
        except Exception:  # noqa: BLE001
            pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return self._inner.force_flush(timeout_millis)
        except Exception:  # noqa: BLE001
            return False


def _traces_url(endpoint: str) -> str:
    endpoint = endpoint.rstrip("/")
    return endpoint if endpoint.endswith("/v1/traces") else endpoint + "/v1/traces"


def init_tracing(service_name: str = "fleet-worker") -> bool:
    """Install the global tracer provider once. Returns True if tracing is set up."""
    global _provider, _tracer
    with _lock:
        if _provider is not None:
            return True
        try:
            endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or DEFAULT_ENDPOINT
            url = _traces_url(endpoint)
            _stats["endpoint"] = url
            if not os.environ.get("OTEL_DEBUG"):
                # A down collector would otherwise log a stack trace per batch.
                for name in ("opentelemetry.exporter.otlp.proto.http",
                             "opentelemetry.exporter.otlp.proto.http.trace_exporter",
                             "opentelemetry.sdk.trace.export"):
                    logging.getLogger(name).setLevel(logging.CRITICAL)
            provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
            exporter = _RecordingExporter(OTLPSpanExporter(endpoint=url, timeout=3))
            provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
            trace.set_tracer_provider(provider)
            _provider = provider
            _tracer = trace.get_tracer(service_name)
            return True
        except Exception as e:  # noqa: BLE001
            _stats["last_error"] = f"init: {type(e).__name__}: {e}"
            return False


def _clean(value: Any) -> Any:
    if isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (list, tuple)) and all(isinstance(v, (str, bool, int, float)) for v in value):
        return list(value)
    return str(value)


def set_attrs(sp: trace.Span, **attrs: Any) -> None:
    """Set attributes, skipping None and stringifying anything OTel can't carry."""
    for key, value in attrs.items():
        if value is not None:
            try:
                sp.set_attribute(key, _clean(value))
            except Exception:  # noqa: BLE001
                pass


def _context_for_trace(trace_id: str | None):
    """A parent context that puts a new root span into the given 32-hex trace (e.g. a Nasiko flow_id)."""
    if not trace_id or trace.get_current_span().get_span_context().is_valid:
        return None
    try:
        tid = int(trace_id, 16)
        sid = int(hashlib.sha256(trace_id.encode()).hexdigest()[:16], 16) or 1
    except (TypeError, ValueError):
        return None
    if not tid:
        return None
    parent = SpanContext(tid, sid, is_remote=True, trace_flags=TraceFlags(TraceFlags.SAMPLED))
    return trace.set_span_in_context(NonRecordingSpan(parent))


@contextmanager
def span(name: str, trace_id: str | None = None, **attrs: Any) -> Iterator[trace.Span]:
    """Open a span as the current span, e.g. span("triage", run_id=..., step=..., attempt=1).

    trace_id (e.g. the Nasiko flow_id) places a root span in that trace; it is ignored when a
    span is already current, since children inherit the trace anyway.
    """
    with _tracer.start_as_current_span(name, context=_context_for_trace(trace_id)) as sp:
        set_attrs(sp, **attrs)
        yield sp


def set_token_counts(sp: trace.Span | None, tokens_in: int | None, tokens_out: int | None,
                     model: str | None = None) -> None:
    """Record token usage on a span (defaults to the current span)."""
    sp = sp or trace.get_current_span()
    set_attrs(
        sp,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        **{
            "gen_ai.usage.input_tokens": tokens_in,
            "gen_ai.usage.output_tokens": tokens_out,
            "gen_ai.request.model": model,
        },
    )


def current_trace_id() -> str | None:
    """32-hex trace id of the current span, or None when there is no valid span."""
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def current_traceparent() -> str | None:
    """W3C traceparent for the current span, e.g. 00-<trace_id>-<span_id>-01."""
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None
    return f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-{int(ctx.trace_flags):02x}"


def flush(timeout_millis: int = 5000) -> bool:
    """Force-export pending spans. Returns False on timeout or if tracing is off."""
    if _provider is None:
        return False
    try:
        return _provider.force_flush(timeout_millis)
    except Exception:  # noqa: BLE001
        return False


def export_stats() -> dict:
    """Spans exported/failed so far, the endpoint and the last result."""
    return dict(_stats)
