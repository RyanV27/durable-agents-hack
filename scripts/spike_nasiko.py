"""Spike 3: Nasiko tracing (flow + step + router call) and OTLP span export.

Run: uv run python scripts/spike_nasiko.py
Works with Nasiko down: falls back to a direct OpenAI call and still tries the OTLP export.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from tracing import nasiko, otel  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


def record(name: str, status: str, evidence: str) -> None:
    RESULTS.append((name, status, evidence))
    print(f"[{status}] {name}: {evidence}")


def chat(base_url: str | None, api_key: str, extra_headers: dict, model: str):
    from openai import OpenAI

    client = OpenAI(base_url=base_url, api_key=api_key, timeout=30, max_retries=0)
    return client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": "Reply with the single word: ok"}],
        max_tokens=5,
        extra_headers=extra_headers or None,
    )


def short_err(e: Exception) -> str:
    return f"{type(e).__name__}: {str(e)[:300]}"


def main() -> int:
    model = os.environ.get("LLM_MODEL") or "gpt-4o-mini"
    run_id = f"spike-{uuid.uuid4().hex[:8]}"
    print(f"run_id={run_id} model={model} NASIKO_URL={nasiko.base_url()}")
    print("env set: " + ", ".join(
        f"{k}={'yes' if os.environ.get(k) else 'no'}"
        for k in ("NASIKO_URL", "NASIKO_TOKEN", "NASIKO_AGENT_TOKEN", "NASIKO_AGENT_ID",
                  "OPENAI_BASE_URL", "OPENAI_API_KEY", "OTEL_EXPORTER_OTLP_ENDPOINT")))

    otel.init_tracing("fleet-worker")

    up = nasiko.is_up()
    record("nasiko reachable", "PASS" if up else "FAIL",
           f"{nasiko.base_url()}/health " + ("ok" if up else f"-> {nasiko.last_error()}"))

    flow_id = nasiko.create_flow(run_id) if up else None
    record("flow creation", "PASS" if flow_id else "FAIL",
           f"flow_id={flow_id}" if flow_id else str(nasiko.last_error()))
    if flow_id:
        again = nasiko.create_flow(run_id)
        record("flow creation idempotent (replay)", "PASS" if again == flow_id else "FAIL", f"second={again}")

    trace_id = flow_id or nasiko.flow_id_for_run(run_id)
    with otel.span("spike_llm_call", trace_id=trace_id, run_id=run_id, step="spike", attempt=1,
                   flow_id=flow_id) as sp:
        step_id = nasiko.open_step(flow_id, "spike", attempt=1) if flow_id else None
        if flow_id:
            record("step open", "PASS" if step_id else "FAIL",
                   f"step_id={step_id}" if step_id else str(nasiko.last_error()))
        tp = otel.current_traceparent()
        print(f"span traceparent={tp} (trace id == flow id: {tp is not None and tp.split('-')[1] == trace_id})")

        usage = None
        router_url = nasiko.router_base_url()
        headers = nasiko.llm_headers(flow_id, tp)
        if router_url and headers:
            try:
                token = headers["Authorization"].split(" ", 1)[1]
                resp = chat(router_url, token, {"traceparent": headers["traceparent"]}, model)
                usage = resp.usage
                record("router call", "PASS", f"{router_url} tokens in/out={usage.prompt_tokens}/{usage.completion_tokens}")
            except Exception as e:  # noqa: BLE001
                record("router call", "FAIL", short_err(e))
        else:
            why = []
            if not router_url:
                why.append("OPENAI_BASE_URL not set")
            if not flow_id:
                why.append("no flow")
            elif not headers:
                why.append(str(nasiko.last_error()))
            record("router call", "SKIP", "; ".join(why))

        if usage is None:
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                record("direct LLM call", "FAIL", "OPENAI_API_KEY not set")
            else:
                try:
                    # Direct to OpenAI (ignores OPENAI_BASE_URL); traceparent is harmless there.
                    resp = chat("https://api.openai.com/v1", key, {"traceparent": tp} if tp else {}, model)
                    usage = resp.usage
                    record("direct LLM call", "PASS",
                           f"tokens in/out={usage.prompt_tokens}/{usage.completion_tokens} "
                           f"reply={resp.choices[0].message.content!r}")
                except Exception as e:  # noqa: BLE001
                    record("direct LLM call", "FAIL", short_err(e))

        if usage is not None:
            otel.set_token_counts(sp, usage.prompt_tokens, usage.completion_tokens, model)
        nasiko.close_step(flow_id, step_id, tokens_used=getattr(usage, "total_tokens", None))

    if flow_id:
        ok = nasiko.complete_flow(flow_id, total_tokens=getattr(usage, "total_tokens", None))
        record("flow complete", "PASS" if ok else "FAIL", "ok" if ok else str(nasiko.last_error()))

    flushed = otel.flush(8000)
    time.sleep(0.2)
    st = otel.export_stats()
    exported = st["exported"] > 0
    record("span export", "PASS" if exported else "FAIL",
           f"endpoint={st['endpoint']} exported={st['exported']} failed={st['failed']} "
           f"last={st['last_result']} flushed={flushed} trace_id={trace_id}"
           + (f" err={st['last_error']}" if st["last_error"] else ""))

    print("\n==== SUMMARY ====")
    for name, status, _ in RESULTS:
        print(f"{status}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
