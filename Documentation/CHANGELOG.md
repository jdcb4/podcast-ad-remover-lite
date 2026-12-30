# Lite changes

## Unreleased

- Keep complete MP3 frames when a small trailing fragment or padding follows the audio. Check for additional frame headers before dropping unknown data.
- Allow 30 minutes for timeline analysis by default, preserve explicit provider timeouts and correlate custom provider requests with LiteLLM call IDs.

- Keep the unpatched Pillow 13.0.0 ImageMath advisory visible as a scoped verification warning. All other Python findings continue to block verification.

- Preserve zero-duration words at the start of a transcription slice when adjacent speech supplies valid timestamps. Exclude leading point timestamps that belong to the preceding slice's overlap.

- Update the CSS build parser and the HTML parser used by browser tests after dependency audit findings.

- Recover from invalid provider timestamps by retrying only the affected audio in smaller overlapping slices. Record the timing rule and location without logging transcript text.

- Show ad report times to at most one decimal place, including saved timeline reports with their original JSON. Audio edits and exported timing data retain full precision.

- Keep public ART19, PodQuiz and numeric post identifiers stable across upgrades. Preserve playback of legacy Libsyn paths tied to a matching public episode ID.

- Move verification from GitHub Actions to `npm run verify:full`. Require local checks of the exact commit and image before promotion. Validate Docker output, isolate migration rehearsals and enforce zero outstanding quality findings.

- Apply the production annotation checks to Python tests. Share typed fixtures and browser helpers, verify playback through HTTP before and after storage cleanup, and reject malformed dependency audit data.

- Replace the public API with [v2](API.md). Update clients before upgrading. Existing valid credentials and scopes carry forward.
- Protect feed metadata and published audio, revoke deleted accounts' credentials and restrict private-network requests. Add per-podcast network grants and an access-request switch. Read the [upgrade and rollback notes](Deployment.md) for migration 0029.
- Validate processing snapshots, timed transcription results and retry caches. Make manual scheduling atomic and preserve cooldowns. Keep the last good queue visible if a refresh fails validation.
- Maintain browser scripts as strict TypeScript and check the generated assets locally. Move database access out of HTTP handlers and enforce the reviewed quality ledger.

- Rank dated audio entries newest first before applying the automatic episode limit. Preserve publisher order for ties and keep undated items in their original positions. Existing unprocessed items may now enter the queue.
- Identify Lite on media requests through redirects and serve a public robots.txt discouraging Meta-WebIndexer audio downloads.

- Accept validated APEv2 trailers (including paired Acast flags) and omit a nearly complete final MP3 frame when its payload is short by at most 32 bytes and 10%. Preserve all complete frames and log the omission. Midstream errors still stop processing.

- Verify cached media before reuse, preserve clean audio on failed narration and propagate unexpected legacy schema failures.
- Split queue, rendering, repository and web responsibilities. Add local checks for complexity, formatting, types and regressions against recorded debt.

## 0.1.0 development preview

- Start from Podcast Ad Remover 2.1.1 with original history and SQLite migration support.
- Default to hosted transcription, independent analysis and speech providers, MP3 frame editing and one supervised scheduler thread.
- Retire YouTube acquisition, GPU deployment, the original installer and local transcription dependencies from the supported build.
- Separate image targets and add offline container checks and a synthetic upgrade and restore rehearsal.
- Refresh frontend and Python dependency locks. No stable image published.
