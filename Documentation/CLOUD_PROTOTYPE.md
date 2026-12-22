# Lite providers and media processing

See [setup](../README.md) for a new library and [deployment](Deployment.md) for upgrades.

| Settings page | Configuration |
|---|---|
| Transcription | OpenRouter, model `openai/whisper-large-v3-turbo`, route `deepinfra` by default. The provider slug pins the route with fallback disabled. Clearing it allows automatic routing. Other timed model IDs are accepted. |
| Transcription alternatives | Direct OpenAI `whisper-1` or `gpt-4o-transcribe-diarize`. Direct Gemini uses an audio-capable generateContent model with a structured timestamp prompt, so timing is approximate. These adapters have mock coverage only. |
| Text analysis | Existing Gemini, OpenAI, OpenRouter, Anthropic or custom OpenAI-compatible endpoint. Keep the current custom endpoint and model alias for existing installations. A gateway can have its own fallback policy. |
| Voice | Existing Gemini, OpenAI, OpenRouter or custom speech API, model and voice. Enable spoken titles or summaries separately. |

Keys are shared per provider across stages. Environment keys take precedence over database values. The worker waits for a transcription key and admits one episode at a time. Select a compatible provider and model before queuing jobs. Full model catalogs do not imply timestamp or JSON schema support.

## Compatibility and rollback

The database remains at /data/db/podcasts.db. Migration 20261217_0028_cloud_transcription adds stt_provider, stt_model and stt_route to app_settings and a separate stt_call_count to jobs. It leaves text analysis, voice, existing episode paths and feed identities intact. Existing YouTube records remain accessible but discovery, job claims and automatic retention are RSS-only. The previous schema, populated with a synthetic subscription, episode and custom analysis setting, passed migration, repeated initialization, SQLite integrity and pre-migration backup checks.

Before a real change, take an online backup using the [recovery guide](RECOVERY.md), preserve /data and any separate media volume, and retain the prior image and session secret. Startup also writes a pre-migration backup under /data/backups. Never run two workers on one library. Roll back with the previous image and a verified matching database/media snapshot while writers are stopped. Restoring an older snapshot loses intervening changes. No production database was used to qualify this build.

## Media path

- Index MP3 frames once per operation. Exclude ID3 and old seek headers. Write a new Xing frame with frame count, byte count and seek table. Copy original compressed frames, adding an empty priming frame where the MP3 bit reservoir needs earlier bytes. This is frame-level editing with roughly 26 ms resolution at 44.1 kHz. Joins may click. Chapter and artwork tags are not rebuilt in the output MP3. RSS artwork remains available. This technique is unsuitable for sensitive redaction.
- FAAD and LAME convert supported AAC-in-MP4 through a pipe once. LAME also converts short warning cues or speech to match the episode. Ordinary MP3 episode content is never decoded and re-encoded. Neither FFmpeg nor Whisper, Deno or yt-dlp is installed in this image. CRC-protected MP3, broken streams, codec changes, other containers and other MP4 codecs are outside this prototype.
- Upload multipart slices bounded by 22 MB and 20 minutes with 20 seconds of shared context. Direct Gemini uses smaller inline slices. Validate provider duration and timed output, bisect long timed-out or truncated windows and checkpoint successful slices by source hash and settings. Group words into short phrases and use exact frame offsets. For DeepInfra Turbo, retry up to three internal gaps of 12–35 seconds with three seconds of surrounding context. Insert only timed words inside the gap. Long silences or music can still produce false speech. Count retries against the 48-call limit separately from analysis and voice. This limit is not a monetary cap.
- Preserve the Complete Timeline schema, original precise timestamps and deterministic cut rules. Send compact numbered arrays and a reminder to check editorial boundaries. Cloud transcription settings are resolved per attempted job. An explicit request to reuse a transcript can override its original transcription model.

### Invalid timestamps

If a timed word or phrase runs backwards, has no positive duration or falls outside the accepted slice bounds, Lite retries that slice as two overlapping sections. Zero-duration words can attach to a preceding phrase. At the start of a slice they can instead join the first positive-duration word if ordered and less than 0.7 seconds apart. This preserves text without inventing a cut point. The warning for rejected timings identifies the rule, zero-based word or segment index, slice-relative times, source frame range and source seconds. The rejected result is never cached.

