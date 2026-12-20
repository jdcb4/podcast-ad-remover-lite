"""One-time v2 data conversion. Historical publications and ownership are untouched."""

import json
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.core.processing_contracts import Snapshot, validate_snapshot
from app.core.provider_settings import MODEL_FIELDS, first_value
from app.core.subscription_settings import resolve_subscription_row


class LegacySnapshot(BaseModel):
    # Old records can contain retired controls and provider credentials.
    # Only fields explicitly selected below may enter the frozen contract.
    model_config = ConfigDict(extra="ignore", strict=True, hide_input_in_errors=True)
    workflow: Literal["legacy", "complete_timeline"]
    prompt: str | None = None
    summary_instructions: str | None = None
    settings: dict[str, object] = Field(default_factory=dict[str, object])
    options: dict[str, object] = Field(default_factory=dict[str, object])


def _convert_snapshot(fresh: Snapshot, raw: str | None) -> Snapshot:
    if raw is None:
        return fresh
    from app.core.timeline import model_settings

    old = LegacySnapshot.model_validate_json(raw)
    if old.workflow != "complete_timeline":
        return fresh
    options: dict[str, object] = dict(fresh["options"])
    for name in options.keys() & old.options.keys():
        options[name] = old.options[name]
    settings: dict[str, object] = dict(fresh["settings"])
    for name in {
        *MODEL_FIELDS.values(),
        "active_ai_provider",
        "custom_llm_base_url",
    } & old.settings.keys():
        value = old.settings[name]
        settings[name] = (
            first_value(value) if name in MODEL_FIELDS.values() and value is not None else value
        )
    return validate_snapshot(
        {
            **fresh,
            "options": options,
            "settings": model_settings(settings),
            "prompt": old.prompt if old.prompt is not None else fresh["prompt"],
            "summary_instructions": old.summary_instructions
            if old.summary_instructions is not None
            else fresh["summary_instructions"],
        }
    )


def migrate(conn: sqlite3.Connection) -> None:

    if conn.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone():
        raise RuntimeError("Stop processing and drain running jobs before upgrading to v2")
    current = dict(conn.execute("SELECT * FROM app_settings WHERE id=1").fetchone())
    models: list[dict[str, object]] = []
    changes: dict[str, object] = {
        "models": models,
        "speech_setup_required": current.get("tts_provider") != "gemini",
        "credential_policy": "First configured credential retained; environment takes precedence. Extra credentials are not used.",
        "cut_tones": "Enabled at all applicable cuts"
        if any(current.get("warning_tone_" + p) for p in ("start", "middle", "end"))
        else "Off",
        "retired": [
            "Legacy classification",
            "Global free-form detection instructions",
            "Editorial non-speech removal",
            "SponsorBlock",
            "Custom unified-feed description",
        ],
        "ownership": "Unchanged",
        "speech_action": "Configure provider, model and voice in Settings > Voice; optional speech preferences are retained.",
    }

    for field in [*MODEL_FIELDS.values(), "gemini_tts_model_cascade"]:
        value = first_value(current.get(field))
        conn.execute(f"UPDATE app_settings SET {field}=? WHERE id=1", (value,))
        if value != current.get(field):
            models.append({"setting": field, "selected": value, "previous": current.get(field)})
    key = first_value(current.get("gemini_api_keys")) or first_value(current.get("gemini_api_key"))
    conn.execute(
        "UPDATE app_settings SET gemini_api_key=?, gemini_api_keys=NULL WHERE id=1", (key or None,)
    )
    conn.execute(
        """UPDATE app_settings SET
        tts_provider=CASE WHEN tts_provider='gemini' THEN 'gemini' ELSE 'unconfigured' END,
        tts_model=?, tts_voice=gemini_tts_voice,
        cut_tone_enabled=(warning_tone_start OR warning_tone_middle OR warning_tone_end),
        default_processing_workflow='complete_timeline', timeline_output_mode='strict',
        default_remove_editorial_non_speech=0, default_custom_instructions=NULL, whitelist_mode=0
        WHERE id=1""",
        (first_value(current.get("gemini_tts_model_cascade")),),
    )
    conn.execute(
        "UPDATE app_settings SET unified_feed_artwork_source='url' WHERE trim(coalesce(unified_feed_artwork_url,'')) != ''"
    )
    conn.execute("""UPDATE subscriptions SET processing_workflow='complete_timeline',
        remove_editorial_non_speech=0,
        ai_rewrite_description=(ai_rewrite_description OR append_summary),
        ai_audio_summary=(ai_audio_summary OR append_summary), append_summary=0""")
    changes["converted_jobs"] = _convert_legacy_jobs(conn)
    conn.execute("UPDATE app_settings SET v2_migration_report=? WHERE id=1", (json.dumps(changes),))


def _convert_legacy_jobs(conn: sqlite3.Connection) -> int:
    from app.core.timeline import make_snapshot

    values = dict(conn.execute("SELECT * FROM app_settings WHERE id=1").fetchone())
    count = 0
    for job in conn.execute(
        "SELECT id,episode_id,processing_snapshot FROM jobs WHERE status IN ('queued','retry_scheduled','rate_limited')"
    ).fetchall():
        sub = conn.execute(
            "SELECT s.* FROM subscriptions s JOIN episodes e ON e.subscription_id=s.id WHERE e.id=?",
            (job["episode_id"],),
        ).fetchone()
        if not sub:
            continue
        fresh = make_snapshot(resolve_subscription_row(dict(sub), values), values)
        try:
            snapshot = _convert_snapshot(fresh, job["processing_snapshot"])
        except ValueError as exc:
            raise RuntimeError(f"Invalid processing snapshot for job {job['id']}") from exc
        conn.execute(
            "UPDATE jobs SET processing_snapshot=? WHERE id=?", (json.dumps(snapshot), job["id"])
        )
        count += 1
    return count


_RECORD = TypeAdapter(dict[str, object])


def refresh_pending_snapshots(conn: sqlite3.Connection) -> None:
    """Remove known obsolete metadata from still-runnable 0023 conversions.

    The worker may reclaim an interrupted lease. Preserve all frozen values,
    including the prompt and provider, regardless of current global defaults.
    Unrecognized records remain unchanged so worker validation can reject them.
    """
    rows = conn.execute("""
        SELECT id,processing_snapshot FROM jobs
        WHERE status IN ('queued','running','retry_scheduled','rate_limited')
          AND processing_snapshot IS NOT NULL
    """).fetchall()
    for row in rows:
        try:
            data = _RECORD.validate_json(row["processing_snapshot"], strict=True)
            if data.get("migration") != "v2":
                continue
            options = _RECORD.validate_python(data.get("options"), strict=True)
            if options.get("remove_editorial_non_speech") is not False:
                continue
            del options["remove_editorial_non_speech"]
            del data["migration"]
            data["options"] = options
            validate_snapshot(data)
        except (ValidationError, ValueError):
            continue
        conn.execute(
            "UPDATE jobs SET processing_snapshot=? WHERE id=?", (json.dumps(data), row["id"])
        )
