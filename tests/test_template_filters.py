import re
import subprocess
from datetime import datetime
from pathlib import Path

import jinja2

from app.web.template_filters import clean_description, local_time, simple_markdown, utc_isoformat


def test_router_registers_standalone_template_filters() -> None:
    from app.web.views import templates

    assert templates.env.filters["simple_markdown"] is simple_markdown
    assert templates.env.filters["clean_description"] is clean_description


def test_simple_markdown_escapes_html_before_safe_rendering() -> None:
    rendered = simple_markdown('<script>alert("x")</script> **safe**')

    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "<strong>safe</strong>" in rendered


def test_simple_markdown_escapes_bullet_content() -> None:
    rendered = simple_markdown("- <img src=x onerror=alert(1)>")

    assert "<img" not in rendered
    assert "&lt;img src=x onerror=alert(1)&gt;" in rendered
    assert '<li class="mb-1">' in rendered


def test_dashboard_search_dialog_and_log_text_are_safe() -> None:
    subprocess.run(["node", "tests/browser_dom.cjs"], check=True, timeout=20)


def test_admin_ai_template_escapes_dynamic_model_names() -> None:
    from app.web.router import templates

    template = templates.env.from_string(
        '{% for model in models %}<option value="{{ model }}">{% endfor %}'
    )
    result = template.render(models=['"><script>alert(1)</script>'])
    assert "<script>" not in result
    assert "&lt;script&gt;" in result
    assert "shuttleManager" not in Path("app/web/templates/admin/ai.html").read_text(
        encoding="utf-8"
    )


def test_admin_prompts_alerts_use_text_content() -> None:
    source = Path("frontend/v2.ts").read_text(encoding="utf-8")
    assert "status.textContent = reason(error)" in source
    assert "innerHTML" not in source


def test_templates_use_app_notifications_instead_of_browser_popups() -> None:
    template_sources = "\n".join(
        path.read_text(encoding="utf-8") for path in Path("app/web/templates").rglob("*.html")
    )

    assert "/static/js/notifications.js" in template_sources
    assert "alert(" not in template_sources
    assert "confirm(" not in template_sources
    assert "prompt(" not in template_sources


def test_local_time_wraps_value_in_time_element() -> None:
    rendered = str(local_time("2026-08-27 17:47:12"))

    assert rendered.startswith('<time datetime="2026-08-27T17:47:12Z"')
    assert 'data-lt="compact"' in rendered
    assert rendered.endswith("</time>")


def test_local_time_accepts_datetime_objects_and_format_arg() -> None:
    rendered = str(local_time(datetime.fromisoformat("2026-08-27T17:47:12"), "relative"))

    assert 'datetime="2026-08-27T17:47:12Z"' in rendered
    assert 'data-lt="relative"' in rendered


def test_local_time_fallback_body_is_the_compact_rendering() -> None:
    rendered = str(local_time("2025-08-27 17:47:12"))

    assert ">27 Aug 2025</time>" in rendered


def test_local_time_datetime_format_fallback_body_includes_time_and_year_current_year() -> None:
    rendered = str(local_time("2026-08-27 17:47:12", "datetime"))

    assert ">27 Aug 2026 17:47</time>" in rendered


def test_local_time_datetime_format_fallback_body_includes_time_for_past_year() -> None:
    """The motivating bug: a past-year datetime fallback must not drop the clock time."""
    rendered = str(local_time("2025-08-27 17:47:12", "datetime"))

    assert ">27 Aug 2025 17:47</time>" in rendered


def test_local_time_datetime_format_fallback_body_accepts_datetime_objects() -> None:
    rendered = str(local_time(datetime.fromisoformat("2025-08-27T17:47:12"), "datetime"))

    assert ">27 Aug 2025 17:47</time>" in rendered


def test_local_time_datetime_format_fallback_body_accepts_fractional_seconds_shape() -> None:
    rendered = str(local_time("2025-08-27T17:47:12.123456", "datetime"))

    assert ">27 Aug 2025 17:47</time>" in rendered


def test_local_time_date_format_fallback_body_is_date_only() -> None:
    rendered = str(local_time("2026-08-27 17:47:12", "date"))

    assert rendered.endswith(">27 Aug 2026</time>")


def test_local_time_date_format_fallback_body_matches_across_years() -> None:
    rendered = str(local_time("2025-08-27 17:47:12", "date"))

    assert ">27 Aug 2025</time>" in rendered


