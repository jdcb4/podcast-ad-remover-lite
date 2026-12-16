# Cloud audio trials, 17 December 2026

Keep Python and the existing SQLite library. Use the thread in the [cloud prototype](CLOUD_PROTOTYPE.md) for lower idle memory. Keep the current prompt and free Gemini settings. Luna Medium is worth considering for shows with editorial material embedded in promotions. A longer, independently labelled sample would be needed to justify changing the default.

## One home server

Four fresh offline Linux containers ran the same cloud image in thread, process, process, thread order. Each had one CPU, 256 MiB, a fresh database and one Uvicorn worker. A loopback fixture replayed the Short Wave transcript and Luna labels with 1.5 seconds of delay per API call. The app downloaded the 14.26 MB MP3 from its audio route, processed it, rendered cue tones and published RSS. During processing a client repeatedly requested bytes 16384 through 81919 with 50 ms between responses. All 308 returned HTTP 206 and 65,536 bytes.

| Scheduler | Idle MiB | Peak MiB | After MiB | Requests | Median ms | p95 ms | Max ms | CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Thread | 63.15 | 158.41 | 143.92 | 78 | 5.51 | 16.26 | 34.12 | 1.887 |
| Process | 103.45 | 193.36 | 179.04 | 78 | 5.42 | 8.19 | 15.10 | 1.695 |
| Process | 103.48 | 192.36 | 178.54 | 75 | 5.19 | 7.28 | 2549.84 | 1.666 |
| Thread | 59.65 | 149.68 | 135.48 | 77 | 5.56 | 23.23 | 29.23 | 1.878 |

Average idle fell from 103.5 to 61.4 MiB and peak from 192.9 to 154.0 MiB. Cgroup memory includes filesystem cache, test endpoints and client. CPU includes client and fixture activity from observing processing through 300 ms after completion. No CPU improvement was measured. The thread shares the interpreter and crash risk. Set `PROCESSOR_IN_PROCESS=false` for isolation. No schema change is required.

A final thread smoke run after guarding shutdown before startup published successfully with 59.4 MiB idle and 149.68 MiB peak. All 58 requests passed, p95 was 25.93 ms and one took 1.99 seconds. Both modes had occasional stalls. Before sizing a permanent deployment, repeat with long episodes, concurrent listeners and an external load generator to isolate client pauses. A single short fixture cannot establish a safe memory limit.

## Paired API trials

14 public English episodes across 11 shows, 17,898 seconds (4.97 hours). One additional publisher rejected the download. Each episode used OpenRouter Whisper Large v3 Turbo pinned to DeepInfra once, with 39 uploads in total. Both models received the same compact timeline and default preferences. The free Gemini Flash Lite test route went through LiteLLM. Its alias does not establish the exact model revision serving the production account. Luna used OpenRouter `openai/gpt-6-luna` with medium reasoning and required parameter support.

Use the cloud prompt with timeline.prepare_timeline, source_message, strict schema, parse_response and apply_preferences. Allow one validation retry. The second prompt asked for named products in reasons, explicit splits around listener stories and preservation of editorial introductions. All 56 classifications produced valid summaries. Gemini needed one extra request in each pass. Medians include validation retries. Gemini ran serially and Luna had two concurrent clients.

| Model and prompt | Requests | Median seconds | Total seconds cut | Marked seconds cut out of 1,256 | Analysis USD |
|---|---:|---:|---:|---:|---:|
| Free Gemini, current | 15 | 4.1 | 1,617 | 1,247 | 0 |
| Luna Medium, current | 14 | 23.5 | 1,509 | 1,256 | 0.0360 |
| Free Gemini, revised | 15 | 5.1 | 1,522 | 1,224 | 0 |
| Luna Medium, revised | 14 | 15.8 | 1,502 | 1,241 | 0.0335 |

The 28 current-prompt outputs were rendered with the MP3 frame editor. All passed independent FFmpeg decoding with errors treated as fatal. FFmpeg served only as an external test tool. This checks decodability. Seam audibility and speech quality were not listener-rated.

### What the cuts actually removed

- On The Indicator, Gemini cut 376-474 seconds, including the listener's rental-car dispute outcome at 435-459. Luna ended at 426 and kept the update, though its cut started earlier. The revised Gemini prompt kept the update but missed the newsletter pitch.
- Gemini missed the closing invitation on the guest preview and a short pitch in The end of Friday night. Luna caught both. The revised Luna prompt lost a Life Kit membership appeal. Revised Gemini removed a same-episode 99% Invisible teaser and labelled two transitions in The Daily as promotions.
- The review used 25 selected interior intervals from transcript inspection after seeing outputs. Sum the intersection of final cut ranges with each interval. The sample heavily weights Today Explained. Timing gaps, ambiguous host material and unmarked errors remain. These are spot checks, with no blind reference labels, no general accuracy estimate and one run per prompt.

| Episode or topic | Reviewed ad or promotion intervals in source seconds |
|---|---|
| 99% Invisible, Ferry Tales | 1692-1703 |
| More or Less, night sky | None marked |
| The Daily, E.P.A. rollbacks | None marked |
| The Indicator, burial costs | 408-425 |
| Life Kit, job search | 136-168, 1186-1201 |
| Planet Money, economic indicator | 1244-1270 |
| Freakonomics Radio, What Now? preview | 607-612 |
| Short Wave, science to watch | 3-49 |
| The Sporkful, chocolate | 35-62, 574-591, 1126-1154, 1182-1190, 1738-1749 |
| Up First, G20 | 771-794 |
| Today Explained, Nolan Wells | 61-129, 888-1089 |
| Today Explained, Europe swings right | 61-118, 869-987, 995-1020 |
| Today Explained, Broke but still buying stuff | 1-68, 581-682, 1251-1377, 1888-1893 |
| Today Explained, The end of Friday night | 61-119, 730-890, 1591-1595 |

### Cost for this workload

Reported transcription cost was $0.061414. Both Luna passes together cost $0.069472. Total reported cost was **US$0.131**. Scaling one current-prompt pass by 335.51 / 4.972 hours gives **$4.14/month with free Gemini** or **$6.57/month with Luna Medium** including $2.43 for analysis. Excludes optional speech, funding fees, taxes and extra reprocessing. This sample averaged 21 minutes versus the library's 48 minutes. Longer context, speech density, reasoning use, routing and free quotas can change costs. See [monthly volume and alternate rates](CLOUD_AUDIO.md) for the broader model.

## Long episode rehearsal

Lite 27b71d9 processed a synthetic three-hour 173 MB MP3 on one CPU. Three clients made repeated 64 KiB range requests during the job. The offline fixture supplied local timed transcription results for ten slices and a synthetic analysis response. The real downloader, queue, frame editor and RSS publisher ran. Both trials published successfully.

| Memory limit | HTTP 206 responses | Median ms | p95 ms | Maximum ms |
|---|---:|---:|---:|---:|
| 256 MiB | 484 | 15 | 57 | 2664 |
| 512 MiB | 464 | 17 | 60 | 597 |

The 512 MiB trial sampled up to 115 MiB anonymous memory and 380 MiB file cache. Total cgroup memory approached the limit in both runs. Do not infer a safe hard cap from these results. The client and fixture ran inside the container. These tests exercise local capacity, not real provider latency, quality, context limits or cost. Preserve the current memory limit at cutover and measure representative workloads before reducing it.
