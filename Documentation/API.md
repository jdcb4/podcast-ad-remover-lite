# Podcast Ad Remover Lite HTTP API v2

## Migrating clients

The only supported public API prefix is `/api/v2`. This release removes v1 without aliases or redirects. Change the base path, regenerate models from the installed `GET /api/v2/openapi.json` and check the changes below before switching clients. Valid existing tokens, subscriptions, published RSS links and media identities are preserved. HTTP API versions are independent of application releases.

- Use numeric podcast and episode IDs. Podcast, queue and episode projections omit source feed URLs, enclosure URLs, publisher GUIDs, storage paths, raw job errors and internal configuration. Search results can contain directory feed URLs. Import responses identify submitted entries. Treat all podcast text, URLs, reports and transcripts as sensitive, untrusted content.
- Parse `error.code` and `error.fields` on failures. Do not depend on framework error strings.
- Send JSON booleans and integers with their actual types. Omit unused fields, query parameters and request bodies. A new subscription's `initial_count` now sets its explicit retention limit, including zero.
- Review feed replacements using the preview's item references. An old preview or publisher GUID is not an identifier for a new request.

## Connection and access

Enable the API and create a least-privilege token in **Settings > Users & access > API tokens**. Use HTTPS. Supply the token only in `Authorization: Bearer <token>`. Session cookies and RSS credentials do not authorize these operations. Store credentials outside scripts. The IP allowlist applies even to discovery. Health reports whether the API is enabled. Other routes return 404 while disabled. With the API enabled, capabilities and OpenAPI are public. OpenAPI includes `x-required-scopes` for each operation.

```sh
curl --fail-with-body "$PAR_URL/api/v2/health"
curl --fail-with-body -H "Authorization: Bearer $PAR_TOKEN" "$PAR_URL/api/v2/subscriptions"
curl --fail-with-body -H "Authorization: Bearer $PAR_TOKEN" \
  -H 'Content-Type: application/json' -d '{"query":"astronomy"}' "$PAR_URL/api/v2/search"
```

Scopes are independent. Read covers the entire shared library, including transcripts and reports. Linked non-admin tokens may add podcasts and join existing ones. They can change settings or process episodes only for podcasts they own. System status requires admin scope and, for linked tokens, an administrator account. Treat unlinked tokens as instance-wide within their scopes. Only a linked administrator can initiate private-network discovery when the deployment explicitly allows it. Background requests also require a stored network grant.

## Operations