When slices overlap, the earlier slice owns the first half of the shared audio. A later slice excludes leading zero-duration words strictly before that midpoint if more speech follows. It still validates speech that crosses the boundary. New overlapping cache entries include the preceding end frame so moving the midpoint cannot hide a timing error.

This fallback also covers short final slices. Below 40 seconds a repeated timing violation stops the job for review instead of scheduling another identical upload. Timeouts and incomplete responses retain their two-minute split threshold. The 48-call job limit applies across retries. Cached results and malformed response schemas still undergo their separate strict checks.

## Full-episode trials · 17 December 2026

Two complete public RSS enclosures were fetched separately from [The Indicator](https://feeds.npr.org/510325/podcast.xml) and [Planet Money](https://feeds.npr.org/510289/podcast.xml). Test inputs were served over loopback to the real downloader inside disposable Docker containers. Timing starts with a queued job, excludes the internet download from the publisher and includes API calls, editing, warning tones and publication. Dynamic insertions can change the recording on a subsequent download.

| Test | The Indicator | Planet Money |
|---|---:|---:|
| Source duration | 607.37 s | 1,897.43 s |
| Final DeepInfra requests | 1 + 2 gap retries | 2 overlapping |
| Transcription charge | $0.002162 | $0.006385 |
| Gemini Flash Lite run | 32.09 s | 55.53 s |
| Output length | 537.10 s | 1,770.92 s |
| Earlier GPT-6 Luna run, before gap repair | 37.82 s | 71.52 s |

Both classifiers completed both jobs with the stock warning cues enabled and individual and unified RSS output. An independent FFmpeg decode of the final MP3s succeeded outside the application. The scoped free Flash gateway timed out on both original requests. The free Flash Lite gateway handled the successful Gemini tests. The production alias was preserved and was not called. Luna used the ordinary OpenRouter analysis adapter without an explicit reasoning override. The earlier synthetic Luna Medium test is separate.

Important differences observed in the trials:

- DeepInfra omitted nearly 17 s of a fundraising pitch. A 60 s DeepInfra retry still missed speech. Groq recovered it and a tighter DeepInfra slice also worked. The final Gemini edit removed 102.97–173.54 s, compared with 102.97–139.71 before repair.
- A full JSON timeline trial cut about 20 s of editorial discussion about advertising. Both compact runs ended the main Planet Money break at 235.23 s, preserving that discussion. In the final run Gemini also removed a same-episode teaser at 1289.05–1309.37 as Promo. The earlier Luna run kept it. Review more shows before unattended use. Two episodes cannot establish general accuracy.
- Compact Luna input counts went from 9,880 to 6,146 and 32,206 to 18,850 in separate attempts. The final free Gemini route recorded 8,449 and 26,435 input tokens. Actual model usage varies. The earlier [monthly cost model](CLOUD_AUDIO.md) remains a planning estimate.

## Resource trade-offs

The Linux image measured 315.4 MB of uncompressed Docker layers versus 1,337.6 MB at baseline. In the first build the running web app and idle worker used 106.9 MiB in a fresh cgroup. The two-job Gemini harness peaked at 200.1 MiB including cache under one CPU and a 256 MiB limit. That harness includes a local fixture server but excludes Uvicorn. Measure a complete busy instance with listeners before sizing a permanent installation.

| Candidate | Observed footprint or effect | Recommendation |
|---|---|---|
| Separate scheduler process | Paired trials averaged 103 MiB idle versus 61 MiB on a thread | Default to the thread for cloud audio. Monitor playback latency. |
| OpenAI Python client | About 21 MiB installed, shared by several text providers | Keep for now. An httpx implementation would need to preserve structured output, errors and usage. |
| Anthropic SDK | About 17 MiB installed, lazily imported | Optional removal if unused. |
| Artwork processing | Pillow and native libraries about 22 MiB | Retain unless willing to lose artwork validation and watermarking. |
| Notifications | Apprise about 10 MiB plus shared packages | Optional removal if unused. |
| uvloop | About 14 MiB installed | Benchmark the standard asyncio loop before removing. |
| Small media tools | About 8 MB apt layer | Keep AAC and optional voice/tone compatibility. |

Package sizes are approximate disk measurements, not additive RAM savings. Retain Python until measured under sustained playback. Go or Rust could reduce runtime overhead, but a rewrite must reproduce authentication, recovery, database migrations and publication semantics. The current tests show the desired media path already fits a small container. No alternate language runtime was benchmarked.
