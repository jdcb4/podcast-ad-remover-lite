# Cloud audio investigation · 17 December 2026

See [the implemented RSS-only prototype and full-episode results](CLOUD_PROTOTYPE.md). The following investigation predates the self-hosting and YouTube decisions.

**Recommendation** — keep FastAPI, SQLite, the editor and RSS publisher. Move inference to APIs, copy compressed MP3 frames for the common path and make conversion an exceptional job. Ship a small core with no Whisper, CUDA or FFmpeg requirement. Provide an optional compatible media worker for installations that need full source and enhancement coverage. This is research against dev c90a97c, with no runtime, release or data migration changes.

## What the workload costs

Read-only aggregate statistics from 16 November 12:54:52 through 16 December 12:54:52 UTC (end exclusive). No production media, transcripts or episode metadata went into testing. The source URL check returned counts only.

- 419 unique first completions, 1,207,823 source seconds (335.51 hours), averaging 48 minutes. November alone had 412 and 333.51 hours. 400 exceeded 20 minutes, 92 exceeded an hour, seven exceeded two hours and the longest was 3h48m01s.
- Of those URLs, 418 contained .mp3 and one contained .m4a. This is a hint only. Probe the bytes after redirects. Current published files totalled 8.61 GB for these rows. Their size does not tell us source bitrate or actual playback traffic.
- 351 had recorded transcription time, covering 282.13 hours of source and 117.19 hours of cumulative elapsed transcription work. This is neither CPU time nor an exact billing counter. The other 68 may include reuse. The history table retains first completion and can accumulate later work. Model one pass over all sources, with $3.38 as the DeepInfra sensitivity case if only those 351 need it.
- 436 successful analysis calls reported 17,369,390 input and 3,062,908 output tokens. 117 failed calls have no usage. Provider requests and unique episodes are different populations. The free Gemini route is assumed to stay within quota. No paid failover is assumed.

