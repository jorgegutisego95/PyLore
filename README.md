<p align="center">
  <img src="docs/images/portada.png" alt="PyLore — RPG manual translator for any language" width="820">
</p>

<p align="center">
  <a href="https://github.com/jorgegutisego95/PyLore/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/jorgegutisego95/PyLore/actions/workflows/tests.yml/badge.svg"></a>
  <a href="https://github.com/jorgegutisego95/PyLore/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/jorgegutisego95/PyLore?label=release"></a>
  <a href="LICENSE"><img alt="AGPL-3.0 license" src="https://img.shields.io/badge/license-AGPL--3.0-blue"></a>
  <img alt="Python 3.11–3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB">
  <img alt="Windows, Linux and macOS" src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux%20%7C%20macOS-555">
  <a href="https://ko-fi.com/jorgegutisego95"><img alt="Buy me a coffee on Ko-fi" src="https://img.shields.io/badge/Ko--fi-buy%20me%20a%20coffee-FF5E5B?logo=ko-fi&logoColor=white"></a>
</p>

<p align="center">
  <strong>English</strong> · <a href="README.es.md">Español</a>
</p>

**PyLore** translates tabletop role-playing game manuals in PDF **from any language into any language**, **faithfully and completely**: nothing is summarized or left out, and the layout, tables, images and page numbering are preserved. You pick the target language; PyLore detects the source language by itself. It works with your own **Google Gemini**, **OpenAI (ChatGPT)** or **Anthropic (Claude)** API key and runs in a simple desktop window, no terminal needed.

---

## Contents

