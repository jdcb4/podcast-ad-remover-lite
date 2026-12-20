# Podcast Ad Remover Lite

Keep your RSS server, library and editing at home. Lite sends audio to a transcription service, classifies the transcript with your chosen language model and publishes edited MP3s through individual and unified feeds.

**Development preview · 0.1.0 · use the dev branch.** Lite is the maintained successor to [Podcast Ad Remover 2.1.1](https://github.com/jdcb4/podcast-ad-remover/tree/v2.1.1). That final local-transcription release is preserved for reference. Lite has its own [Docker images](https://hub.docker.com/r/jdcb4/podcast-ad-remover-lite) and no stable release yet. Read the [migration guide](Documentation/Deployment.md) before reusing an existing library.

## Start with an empty library

From PowerShell with Docker Compose installed, run

```powershell
git clone --branch dev https://github.com/jdcb4/podcast-ad-remover-lite.git
Set-Location podcast-ad-remover-lite
$env:SESSION_SECRET_KEY = [guid]::NewGuid().ToString("N")
docker compose up -d --build
```

Open [the dashboard](http://127.0.0.1:18177). The preview uses loopback and a fresh named volume. Keep the same secret across restarts. For persistent use, supply it in a private .env based on env.example. Stop with `docker compose down` to keep the library.

1. Choose an analysis provider and model in AI settings.
2. Under [Transcription](http://127.0.0.1:18177/admin/ai/transcription), supply an OpenRouter key. Lite defaults to `openai/whisper-large-v3-turbo` pinned to DeepInfra with no provider fallback.
3. Add a public RSS feed. Review one episode and its report before importing more.

| Stage | Provider choices |
|---|---|
| Timed transcription | OpenRouter, OpenAI or Gemini |
| Classification and summaries | Gemini, OpenAI, OpenRouter, Anthropic or a compatible custom endpoint |
| Optional voice | Gemini, OpenAI, OpenRouter or custom speech API |

Audio leaves your server for transcription. Analysis receives transcript and episode context. Speech providers receive text to narrate. Check permissions and pricing before adding private feeds. Preview Compose blocks private destinations by default.

The opt-in [HTTP API v2](Documentation/API.md) replaces v1. Update [agent integrations](Documentation/Agent_Skill.md) and other clients to use `/api/v2` and its response schemas before upgrading. Published podcast feed URLs stay the same.

## Moving an existing installation

**Read the [cutover guide](Documentation/Deployment.md) before mounting existing data.** Never run two instances against one library. Preserve the public URL, session secret, database and any separate media volume.

Lite copies MP3 frames and converts supported AAC-in-MP4 with FAAD and LAME. The supported image needs no local Whisper, GPU or FFmpeg. Lite handles bounded APEv2 tags and [minor damage to the last frame](Documentation/Architecture.md#mp3-end-of-file-handling). YouTube acquisition, Ogg and unusual MP3 streams are unsupported. Review edits before relying on them. This tool cannot guarantee redaction.

[Paired trials](Documentation/CLOUD_TRIALS.md) measured 61 MiB idle and 154 MiB peak on a short episode. At 335.5 hours per month, observed rates project US$4.14 with free analysis or $6.57 with Luna Medium. Retries, speech and provider rates affect cost.

[Documentation](Documentation/PROJECT_INDEX.md) · [Security](SECURITY.md) · [Development](CONTRIBUTING.md)
