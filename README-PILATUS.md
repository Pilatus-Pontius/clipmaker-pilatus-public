# ClipMaker PILATUS — portable edition

Unofficial adaptation of Andrej Hermann's [ClipMaker](https://github.com/nowoandi/clipmaker-release), MIT licence. Upstream 0.8.68 (0ca1b56255c59b87871c162299de1c50c90a5c68); original copyright and licence retained. Local PILATUS modifications support fal HappyWan, per-shot approval and budget verification, manual external frame/video handoff (Flow, Vids, ChatGPT) and tracking accepted exports. The original upstream repository is unchanged.

## Windows quick start
1. Install Python 3.11+ and FFmpeg (including ffprobe; on PATH) and Node.js for the JS pipeline.
2. In a terminal in this checkout: `python -m venv .venv`, then `.venv\Scripts\python.exe -m pip install fal-client`. Install optional audio/analysis dependencies according to upstream README.
3. Set your own project root: `.venv\Scripts\python.exe scripts\setup.py --projects "C:\ClipMaker\projects"` (choose your own folder). This writes personal settings outside the repository. See upstream README for other paths; adjust FFmpeg settings if needed.
4. Open `STUDIO.bat --pick --port 7789` (or run `.venv\Scripts\python.exe scripts\clip_open.py --pick --port 7789`). Select/create a project. The studio serves only localhost.
5. For manual external work see [PILATUS-EXTERNAL.md](PILATUS-EXTERNAL.md). For fal see [PILATUS-FAL.md](PILATUS-FAL.md): use your own FAL_KEY and optional FAL_BILLING_KEY in your environment or encrypted local storage; never commit credentials. A missing verified quote or approval blocks paid runs. No API key or personal projects are included.

The original documentation is in [README.md](README.md), pipeline in [PIPELINE.md](PIPELINE.md), and licence in [LICENSE](LICENSE).

No production projects, personal canons, API keys, account data, generated media, virtual environments or local configuration are included. This is application source, not a hosted deployment.

## Validation
The portable snapshot passed 17 fal-provider tests, 10 external-handoff tests (including the local HTTP studio), and the Windows launcher help smoke test. Tests use mocked API calls and synthetic media; no credits were spent. A real paid generation is not part of installation validation.

## Полный конвейер
[Практическая инструкция PILATUS](PILATUS-WORKFLOW.md): карта, полки, швы, профили и безопасная подготовка выпуска.
