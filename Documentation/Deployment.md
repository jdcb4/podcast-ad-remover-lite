# Moving from 2.1.1 to Lite

The preview Compose project creates a new library. For an upgrade, change the existing service during an approved maintenance window. Preserve the project, service and container names so routing, monitoring and backups keep working.

## Before downtime

- For a first migration, retain the original image and configuration on your own host until rollback is no longer needed. Select a clean Lite dev revision with green CI. Run `npm run verify:docker` and `python scripts/rehearse_lite.py` in a full checkout. The latter creates a synthetic 2.1.1 library, initializes Lite twice and reopens the snapshot with original code. No library path is accepted.
- Test the exact candidate in isolation using synthetic media and public feeds. Include long episodes, concurrent playback, AAC sources and any optional voice features. Identify unsupported formats and YouTube-only subscriptions. Historical records remain accessible. New discovery and automatic processing are RSS-only.
- Use the verified Lite image from jdcb4/podcast-ad-remover-lite or build your own from the matching revision. Pin its immutable digest. Keep the original image and configuration available. Verify disk space and recovery coverage for both volumes.
- Provide OPENROUTER_API_KEY through private deployment configuration. Keep the existing analysis endpoint and model, Gemini credentials, public URL, session secret, authentication, port 8000, network, resource limit, restart policy, /data and /media binds and MEDIA_DIR. Review the configuration diff in private.

## Upgrading an existing Lite installation

Migration `20261220_0029_access_policy` runs during database initialization. This is also a breaking change for [public API clients](API.md). Prepare clients for v2 first. Keep the pre-upgrade image, database, both storage roots and private configuration together as a recovery point. Confirm the pre-migration SQLite backup exists under `DATA_DIR/backups`. Restoring the old image alone will leave the changed database in place.

- A new installation starts with access requests disabled. An upgrade keeps the old public flow available. Check **Users & access** and turn it off if unused. Disabling requests preserves pending reviews.
- Stale account memberships and ownership are cleared. Tokens for missing users are revoked. Shared tokens and valid existing credentials remain usable. Rollback restores earlier credential state, so review orphaned accounts and block unauthorised access before reopening a restored library.
- No podcast is automatically trusted to reach the internal network. Approve each intended private source in podcast management and review the global `ALLOW_PRIVATE_FEEDS` setting before restarting scheduled jobs. Replacing the source clears its grant.
- Existing public links and GUIDs remain stable. Requests render fresh XML from stored records. Check any feed reporting an unsafe previously published identifier before cutover. Review [processing controls](PROCESSING_CONTROLS.md) for the recovery procedure.
- Only recognised obsolete metadata is removed from older queued workflow snapshots. A job with an invalid snapshot, inconsistent transcript or malformed paid result stops for review. Check its source, provider and retry history before explicitly requesting new work.

## Approved maintenance window

1. Prevent new work. Drain running, queued and retrying jobs. Record counts, feed addresses and a known playable GUID. Take a verified [online backup](RECOVERY.md).
2. Stop the original service. Preserve a consistent recovery point of /data, /media including its hidden marker, and protected configuration. Stop here if backups or the rollback image are missing.
3. Start only Lite with the same binds and PROCESSOR_ENABLED=false. Startup still migrates SQLite. Restrict access because manual actions can initiate work. Migration 20261217_0028_cloud_transcription adds transcription settings and a job request counter.
4. Check /health, SQLite integrity, counts, login, authenticated feeds, public URLs, playback with HTTP Range, artwork, storage and analysis and voice settings. Confirm OpenRouter, openai/whisper-large-v3-turbo and deepinfra.
5. Enable the scheduler with one web worker. Verify heartbeat, the first normal RSS job, audio playback, publication, notifications, monitoring and backup coverage. Record the image and recovery point.

## Rollback

On a material discrepancy stop Lite and preserve its changed files separately. Restore matching pre-cutover database and media snapshots into clean paths with the volume marker. Never combine old SQLite with newer WAL files. Restore the original pinned image, secret, environment and mappings. Check login, health, known feeds, playback, queue and monitoring. Reconcile intervening writes separately.