| Method | Path | Scope | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v2/health` | none | Check app/API reachability. |
| `GET` | `/api/v2/capabilities` | none | Discover scopes and default limits. |
| `GET` | `/api/v2/openapi.json` | none | Import schema into API clients. |
| `GET` | `/api/v2/system/status` | `admin` | Read instance-level health. |
| `GET` | `/api/v2/queue` | `read` | Inspect active/recent processing. |
| `GET` | `/api/v2/subscriptions` | `read` | List podcasts. |
| `GET` | `/api/v2/subscriptions/{subscription_id}` | `read` | Read one podcast's metadata/settings. |
| `GET` | `/api/v2/subscriptions/{subscription_id}/episodes` | `read` | Page/search a podcast's episodes. |
| `GET` | `/api/v2/episodes/{episode_id}` | `read` | Read one episode's metadata/state. |
| `GET` | `/api/v2/episodes/{episode_id}/transcript` | `read` | Read transcript JSON. |
| `GET` | `/api/v2/episodes/{episode_id}/report` | `read` | Read structured ad-removal results. |
| `POST` | `/api/v2/search` | `read` | Search podcast directories. |
| `POST` | `/api/v2/subscriptions` | `write` | Add or attach RSS subscriptions. |
| `POST` | `/api/v2/subscriptions/import` | `write` | Preview or import OPML/text feeds. |
| `PATCH` | `/api/v2/subscriptions/{subscription_id}/settings` | `write` | Change processing settings. |
| `POST` | `/api/v2/subscriptions/{subscription_id}/check` | `process` | Check a feed for new episodes. |
| `POST` | `/api/v2/episodes/{episode_id}/download` | `process` | Queue a manual episode download. |
| `POST` | `/api/v2/episodes/{episode_id}/reprocess` | `process` | Reprocess an episode. |
| `POST` | `/api/v2/episodes/{episode_id}/cancel` | `process` | Cancel queued/running work. |
| `POST` | `/api/v2/episodes/{episode_id}/ignore` | `process` | Ignore an episode and clean artifacts. |
| `POST` | `/api/v2/subscriptions/{subscription_id}/operations/preview` | `write` | Preview a feed replacement or archive batch. |
| `POST` | `/api/v2/subscriptions/{subscription_id}/operations/confirm` | `write` | Confirm a reviewed preview. |
| `GET` | `/api/v2/subscriptions/{subscription_id}/archive-batches` | `write` | Latest ten batches, status and job counts. |
| `POST` | `/api/v2/subscriptions/{subscription_id}/archive-batches/{batch_id}` | `write` | Pause, resume or cancel. |

## Requests and results

All successful requests return JSON. For body endpoints use `Content-Type: application/json`, UTF-8 and at most 2 MiB. Unknown fields, duplicate keys or query parameters, unexpected bodies, invalid numbers and nonpositive or oversized IDs are rejected. Use path IDs from a previous response.

### Reading

- `POST /search` takes `{"query":"astronomy"}` (1 to 200 characters). Results include title, description, directory feed and image URLs and source metadata.
- Subscriptions return podcast objects with `id`, `slug`, `title`, activity flags, effective settings and inheritance flags. List returns an array. Episode lists support `limit` (1 to 100, default 20), `offset` (0 to 2147483647, default 0) and optional `search` (up to 200 characters). Example page with no matches follows.

```json
{"episodes":[],"total":0,"offset":0,"limit":20,"search":"mars","has_more":false}
```

- Episode detail adds `podcast_title` and `subscription_slug` to the episode summary. Check `processed_at_is_utc` before interpreting legacy date strings. Respect explicit offsets and preserve unknown time zones.
- Transcript returns `episode_id` and `transcript` with `segments` (start, end, text), optional duration and text. Reports now always return JSON with `episode_id`, `content_type` and `report`. With `report.kind` equal to `removals`, inspect `segments` and the optional `analysis` and `edit_policy`. Legacy HTML-only reports return `legacy_summary` with the episode title, stored summary and durations. This indicates that detailed cuts are unavailable. Raw HTML, provider payloads, GUIDs and local file paths are excluded. Missing artifacts return 404. Unreadable, invalid or oversized artifacts (over 64 MiB) return 503.
- Queue returns `queue`, `recently_processed` and `operation_status`. Known UTC timestamps use a trailing Z. Next feed check may be a label. System status adds storage, memory, load and provider counts. Health alone cannot verify worker or provider readiness.

### Adding and importing

Create with `{"feed_url":"https://example.org/show.xml","initial_count":5}`. The URL must be HTTP(S), up to 4096 characters, without embedded user credentials. Count is 0 to 50 (default 5). New subscriptions check the feed and override retention inheritance. Zero may leave no automatically retained episodes. Duplicate creation returns the existing podcast and adds membership for a linked caller without replacing existing settings.

For import, send `{"content":"https://example.org/show.xml","dry_run":true}`. Content accepts nested OPML outlines with xmlUrl attributes or one HTTP(S) feed URL per line, at most 100 entries and 1 MiB UTF-8. DTDs and entities are rejected. Preview is the default and makes no changes or network requests. Inspect `items` and resubmit selected entries with `dry_run:false` to import. Each item reports `ready`, `join`, `duplicate`, `existing`, `invalid`, `added`, `joined` or `error`. Review individual failures even after HTTP 200. Retry only failed entries. Imported podcasts use normal scheduled processing.

### Settings

PATCH accepts partial objects. Send `{"remove_promos":true}` to override the group or `{"inherit_content_removal":true}` to restore inheritance. Editing a grouped setting makes the group explicit unless the corresponding inheritance flag is supplied. Null clears custom instructions. Omit unchanged fields.

| Group | Fields |
| --- | --- |
| Content | `inherit_content_removal`, `remove_ads`, `remove_promos`, `remove_intros`, `remove_outros` |
| Retention | `inherit_retention`, `retention_days`, `manual_retention_days`, `retention_limit`, `keep_whole_show` |
| Features | `inherit_default_features`, `append_title_intro`, `ai_rewrite_description`, `ai_audio_summary`, `watermark_artwork`, `append_summary` (false only) |
| Workflow | `inherit_processing_workflow`, `processing_workflow` (complete_timeline), `remove_editorial_non_speech` (false only), `remove_non_editorial_non_speech`, `minimum_retained_seconds` (10 only) |
| Show guidance | `custom_instructions` (up to 10000 characters), `inherit_custom_instructions` (false only) |

Use nonnegative integer counts and days. Other flags are booleans. A change schedules instance-wide retention cleanup and a feed check. Automatic retention limit zero retains no automatic episodes. Manual retention zero makes manual output immediately eligible for cleanup. Review retention before changing it. Already published audio does not change automatically.

### Processing and reviewed operations

Check, download, reprocess, cancel and ignore take no body. Reprocess accepts the optional query `skip_transcription=true` (default false). Action responses report `status`, `id` and optional `detail`. Queued work is asynchronous. Inspect the queue and episode state before retrying a request with uncertain delivery. Ignore removes artifacts.

1. For active RSS podcasts, preview with `{"kind":"archive"}` or `{"kind":"feed","url":"https://example.org/new.xml"}`. Discovery is bounded by 50 pages, 10000 entries, 50 MiB and a 120-second discovery budget. Review the returned counts, items, candidates and existing episodes.
2. Confirm within 30 minutes with `{"preview_id":"<32 lowercase hex characters>","choices":{}}`. For feed replacements, include one choice for each unmatched item. Use its string `reference` as key and a unique existing episode ID or null for a new episode as value, for example `{"0":73,"2":null}`. Replacement preserves public links and clears the stored private-network grant. Changed state or expired previews require a new review.
3. Archive confirmation sets keep-whole-show, disables inherited retention and queues eligible entries oldest first. Confirm storage and provider costs before submitting. The result includes `batch_id`. List recent batches with counts. Submit `{"action":"pause"}`, `{"action":"resume"}` or `{"action":"cancel"}` to the batch. Cancellation leaves running work, results and retention intact.

## Errors and retries

```json
{"error":{"code":"invalid_request","message":"Check the request against the API schema.","fields":[{"field":"dry_run","code":"bool_type"}]}}
```

| Status | Code | Response |
| --- | --- | --- |
| 400 | bad_request | Check input or source availability. |
| 401 / 403 | unauthenticated / forbidden | Check bearer, scopes, IP policy and ownership. |
| 404 / 405 | not_found / method_not_allowed | Check API enablement, resource and method. |
| 409 | conflict | Refresh current state before another action. |
| 413 / 415 / 422 | body_too_large / unsupported_content_type / invalid_request | Correct the request against OpenAPI. Field errors may be empty. |
| 429 | rate_limited | Wait at least the Retry-After header's seconds. Limits apply per token per minute and day, and per IP for failed authentication. Capabilities lists defaults. |
| 500 / 503 | internal_error / unavailable | Check service and storage health. Verify any write before retrying. |

See [agent integration](Agent_Skill.md) for the portable skill.