- [Features](#features)
- [Languages](#languages)
- [Screenshots](#screenshots)
- [Installation](#installation)
- [Getting started](#getting-started)
- [Quotas and costs](#quotas-and-costs)
- [Glossary](#glossary)
- [Command line](#command-line)
- [Development](#development)
- [How it works](#how-it-works)
- [Privacy and security](#privacy-and-security)
- [Support PyLore](#support-pylore)
- [License](#license)

## Features

- **Any language to any language.** Choose the target in **Translate into**; the source language is detected automatically, or you can set it yourself.
- **Faithful, complete translation.** Strict instructions written for RPG manuals keep proper names, dice notation (`1d20`, `2d6+3`), stat abbreviations and numbers intact, and follow each language variant (for example, *vosotros* in Spanish from Spain).
- **Italics and tables are translated too.** The [BabelDOC](https://github.com/funstory-ai/BabelDOC) engine rebuilds every page and also translates italic text and table contents.
- **Three AI providers**, each through its official SDK. The reasoning level is configurable and the model list is fetched live from each provider's API.
- **Quota-proof:**
  - **Fallback models:** if the main model runs out of quota, the next one takes over.
  - **Automatic waiting:** if every model runs out, the translation resumes by itself when the quota renews.
  - **Chunked translation:** every finished chunk of pages is saved, so nothing is lost or paid for twice.
- **Side-by-side preview** of the original and the translation while it is being translated.
- **Completeness check:** flags pages with untranslated text, truncation or unresolved markers.
- **Job queue:**
  - Page progress, time remaining, pause, reorder, instant cancel and retry.
  - Request estimate before starting.
- **Glossary** editable from the app, with terms per target language.
- **Scanned PDFs:** local OCR (RapidOCR), without sending images anywhere. Only text pages are translated; the original text is removed keeping the page background, and the translation is written on top, keeping each paragraph's colour and bold type, in a serif or sans-serif face to match the original. Covers, maps and illustrations are left as they are.
- **Keeps the typography:** the translation uses the original font (or the closest one installed on your computer), at its size, and keeps bold text. When you add a PDF, PyLore checks whether its fonts have every letter of the target language; if one doesn't (it would leave invisible letters), it tells you and lets you pick a replacement among the complete fonts on your computer, ordered from most to least similar, each with a sample. If you don't choose, it uses the most similar one.
- **Retranslate a selection:** in the preview, select the text that didn't come out right and click **Retranslate the selection**; you can add notes ("the table looks wrong because…") and the page is translated again following them.
- **Keys in the system keyring** (Credential Manager on Windows, GNOME Keyring or KWallet on Linux). They are never shown or written to the log.
- **Interface in English or Spanish**, switchable from the top-right corner (it follows your system language by default).
- **Low usage:** paragraphs are grouped into as few requests as possible and reasoning stays low, so the free tiers go a long way (10 pages: 71 → 18 requests).
- **Desktop app** with its own window, a Windows installer or portable version, and a Linux AppImage.

> The screenshots below show the Spanish interface.

## Languages

**Target language** (chosen in **Translate into**):

| | | | |
|---|---|---|---|
| Spanish (Spain) | Spanish (Latin America) | English | French |
| German | Italian | Portuguese (Portugal) | Portuguese (Brazil) |
| Catalan | Galician | Basque | Dutch |
| Polish | Russian | Ukrainian | Japanese |
| Simplified Chinese | Traditional Chinese | Korean | |

**Source language:** detected automatically. Japanese, Chinese, Korean, Russian, Ukrainian and Greek are recognized by their script; English, French, German, Italian, Portuguese and Spanish by their vocabulary. You can also set it by hand.

- Translated PDFs carry the language code in their name: `Manual-es.pdf`, `Manual-pt-br-bilingue.pdf`, `Manual-ja.pdf`…
- CJK fonts are used automatically for Chinese, Japanese and Korean.
- Right-to-left languages (Arabic, Hebrew…) are not available yet, because the layout engine does not typeset them correctly.

## Screenshots

| Translate | Settings and providers |
|---|---|
| ![Translate tab](docs/images/traducir.png) | ![Settings](docs/images/ajustes.png) |

![Side-by-side preview](docs/images/vista-previa.png)

## Installation

### Windows
Two options, both from the [latest release](https://github.com/jorgegutisego95/PyLore/releases/latest). The installed one keeps your data in your user folder; the portable one keeps it next to `PyLore.exe`. API keys are kept in Windows Credential Manager and work in both.

- **Installer** (`PyLore-x.y.z-Windows-x64-Setup.exe`): run it. It installs for your user only (no administrator needed) into `%LOCALAPPDATA%\Programs\PyLore`, adds PyLore to the Start menu (and to the desktop if you tick it) and can be removed from *Settings → Apps*. Uninstalling keeps your settings and translations. **Settings → Import translations from the portable version** copies the data of a portable folder you choose.
- **Portable** (`PyLore-x.y.z-Portable-Windows-x64.zip`): extract it wherever you like and open `PyLore.exe` inside the `PyLore` folder. Settings, history, glossary and translations stay in that folder, so you can carry it on a USB stick. If it finds data from the installed or an older version, it offers to move it here (also from **Settings → Migrate translations from the installed or older versions**). The folder must be writable; otherwise PyLore uses your user folder.

PyLore isn't code-signed yet, so Windows SmartScreen may warn you the first time: **More info → Run anyway**.

### Linux
1. Download `PyLore-x.y.z-x86_64.AppImage` from the [latest release](https://github.com/jorgegutisego95/PyLore/releases/latest).
2. Make it executable (*Properties → Permissions → Allow executing*, or `chmod +x PyLore-*.AppImage`).
3. Double-click it.

### macOS (Apple Silicon, macOS 14 or later)
1. Download `PyLore-x.y.z-macOS-arm64.zip` from the [latest release](https://github.com/jorgegutisego95/PyLore/releases/latest) and open it: you get `PyLore.app`.
2. Drag `PyLore.app` to *Applications*.
3. The first time, macOS blocks it because it isn't signed with a paid Apple developer account: open it once, then go to *System Settings → Privacy & Security* and click **Open Anyway**. From then on it opens normally.

> On first launch PyLore downloads its layout models and fonts (~300 MB). After that it starts in a few seconds.

### Updating
Every time you open PyLore and a new version is out, a notice at the top offers **Download now** and **Later** (which hides it until next time; you can turn the notice off in **Settings** or check yourself in **Help → Check for updates**). The download shows its progress in that same bar and is checked against the SHA-256 published on GitHub. When it finishes, PyLore asks **Do you want to update now?**: **Yes** closes, installs and reopens it; **Later** installs it by itself the next time you open PyLore. Nothing to delete or set up again: your settings, keys, glossary, history and translations are kept.

- **Linux:** the new AppImage replaces the old one under the same name (shortcuts keep working). The AppImage's folder must be writable.
- **macOS:** when PyLore closes, the new `PyLore.app` takes the place of the old one and opens. The folder holding it (usually *Applications*) must be writable by your user.
- **Windows:** the installed copy downloads the new installer and runs it by itself once PyLore closes. With the portable one, a console window opens ("PyLore is updating; it will open as soon as the update finishes"), waits for PyLore to close, copies the new version over the program folder (leaving portable-mode data alone) and opens it again. If the folder isn't writable (for example under *Program Files*), PyLore sends you to the download page.
- **From source:** you're told about it, but you update with `git pull`.

### From source
You need [uv](https://docs.astral.sh/uv/). On **Linux** double-click `pylore.sh`; on **Windows**, `pylore.bat`. The first run installs Python 3.12 and the dependencies, then opens the app.

## Getting started

1. The first time you open PyLore a **wizard** appears. Choose a provider, click **Open the keys page**, create a key, paste it and click **Check and save**. (If the interface is in Spanish, switch it to English with the **EN** selector at the top right.)
2. Drag one or more PDFs into the window, or choose a folder.
3. Pick the target in **Translate into**. Leave the source on **Detect automatically**.
4. Want to try first? Type the pages in **Try only some pages** (for example `1-2`) **before** adding the PDF. They are the PDF file's pages, not the printed numbers. The job card says whether it will translate "all pages" or "only pages…".
5. Click **👁 Preview** to compare while it translates.
6. When it finishes, **save** the translated or bilingual PDF and review the **completeness check**.

| Provider | Where to create the key |
|---|---|
| Google Gemini | <https://aistudio.google.com/apikey> |
| OpenAI (ChatGPT) | <https://platform.openai.com/api-keys> |
| Anthropic (Claude) | <https://platform.claude.com/settings/keys> |

> Each provider bills its API **separately** from its chat subscriptions (ChatGPT Plus, Claude Pro, Google AI Pro…).

## Quotas and costs

- Every job shows a **request estimate** before it starts.
- In **Settings → If the quota runs out** you can order **fallback models** (from any provider) and choose whether PyLore **waits** for the quota to renew or **stops**.
- Finished work is cached and saved per chunk: retrying or resuming does not spend requests again.
- Gemini **free tier** keys have very low daily limits (for example, 20 requests per day on some models). For long manuals, enable billing on the Google Cloud project your key belongs to.

## Glossary

In the **Glossary** tab you define equivalents the AI must always use (`hit points → puntos de golpe`). Each term says which target language it applies to, so you can keep `hit points → puntos de golpe` (Spanish) and `hit points → pontos de vida` (Brazilian Portuguese) side by side.

PyLore also reads a `glossary.csv` placed next to your PDFs, in the format `source;translation;language`. The third column is optional; without it, the term applies to Spanish.

```csv
hit points;puntos de golpe
hit points;pontos de vida;pt-BR
saving throw;jet de sauvegarde;fr
```

## Command line

```bash
python -m pylore                                  # open the app
python -m pylore manual.pdf --paginas 1-2         # quick test (into Spanish)
python -m pylore manual.pdf --destino pt-BR       # into Brazilian Portuguese
python -m pylore manuel.pdf --destino en          # French (detected) into English
python -m pylore folder/ -r --salida mono         # a whole folder
python -m pylore manual.pdf --modelo gemini-4-hydrogen --razonamiento medium
python -m pylore --help
```

## Development

```bash
uv venv --python 3.12 .venv-linux
uv pip install --python .venv-linux/bin/python -r requirements-dev.txt
.venv-linux/bin/python -m pytest                   # tests
.venv-linux/bin/python -m pylore --navegador       # interface in the browser
```

- **Build:** `./pylore.sh build` on Linux or `pylore.bat build` on Windows, from a terminal in the PyLore folder. They delete leftovers from previous builds, run the tests and leave only the final files in `dist/`: the AppImage, or on Windows the portable `.zip` and the installer (the installer needs [Inno Setup 6](https://jrsoftware.org/isdl.php); `--sin-instalador` skips it). Under the hood they run `python packaging/build.py` (`--help` for options).
- **Clean up the computer:** `./pylore.sh clean` on Linux or `pylore.bat clean` on Windows. It lists what PyLore has left behind (data, engine cache, Python environment, shortcuts and old versions) with its size and asks group by group before deleting. It never touches your PDFs or their translations; API keys are only removed if you ask. `--simular` shows what it would delete without deleting anything.
- **GitHub Actions** uses the same script to build the AppImage, the Windows portable zip and installer, and the Mac app on every `v*` tag (see [`.github/workflows`](.github/workflows)).
- **Real regression test** (spends quota): `TRADUCTOR_PRUEBA_REAL=1 pytest tests/test_regression.py`.
- Read [CONTRIBUTING.md](CONTRIBUTING.md) before proposing changes. The code and its documentation are written in Spanish.

## How it works

```mermaid
flowchart LR
    UI[PyLore window<br/>HTML + JS] -- local HTTP --> API[FastAPI<br/>127.0.0.1]
    API --> Queue[Job queue<br/>chunks · resume]
    Queue --> Engine[BabelDOC<br/>layout and typesetting]
    Engine --> LLM[LLM translator<br/>rate limit · retries · fallback]
    LLM --> G[Gemini]
    LLM --> O[OpenAI]
    LLM --> A[Claude]
    Queue --> Check[Completeness<br/>check]
```

More detail (in Spanish) in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/PROVIDERS.md](docs/PROVIDERS.md).

## Privacy and security

- The server only listens on `127.0.0.1` and rejects requests from other websites (`Host` check and an anti-CSRF header).
- Keys are stored in the system keyring. They are never shown in the interface or written to the log.
- Only the text to translate is sent, and only to the AI provider you choose. OCR runs locally.
- To report a security issue, see [SECURITY.md](SECURITY.md).

## Support PyLore

PyLore is free and open source, and I work on it in my spare time. If it has saved you some work, you can buy me a coffee on [Ko-fi](https://ko-fi.com/jorgegutisego95). Giving the repository a ⭐, reporting bugs or sharing it with your gaming group helps a lot too.

## License

PyLore is distributed under the **GNU Affero General Public License v3.0** ([LICENSE](LICENSE)), the license of BabelDOC, which is bundled in the executables. If you distribute PyLore or a modified version, you must also offer its source code.

PyLore is not affiliated with Google, OpenAI or Anthropic. Only use it with manuals you have the right to translate.