USD per 30 days, raw inference before upload overlap, retries, optional voice, hosting, tax or credit charges. Rates from the [transcription catalog](https://openrouter.ai/api/v1/models?output_modalities=transcription) and [Turbo endpoints](https://openrouter.ai/api/v1/models/openai/whisper-large-v3-turbo/endpoints), checked against successful call usage where tested. Microsoft pricing is hourly. Most other listed endpoints quote seconds.

| Speech recognition | USD/hour | Free Gemini | Luna Medium proxy |
|---|---:|---:|---:|
| Local (compute excluded) | 0 | 0 | 3.27 |
| Whisper large v3 turbo · DeepInfra | 0.011988 | 4.02 | 7.29 |
| Qwen3 ASR 0.6B | 0.011988 | 4.02 | 7.29 |
| Cohere Transcribe 2 Nano | 0.029988 | 10.06 | 13.33 |
| Whisper turbo · Groq or Prime Intellect | 0.040 | 13.42 | 16.69 |
| NVIDIA Nemotron 3.5 Transcribe | 0.059985 | 20.13 | 23.39 |
| [Microsoft MAI Transcribe 2.5](https://openrouter.ai/microsoft/mai-transcribe-2.5) | 0.100 | 33.55 | 36.82 |
| Whisper-1 | 0.360 | 120.78 | 124.05 |

[Luna](https://openrouter.ai/openai/gpt-6-luna) at $0.10/$0.50 per million gives 17.36939 × 0.10 + 3.062908 × 0.50 = $3.27. This reuses Gemini counts. Medium is a reasoning setting, with no fixed token multiplier. All input at $0.125 cache-write pricing gives $3.70, or $5.23 if output including reasoning also doubles. Real totals depend on segmentation, repairs, cache hits and tokenizer. Do not send every word as a separate timeline item. Shorter segments and new gap IDs can raise both token counts and context pressure.

For 1,200-second windows with 20 seconds shared, count 1 + ceil(max(0, duration − 1200)/1180) per episode. That gives 1,213 requests and 1,223,703 seconds, $4.07 on DeepInfra. Allowing another 10% billed audio gives $4.48. With the [Standard 5.5% funding fee](https://openrouter.ai/pricing/) that is about **$4.73 with free Gemini or $10.25 with the higher Luna estimate**. Actual credit purchase minimums and plan may differ. This is a planning scenario, not a cap. A 128 kbps source would upload about 19.58 GB with overlap versus 4.89 GB at 32 kbps. At this volume avoiding a transcode costs roughly 14.7 GB of extra upstream traffic.

Speech for intros and summaries is already remote in app/core/speech.py. Zero if disabled. At an illustrative $15/M characters ([legacy pricing reference](https://developers.openai.com/api/docs/models/tts-1), deprecated), 100 characters × 419 costs $0.63, another 500 characters each adds $3.14. Meter generated characters or audio tokens according to the actual provider. Cache by normalized text, voice, model and output format.

## What the API proved

All probes used synthetic Windows speech and OpenRouter. No real episodes were uploaded. These are compatibility checks, not a word-error leaderboard.

- Pin `openai/whisper-large-v3-turbo` with `provider.only=["deepinfra"]` and fallback disabled. Use `response_format="verbose_json"`. A plain JSON control lacked segments. Request both word and segment timestamps when testing alternatives. Verify billed seconds, timing coverage and actual routing. Make price ceilings and opt-in alternatives explicit. A cheap text-only response cannot drive a cut.
- A 13.94 s synthetic radio clip produced five DeepInfra segments including an overlap. The existing timeline normalizer split that overlap at 11.59. The actual app prompt, strict schema and parser with `openai/gpt-6-luna`, medium reasoning, produced complete coverage and a valid summary. Ad-only preferences bridged the two sponsor phrases at 3.39–8.81 s. The existing FFmpeg renderer produced 8.54 s. The call used 1,291 input and 807 output tokens including 516 reasoning, costing $0.000565. This used a direct API harness, bypassing settings, queue and UI. The app needs an explicit reasoning setting passed through its frozen configuration and cache identity.
- In a separate 48 s clip with phrase slots at 12 and 30 s, DeepInfra placed the first sponsor and return words at 12.09/30.14, Groq at 12.04/30.16, MAI at 12.14/30.17, Qwen and Cohere at 12.16/30.24 and Nemotron at 12.14/30.20. Slot starts include synthetic silence and encoder delay. DeepInfra gave nine segments and Groq eight. The other four each gave one, despite useful words. Group their words by punctuation, pauses and maximum span before classification. Cohere misheard the discount code in the short clip. Prefer DeepInfra for usable boundaries at the low price, Groq as same-model control, Qwen as equal-cost challenger and MAI as a premium comparison. There is no measured podcast-quality win for the premium here.
- [OpenRouter's guide](https://openrouter.ai/blog/tutorials/transcription-on-openrouter/) documents a 25 MB multipart file limit, roughly 60 s upstream processing timeout and no URL input. It does not imply a 60 s recording limit. Repeating 32 kbps mono MP3s over base64 JSON took 5.43 s for 10 minutes and 9.88 s for 20, with final timestamps at 600/1200 and costs $0.001998/$0.003996. Clean repetitions understate difficulty. Do not infer an unlimited JSON size.

## Can the core drop FFmpeg?

**Yes for the tested MP3 path.** The current app only stream-copies a compatible MP3 when there are no cuts. Its normal editing graph trims decoded audio, resamples, concatenates and encodes MP3 again. Long local transcription also creates a full WAV and WAV chunks. These are distinct costs.

The [offline lab](cloud_audio_lab.py) copies complete frames using only Python. Tested two 20-minute synthetic stereo MP3s at 44.1 kHz, constant 128 kbps and variable quality 3. It kept [0,60), [90,580), [670,1160) and the tail from 1170. A second run extracted [65,140). Reproduce with a disposable synthetic WAV. FFmpeg below is solely a fixture generator and independent decoder.

```sh
ffmpeg -stream_loop -1 -i synthetic.wav -t 1200 -ar 44100 -ac 2 -b:a 128k -write_xing 0 -id3v2_version 0 cbr.mp3
ffmpeg -stream_loop -1 -i synthetic.wav -t 1200 -ar 44100 -ac 2 -q:a 3 -write_xing 0 -id3v2_version 0 vbr.mp3
python Documentation/cloud_audio_lab.py cbr.mp3 cbr-results
python Documentation/cloud_audio_lab.py vbr.mp3 vbr-results
ffmpeg -xerror -v error -i cbr-results/cut.mp3 -f null -
```

- No FFmpeg installed in the test container. Cuts took 0.133/0.097 s on container-local files. A separate 20-minute stereo sine benchmark took 6.4 s wall and 11.34 CPU seconds for the app's three-cut FFmpeg path, plus 3.24 s wall and 7.4 CPU seconds for mono compression. Different inputs make this directional. The offline frame copier scans once per output. Production should index once during download and use byte ranges.
- 45,938 of 45,939 frames in each input pointed into earlier audio data via the [MP3 bit reservoir](https://www.mp3-tech.org/programmer/docs/mp3_theory.pdf). Waiting for an independent frame would fail here. The experiment adds a 26.12 ms empty priming frame carrying prior reservoir bytes at each join. Audio frame payloads are copied unchanged. It is unsuitable for confidential redaction. Decoder state and timing can change at joins. A PCM comparison before adding the Xing header found differences in the first retained frame at two of three joins in both files. This needs listening tests and a guard against clicks or missing syllables.
- With the 320 kbps primer and no duration header, DeepInfra reported 30.05 and 20.74 seconds for 75-second inputs. Raw unprimed controls came close to 75. Rebuilding Xing frame and byte counts restored duration. The final lab files decoded without errors and probed at 75.024/1070.106 s. Multipart OpenRouter accepted both short files (28 segments through 75.01) and both long files (336 through 1070.06). Verify actual coverage even on HTTP 200. Never replace a missing tail with a presumed gap.
- This deliberately narrow lab expects tagless MPEG-1 Layer III without CRC. It lacks seek tables, gapless trim handling, ID3/artwork/chapter rewriting, malformed-stream recovery and other MPEG versions, sample rates and channel modes. It leaves disposable output on failure. Do not integrate it directly. Evaluate [mp3splt](https://github.com/mp3splt/mp3splt) or a small audited frame reader against the same fixtures and review licensing before choosing. Include mixed bitrates, ID3 footers, Xing/Info/VBRI, padding, seeking on clients and multiple adjacent cuts. Align intervals to decoded sample time and subtract primer and encoder delay from upload offsets. Do not count synthetic padding as an editorial gap.
- Pre-encode warning cues in matching formats. Request matching MP3 from speech APIs where possible. A mismatch in sample rate/channels, AAC in M4A, WebM/Opus from YouTube, or a request for precise subframe edits goes to a separate conversion worker. A native AAC remuxer is possible if the client accepts M4A, but preserving MP3 output from other codecs requires encoding. An optional local helper or an authenticated remote job with expiring object access can do this. Never silently drop enhancements or publish an uncut file on failure. A non-converting core alone cannot promise parity.

## Footprint and architecture choices

Docker Desktop, linux containers built from the same checkout with empty ephemeral storage, no external network at runtime. Sum of docker history layer bytes, rounded decimal MB. Idle cgroup memory.current sampled after startup and a loopback health request, single observations including cache. All returned 200. Removing dependencies for measurement leaves corresponding settings and jobs unusable.

| Build | Layers | Web + worker idle MiB | Web only MiB |
|---|---:|---:|---:|
| Current | 1,338 MB | 107.3 | 61.6 |
| Omit faster-whisper requirement | 906 MB | 107.6 | 62.2 |
| Also omit apt FFmpeg step | 448 MB | 106.9 | unmeasured |

These are cold idle observations. Model weights and active inference peaks are excluded. The 457 MB FFmpeg layer includes Debian dependencies. Deno alone adds another 95.6 MB. A separate YouTube extra could remove it and yt-dlp from RSS-only installs. Existing imports are largely lazy. Removing binaries mainly cuts download and disk use. Removing inference avoids the model working set and local inference work. Process count is the stronger idle lever.

| Design | Benefit | Cost and decision |
|---|---|---|
| Python, current two processes | Lowest parity risk. Keep worker supervisor, independent failures, Jinja UI, SQLite claims, APIs and local feeds. | First benchmark baseline. Limit to one media job and one upload, stream files with httpx and reuse clients. |
| Single Uvicorn process with lifespan scheduler | Avoid a second interpreter and resource tracker. Share immutable configuration and pools. | Preferred second experiment. Web-only figure is a lower-bound comparison. Keep SQLite leases, cancellation and restart recovery. Run blocking work off the event loop, guard against duplicate schedulers and test playback latency under load. |
| Go net/http + SQLite or Rust/Axum | Stream ranges and parse media in a compact service. Rust also suits a narrowly scoped media helper. | Prototype a helper only if Python misses targets. A rewrite must replace auth, migrations, backup, provider quotas, template semantics, imports, installer and client behavior. Language change alone does not fix media handling. Swapping FastAPI for Flask or Node alone has no measured benefit here. |
| Existing container on a small VPS | Near-zero home CPU if the entire library moves. Retains filesystem semantics and SQLite. | Adds a persistent host, storage, backups, internet exposure and migration. Keep the same media URLs and authentication. Monthly cost adds the actual hosting quote to inference. |
| Stateless edge API + queue + object storage | Zero always-on home process. Direct range playback from authorized storage, transient remote media jobs. | Largest redesign. Replace filesystem locks, SQLite transactions and atomic feed renames with idempotent jobs, versioned objects and conditional pointer updates. Keep private enclosures out of public buckets. Test client range and token expiry. |

For scale, retaining three months at 8.61 GB/month is roughly 26 GB of outputs. [R2 Standard](https://developers.cloudflare.com/workers/platform/pricing/) at $0.015/GB-month after 10 GB free gives about $0.24/month for those objects alone, before requests, compute, backups, originals or other account usage. [Announced 2027 price change](https://developers.cloudflare.com/changelog/post/2026-12-08-r2-pricing-update/) raises that component to about $0.30. Hosting is a separate decision from inference. Moving audio out of the home increases exposure of private feeds and changes deletion obligations.

## Implementation order and decision gates

1. **Prove the cloud adapter before changing the host.** Add an opt-in backend at Transcriber.transcribe. Return text and ordered finite start/end/text segments, language when available, source hash and a versioned identity covering provider, model, language, chunk strategy and normalization. Keep explicit reuse of old transcripts. Update processor.py, transcription_settings.py, settings pages and setup so CPU precision queries never import CTranslate2 in the light image. Keep the current local installation available during evaluation. Speech and summary already have remote paths. No implicit paid or local fallback.
2. **Send one bounded multipart slice at a time.** Target 20 minutes, stop before 22 MB by actual frame bytes, 20 seconds shared. At 128 kbps 20 minutes is 19.2 MB, at 192 it is 28.8 MB. Record exact source sample offsets and overlap ownership. Replace the fixed stride in ai_services.py when size or retry changes a window. Use transcript_segments.merge_chunk_segments and timeline.prepare_timeline. Split failed windows on timeout/413 down to a minimum, defer 429 with jitter, stop on authorization failures. Compare usage duration with indexed duration and flag implausible gaps, including a missing tail. Preserve true silence. Keep source originals local and stream uploads. Avoid base64 memory amplification.
3. **Bound spend and resume safely.** The existing provider_budget.py limit defaults to 12 calls shared across tasks. The longest example already needs 12 transcription calls before analysis. Use separate atomic audio-second and request limits with an overall monetary ceiling. Record billed seconds, provider, cost and retry cause. Checkpoint validated chunks by source and settings hash, recheck ownership before saving, resume only verified artifacts and reserve space for compressed slices in resource_budget.py. Preserve cancellation, atomic publication, last good feeds and the existing SQLite backup/rollback path. New storage fields would need additive migrations and pre-upgrade backups. Do not log private URLs, audio, keys or transcripts.
4. **Qualify parity.** Start with independently licensed or synthetic shows covering dynamic host reads, music, accents, ads at seams, silence, long video-derived audio and variable bitrate. Compare against marked boundaries and the current pipeline. Score missed ads, retained ad seconds, lost editorial seconds, P95 boundary error, invalid classifications, audible seams, seek accuracy, billed seconds and end-to-end cost. Compare Gemini and Luna on identical units. Require no new editorial losses on reviewed cases and no silent truncation. Exercise RSS, API, auth, reports, settings, user inheritance, paused jobs, retries, archive processing, artwork, player seeking, tones and speech. Do not use production data for candidate qualification.
5. **Measure before rewriting.** Test a single process under a proposed 128 MiB idle / 256 MiB active budget with one media job, plus a separate conversion path. Capture cgroup peak memory, CPU seconds per audio hour, temporary bytes, queue recovery after termination and playback latency during a large job. Evaluate a smaller native component only if the measured bottleneck justifies it. Keep the current publication layer until an alternative wins those tests.

No release or deployment is proposed by this experiment. Roll back the experiment by continuing to use the unchanged application. The only executable addition is the standalone lab.