def test_local_time_relative_format_fallback_body_is_the_compact_rendering() -> None:
    """relative can't know the viewer's 'today' server-side; fall back to compact_datetime."""
    rendered = str(local_time("2025-08-27 17:47:12", "relative"))

    assert ">27 Aug 2025</time>" in rendered


def test_local_time_relative_format_fallback_body_current_year_is_compact() -> None:
    rendered = str(local_time("2026-08-27 17:47:12", "relative"))

    assert ">27 Aug 17:47</time>" in rendered


def test_local_time_handles_empty_and_garbage() -> None:
    assert local_time(None) == "Never"
    assert local_time("") == "Never"
    assert local_time("not a date") == "not a date"


def test_utc_isoformat_returns_plain_attribute_string() -> None:
    assert utc_isoformat("2026-08-27 17:47:12") == "2026-08-27T17:47:12Z"
    assert utc_isoformat(None) == ""


def test_router_registers_local_time_filters() -> None:
    from app.web.views import templates

    assert templates.env.filters["local_time"] is local_time
    assert templates.env.filters["utc_isoformat"] is utc_isoformat


def _autoescaping_env() -> jinja2.Environment:
    env = jinja2.Environment(autoescape=True)
    env.filters["local_time"] = local_time
    env.filters["utc_isoformat"] = utc_isoformat
    return env


def test_local_time_renders_a_literal_time_element_through_jinja() -> None:
    rendered = _autoescaping_env().from_string("{{ v|local_time }}").render(v="2026-08-27 17:47:12")

    assert rendered.startswith("<time ")
    assert "&lt;time" not in rendered


def test_local_time_hostile_fmt_cannot_break_out_of_data_lt_attribute() -> None:
    rendered = (
        _autoescaping_env()
        .from_string("{{ v|local_time(f) }}")
        .render(v="2026-08-27 17:47:12", f='"><script>x</script>')
    )

    assert "<script>" not in rendered
    assert 'data-lt="&#34;&gt;&lt;script&gt;x&lt;/script&gt;"' in rendered


def test_local_time_unparseable_hostile_value_is_escaped_through_jinja() -> None:
    rendered = _autoescaping_env().from_string("{{ v|local_time }}").render(v="<script>x</script>")

    assert "<script>" not in rendered
    assert rendered == "&lt;script&gt;x&lt;/script&gt;"


def test_local_time_safe_filter_does_not_reopen_the_footgun() -> None:
    rendered = (
        _autoescaping_env().from_string("{{ v|local_time|safe }}").render(v="<script>x</script>")
    )

    assert "<script>" not in rendered
    assert rendered == "&lt;script&gt;x&lt;/script&gt;"


def test_local_time_safe_filter_is_a_no_op_on_the_success_path() -> None:
    rendered = (
        _autoescaping_env().from_string("{{ v|local_time|safe }}").render(v="2026-08-27 17:47:12")
    )

    assert rendered == (
        '<time datetime="2026-08-27T17:47:12Z" data-lt="compact" '
        'title="2026-08-27T17:47:12Z">27 Aug 17:47</time>'
    )


# `name="... |local_time ..."` — a local_time call inside a quoted HTML
# attribute value. Deliberately simple, and blind to anything that puts a
# quote character in the attribute value ahead of the `|local_time` it's
# looking for: an apostrophe in ordinary prose
# (`title="Don't miss: {{ v|local_time }}"`), an earlier filter's own
# quoted argument (`|default('')|local_time`), an unquoted attribute
# (`data-x={{ v|local_time }}`), or `title = "..."` with spaces around
# `=`. Reviewers confirmed none of those patterns occur in the current
# templates and no near-misses exist, so it still catches the realistic
# mistake of reaching for the element filter in a title=""/aria-label=""
# slot without a false sense of completeness beyond that.
_LOCAL_TIME_IN_ATTRIBUTE = re.compile(r'\b[\w-]+=(["\'])[^"\']*\|\s*local_time\b')


def test_no_template_pipes_local_time_into_an_html_attribute() -> None:
    """local_time renders a whole <time ...> element, quotes included.

    Inside an attribute value its first quote terminates the attribute and
    corrupts the enclosing tag. utc_isoformat is the attribute-safe filter,
    and local_time's docstring says so — this makes it enforceable.
    """
    offenders: list[str] = []
    for path in sorted(Path("app/web/templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        offenders += [
            f"{path}: {match.group(0)!r}" for match in _LOCAL_TIME_IN_ATTRIBUTE.finditer(source)
        ]

    assert offenders == [], (
        "local_time emits a <time> element and corrupts the enclosing tag; "
        "use utc_isoformat in attribute context:\n" + "\n".join(offenders)
    )
