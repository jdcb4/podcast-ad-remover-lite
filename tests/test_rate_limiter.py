"""Login failures must reach the lockout response even on the threshold attempt."""

import pytest
from fastapi import HTTPException

from app.web import rate_limiter


def test_lockout_and_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 20_000.0
    monkeypatch.setattr(rate_limiter.time, "time", lambda: now)
    limiter = rate_limiter.RateLimiter(max_attempts=2, window_minutes=1, lockout_minutes=2)
    monkeypatch.setattr(rate_limiter, "login_rate_limiter", limiter)
    ip = "192.0.2.15"
    assert not limiter.record_failed_attempt(ip)
    assert limiter.record_failed_attempt(ip)
    with pytest.raises(HTTPException) as exc:
        rate_limiter.check_rate_limit(ip)
    assert exc.value.status_code == 429
    assert "2 minute(s)" in exc.value.detail
    rate_limiter.check_rate_limit("192.0.2.16")
    now += 121
    rate_limiter.check_rate_limit(ip)
    assert not limiter.record_failed_attempt(ip)
    limiter.record_successful_login(ip)
    assert limiter.get_stats_for_ip(ip)["attempts_remaining"] == 2
