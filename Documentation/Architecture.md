# Lite architecture

One Python 3.11 FastAPI application owns a SQLite library, a Jinja dashboard, an RSS publisher and a supervised scheduler. Keep one Uvicorn worker per library. The scheduler uses a dedicated thread and event loop by default. Switch PROCESSOR_IN_PROCESS off for separate process isolation.

1. app/main.py initializes app/infra/database.py and watches worker health. SQLite coordinates claims, retries and cancellation.
2. app/core/processor.py polls RSS and handles one cloud episode at a time. It downloads to scratch storage and validates format before inference.
3. app/core/mp3_frames.py indexes the stream. app/core/cloud_stt.py uploads bounded slices and checkpoints successful responses.
4. app/core/timeline.py validates numbered classifications and maps them to source times. Local rules select edits. app/core/ai_services.py handles analysis and optional narration.
5. The frame editor assembles audio and cues. Each attempt stages output before committing artifact paths. app/core/publication.py serializes feed publication. Failed publication can retry without a new transcription.
6. /data holds SQLite, reports, transcripts, scratch data, artwork and RSS. Optional /media stores finished audio. Preserve both during migration.

Some inherited adapters, settings columns and regression fixtures still describe earlier libraries. Do not disable CLOUD_AUDIO in Lite. See [provider details](CLOUD_PROTOTYPE.md) and [recovery](RECOVERY.md).

## Ownership

The scheduler thread and subprocess entry points live in `app/core/scheduler.py`. Processor owns queue claims, polling, cancellation and housekeeping. EpisodePipeline coordinates one attempt. The attempt cache verifies staged input before reuse. EpisodeRenderer creates reports and assembles optional introductions in a separate file before replacing clean audio. Both audio implementations use the same edit ranges. Speech and analysis share provider errors, credentials and model selection. Timeline snapshots can resolve defaults without importing the inference client.

The web router registers feature routers. Shared Jinja filters and link helpers live in views.py. AI settings use separate immutable inputs for analysis, transcription and speech. The infrastructure package owns legacy table upgrades and the repositories for jobs, subscriptions and tokens. repository.py retains episode operations and compatibility imports. These are boundaries inside the same application. No additional process, database, runtime service or new migration is required.
