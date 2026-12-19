# Lite changes

## Unreleased

- Rank dated audio entries newest first before applying the automatic episode limit. Preserve publisher order for ties and keep undated items in their original positions. Existing unprocessed items may now enter the queue.
- Identify Lite on media requests through redirects and serve a public robots.txt discouraging Meta-WebIndexer audio downloads.

- Accept validated APEv2 trailers (including paired Acast flags) and omit a nearly complete final MP3 frame when its payload is short by at most 32 bytes and 10%. Preserve all complete frames and log the omission. Midstream errors still stop processing.

- Verify cached media before reuse, preserve clean audio on failed narration and propagate unexpected legacy schema failures.
- Split queue, rendering, repository and web responsibilities. Add local and CI checks for complexity, formatting, types and regressions against recorded debt.

## 0.1.0 development preview

- Start from Podcast Ad Remover 2.1.1 with original history and SQLite migration support.
- Default to hosted transcription, independent analysis and speech providers, MP3 frame editing and one supervised scheduler thread.
- Retire YouTube acquisition, GPU deployment, the original installer and local transcription dependencies from the supported build.
- Separate image targets and add offline container checks and a synthetic upgrade and restore rehearsal.
- Refresh frontend and Python dependency locks. No stable image published.
