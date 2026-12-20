"""One durable request budget shared by analysis, summaries and remote speech."""

import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from app.core.config import settings
from app.infra.database import get_db_connection


class ProviderBudgetExceeded(RuntimeError):
    pass


current_claim: ContextVar[tuple[int, str] | None] = ContextVar(
    "provider_budget_claim", default=None
)


@contextmanager
def provider_request(
    provider: str, model: str, *, gemini_free_tier: bool = False, input_tokens: int = 0
) -> Generator[dict[str, int | None]]:
    gemini_free_tier = gemini_free_tier and provider in {"gemini", "gemini_tts"}
    claim = current_claim.get()
    call_id = None
    quota_id = None
    started = time.monotonic()
    if claim or gemini_free_tier:
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if gemini_free_tier:
                from app.core.gemini_quota import reserve

                quota_id = reserve(conn, model, input_tokens)
            if claim:
                job_id, token = claim
                transcription = provider.endswith("_stt")
                counter = "stt_call_count" if transcription else "provider_call_count"
                limit = 48 if transcription else settings.MAX_PROVIDER_CALLS_PER_JOB
                updated = conn.execute(
                    f"""UPDATE jobs SET {counter}={counter}+1
                WHERE id=? AND locked_by=? AND status='running' AND cancel_requested=0
                AND {counter} < ?""",
                    (job_id, token, limit),
                )
                if not updated.rowcount:
                    raise ProviderBudgetExceeded(
                        "Provider request budget exhausted or processing cancelled; review the job before retrying"
                    )
                call_id = conn.execute(
                    "INSERT INTO provider_calls(job_id,provider,model) VALUES(?,?,?)",
                    (job_id, provider, model),
                ).lastrowid
            conn.commit()
    metrics: dict[str, int | None] = {"input_tokens": None, "output_tokens": None}
    outcome = "failed"
    try:
        yield metrics
        outcome = "succeeded"
    finally:
        if quota_id:
            from app.core.gemini_quota import reconcile

            reconcile(quota_id, metrics["input_tokens"])
        if call_id:
            with get_db_connection() as conn:
                conn.execute(
                    "UPDATE provider_calls SET duration_ms=?, outcome=?, input_tokens=?, output_tokens=? WHERE id=?",
                    (
                        round((time.monotonic() - started) * 1000),
                        outcome,
                        metrics["input_tokens"],
                        metrics["output_tokens"],
                        call_id,
                    ),
                )
                conn.commit()
