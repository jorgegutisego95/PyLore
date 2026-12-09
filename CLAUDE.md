# CLAUDE.md — PyLore

PDF translator for tabletop RPG manuals (BabelDOC + Gemini/OpenAI/Anthropic) that keeps the original layout.
Python 3.11–3.12 only. Desktop app: local FastAPI server + pywebview window. Ships for Windows and Linux.

## Commands (Linux; on Windows use `.venv\Scripts\python.exe`)
- Setup:   `uv venv --python 3.12 .venv-linux && uv pip install --python .venv-linux/bin/python -r requirements-dev.txt`
- Test all: `.venv-linux/bin/python -m pytest` (~25 s, output is already quiet)
- Test one: `.venv-linux/bin/python -m pytest tests/test_<module>.py` ← use this while iterating
- Lint:    `uvx ruff check <changed files>`. Ruff is NOT in requirements or CI. The repo has 6 known findings, so leave unrelated ones alone.
- Run UI:  `.venv-linux/bin/python -m pylore --web --sin-navegador`. CLI: `python -m pylore --help`.
- Missing i18n strings: `python empaquetado/extraer_textos.py`
- Build binaries: `python empaquetado/compilar.py` (PyInstaller; slow, only for packaging work)
- Real end-to-end test (spends API quota, needs keys; only when the engine or the BabelDOC version changes):
  `TRADUCTOR_PRUEBA_REAL=1 pytest tests/test_regresion_real.py`

## Folder map
- `pylore/`: the app. Module-by-module map in `docs/ARQUITECTURA.md`. Read that, not the tree.
- `tests/`: pytest, one `test_<module>.py` per module; fixtures in `tests/conftest.py`
- `pruebas/`: manual layout-regression material (PDF, screenshots, `RESULTADOS.md`), not pytest
- `empaquetado/`: PyInstaller spec, AppImage, icon and i18n helper scripts
- `docs/`: architecture, providers, Android notes, `versiones/` release notes
- `*_PyLore.sh|.bat`: end-user launch/build/clean scripts (each one has a Linux and a Windows version)

## Rules the code doesn't show
- All user-visible text is in **Spain Spanish**, plain and without jargon, and gets an English entry in `pylore/recursos/i18n/en.json`.
  JS: `t("… {n} …", { n })`. Python: `tr("… {n} …", n=…)`, or `N_("…")` when the text is stored and shown later.
  `tests/test_textos.py` fails if a translation is missing.
- Identifiers, comments and commit messages are in Spanish. Commits use the imperative («Añade…», «Corrige…»).
- Use type hints and `pathlib`. CI runs on Ubuntu **and** Windows, so never hard-code `/` or assume POSIX.
- Tests must never spend API quota or touch the real keyring. Use the `tests/conftest.py` fixtures.
- `babeldoc==0.7.1` is pinned on purpose. Bump it only after the real end-to-end test passes.
- A release needs `docs/versiones/vX.Y.Z.md` in English and Spanish (format in `docs/versiones/README.md`), or the publish workflow fails.
- Never commit API keys, `.env`, `credenciales.json` or third-party PDFs (they're copyrighted).

## Context discipline (every session)
- **Search before you read.** Grep/Glob for the symbol, then Read only that range (`offset`/`limit`).
  Big files to never read whole: `pylore/web/estatico/app.js` (62 KB), `pylore/recursos/i18n/en.json` (37 KB),
  `pylore/motor/babeldoc_motor.py` (30 KB), `pylore/web/servidor.py` (27 KB), `pylore/trabajos.py` (24 KB).
- Never open venvs, caches, build output, logs, PDFs, screenshots, `LICENSE` or user data (`datos/`, `traducidos/`).
- **Broad exploration goes to a subagent** (Explore): codebase sweeps, "where is X used", reading `CHANGELOG`/release notes, long logs.
  Ask it for at most 10 lines with `path:line`. Keep the conclusion, not the dump.
- **Filter big output with code**: `pytest -x`, `| tail -n 40`, `grep`, `jq`, or a short script. Pass back only the rows that matter.
- **One task per session.** For unrelated work, suggest `/clear`. Past the halfway mark of a long task, suggest `/compact <goal, files touched, what's left>`.
- **Match the model to the job.** Haiku: renames, lookups, formatting, search subagents (`model: "haiku"`). Sonnet: everyday coding.
  Opus: architecture, hard debugging (BabelDOC layout, quota and retry logic), planning.

## Load only when the task needs it
- Architecture and design decisions: `docs/ARQUITECTURA.md`
- Adding or changing an AI provider: `docs/PROVEEDORES.md`
- Contributing and PR flow: `CONTRIBUTING.md`
- Release notes format: `docs/versiones/README.md`
