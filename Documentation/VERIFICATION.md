# Verification

Use Python 3.11, Node 24, Docker and a full checkout. Install dependencies in an isolated environment. FFmpeg is an optional external tool for inherited regression tests. The Lite image excludes it.

```powershell
uv venv --python 3.11
uv pip install -r requirements-dev.txt
. .venv/Scripts/Activate.ps1
npm ci
npm run verify:docker
python scripts/rehearse_lite.py
```

Use a fresh temporary DATA_DIR and no real keys. Verification runs syntax checks, pytest, Tailwind, dependency audits, Docker build and the offline smoke test. The smoke checks dependency exclusions, backup, local MP3 editing, health, dashboard and static assets. The [rehearsal](Deployment.md) tests migration and rollback. Tests using local_audio_backend exercise historical adapters with test doubles. Additional paid API and long playback tests require separate fixtures.
