<!-- mcp-name: io.github.Tavotto/tavotto -->

<h1 align="center">Tavotto: make AI-drawn research figures publication-ready</h1>

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/Tavotto/Tavotto?label=release&color=111111"></a>
  <a href="https://github.com/Tavotto/Tavotto/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/Tavotto/Tavotto?style=flat&label=stars&color=111111"></a>
  <a href="https://pypi.org/project/tavotto/"><img alt="PyPI" src="https://img.shields.io/pypi/v/tavotto?label=PyPI&color=3775A9&logo=pypi&logoColor=white"></a>
  <a href="https://github.com/Tavotto/Tavotto/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-AGPL--3.0-111111"></a>
  <br>
  <img alt="macOS" src="https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white">
  <img alt="Linux (beta)" src="https://img.shields.io/badge/Linux%20(beta)-FCC624?logo=linux&logoColor=black">
  <img alt="Codex" src="https://img.shields.io/badge/Codex-412991?logo=openai&logoColor=white">
  <img alt="Claude Code (beta)" src="https://img.shields.io/badge/Claude%20Code%20(beta)-D97757?logo=claude&logoColor=white">
</p>

<p align="center">
  <b>English</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.zh-CN.md">简体中文</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.zh-TW.md">繁體中文</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ja-JP.md">日本語</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ko-KR.md">한국어</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.de-DE.md">Deutsch</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.png" width="100%"
       alt="The Tavotto desktop window on macOS with the layout saved to the project, panel (a) selected, and its position, size and scale in the properties column.">
</p>

**AI drew your research figure. Tavotto™ makes it publication-ready.** Tavotto is a free, open-source tool for finishing scientific figures. It opens the figure that an AI assistant or your own script already drew (matplotlib, and experimentally ggplot2), or draws one from your data file, and you change titles, legends, curves and the page layout on a canvas. The script stays untouched, your edits are saved in the project folder, and before export the figure is checked against a publication profile (font floor, column width, dpi).

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.gif" width="100%"
       alt="Walkthrough of editing inside a figure: double-click figure (a) to enter it, select the legend, drag it to a new spot, then raise its font size from 8 to 10 pt while the figure redraws.">
</p>

## Download

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="Download for macOS, Apple Silicon" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="Download for macOS, Intel" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="Download for Windows, x64" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pip-linux-and-servers"><img alt="Install from PyPI" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#using-tavotto-in-codex-plugin"><img alt="Install the Codex plugin" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta"><img alt="Install the Claude Code plugin" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>Needs <b>macOS 14+</b> on Apple Silicon, <b>macOS 15+</b> on Intel, or Windows x64 (Windows on ARM is neither built nor verified). Linux runs from PyPI (beta). What is supported is decided in one place, <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>.</sub></p>

## What it does

### Start from a data file

Pick a CSV, TSV or Excel file with **Figure from data** and Tavotto shows a few ways to plot it in one large preview. A line under the preview states what the figure was drawn from (groups, values, rows left out and why), and a short list asks only what needs your confirmation, such as whether error bars show SD, SEM or 95% CI. No figure is created until you press **Create editable figure**. With an AI connected (with Pro, Tavotto Agent by default), **Understand data** runs when you open a data file and sends the table name, column names and summary statistics to that AI; when the header is unclear, it may send a few raw lines that contain data values. **Prepare data with AI** sends the file's contents to tidy it into a table, and starts on its own for simulation trajectory, structure and log files. What each one sends, and how to turn it off: [docs/privacy.md](docs/privacy.md).

The **gallery** shows each kind of chart with sample data; pick one, then swap in your own. Beyond bars, lines, scatter and box plots, it covers specialist charts such as forest, volcano, Bland-Altman, peak-fitting, Sankey, radar, SHAP beeswarm and ridge plots. You can also add a figure from a paper and have your data drawn with the same chart type and colors. That image goes only to the AI you connected, and its values and significance marks are not copied.

### Edit inside the figure

Double-click a panel and Tavotto runs your script once and keeps the matplotlib `Figure` in memory. Pick the title, a tick, a curve, the legend or an arrow from the tree or on the canvas, then change its size, color, dash pattern or position; dragging follows the cursor, and matplotlib runs once when you let go. [What can be edited](docs/guide/editing-reference.md).

Group comparisons can carry significance marks: pick two groups, enter a P value, and the bracket and stars are drawn. You supply the P value; Tavotto runs no statistical test.

![Editing inside figure (a): the element tree on the left, the page in view with the title selected, and its content, font, size and color on the right.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.png)

### Lay out several figures on one page

Place panels on a page measured in millimeters at the size their script drew them, snap and align them, bind them into rows and grids, add (a)(b)(c) labels, and draw arrows, scale bars and zoom boxes on top. For diagrams and finishing touches the canvas also has a pen and pencil, anchor editing, pathfinder operations, gradients and clipping masks, and everything you draw exports to PDF, SVG, EPS and PNG as it looks on the canvas.

![The canvas: figures (a), (b) and (c) arranged on a 150 × 125 mm page, with (a) selected and its X, Y, W and H in millimeters on the right.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.png)

### Check and export for submission

Export writes PDF with real vector text, plus PNG, TIFF and SVG (PNG and TIFF at 300 to 1200 dpi; EPS too when you export a single figure that has a script). Alongside, the figure is checked against a publication profile at its final physical size: text under the font floor, the wrong column width, low-dpi rasters. Findings are sorted into to fix, to review, not verifiable and suggestions. They never lock the Export button; anything still unresolved is recorded in a pre-submission check report written with the files. A whole-canvas PDF carries a bookmark and a layer for each panel. [Formats, levels and profile](docs/guide/export-and-preflight.md).

**Share for review** turns a figure or a layout into a link that co-authors can open in a browser, without installing anything, to comment on individual elements. Their comments come back to the **Review** tab, where the assistant can turn them into a change plan.

![The export dialog: the whole page or each figure separately, PDF and PNG at 600 dpi, and the checks against General readability showing 1 suggestion.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.png)

### Ask your AI to change the figure, and review the plan first

Tell the assistant what to change ("move the legend to the top left, 7 pt"). It first returns a **change plan**: the revised figure and the exact changes, which you can compare before and after, uncheck item by item, and apply as one undoable step. When a request needs your script, the assistant works on a private copy, and your script is written only when you press **Apply**, once two backups are saved. Connect a ChatGPT subscription (**Continue with ChatGPT**) or a Claude subscription, an API key from DeepSeek, Kimi, Zhipu GLM, MiniMax, Alibaba Bailian, OpenAI, Anthropic and others, or any compatible custom endpoint; with [Pro](#pro), the built-in Tavotto Agent works without a key of your own. Apart from an explicit write-back, this is the only path that changes your script, and you have to start it.

The assistant's answers can be clicked and adjusted, with the result on your figure right away.

![Settings, Figure assistants: Tavotto Agent for Pro members at the top, then OpenAI, Claude, MiniMax, Z.AI and other providers, each with a Connect button.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.png)

### Let Codex or Claude Code work on your layout

Connected through the plugin or **Settings → Figure assistants → AI editors**, an agent can arrange figures, restyle and align the arrows, text and shapes on your layout, and add arrows, labels and significance brackets placed against your data. Each batch is checked before saving (inside the page, not covering data or text, within the journal's font size and line width) and appears in your open layout as one undoable step. [Setup for each assistant](docs/guide/ai-hosts.md).

### Open a script in the environment it already runs in

Tavotto looks for the conda, venv or system Python your script was written for and runs it there. A package it cannot find is named, and your own environments are never modified. From a terminal, `tavotto run -- python figure.py` attaches to figures made by the command you already use ([Beta](docs/compatibility/tavotto-run.md)).

![After running a linked script: the asset library shows fig1_kinetics.py with 1 figure generated, and the figure it produced is open on a canvas of its own, with its size and original size on the right.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.png)

### Keep the layout with the project, and go back to any earlier version

Your layout is saved into the project folder as you work, so moving or copying the folder takes the layout with it. The timeline keeps a node automatically after you pause editing (at most one every two minutes) and on export, write-back, and project open or close; ⌘S (Ctrl+S) names the current version. Compare a node with the current canvas and restore it; the state before the restore is saved too.

The **Edits** view of the timeline lists every change to the current figure with its values before and after. Any one of them can be reverted on its own, and the rest stay.

![The Timeline tab in the right column listing two named versions, "Three panels" and "Bottom row 52 mm", above an automatic one.](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.png)

### Use it in eleven languages

English, 简体中文, 繁體中文, 日本語, 한국어, Deutsch, Español, Français, Italiano, Português (Brasil) and Русский. The interface follows your system language at first, and you can change it in **Settings → General → Language**.

## Why use it

|  | Edit the script and re-run | Finish in a vector editor | Tavotto |
|---|---|---|---|
| Move a legend by 3 mm | Change a number, run, look, repeat | Drag it | Drag it |
| Knows it is a legend, not paths | In code | No | Yes: title, legend, ticks, series, colorbar |
| Edits survive the next data update | Yes | No, the hand-made layout is lost | Yes, replayed onto a fresh run |
| Several panels on a page in mm | By hand in code | Yes | Yes |
| Journal rules checked before export | No | No | Yes |

A dedicated vector editor still has the larger set of drawing tools. It does not know that the thing you clicked is a legend, and it cuts the figure off from the code that drew it.

## Pro

Everything that is free today stays free. Pro adds new features on top:

| Feature | What it does |
| --- | --- |
| **Tavotto Agent** | A built-in AI with an allowance, so you need no API key of your own |
| **Auto layout** | Arranges the figures on a page, or the plots inside one figure, in one step |
| **Style Brush** (new in 1.1) | Saves one figure's colors, lines and fonts, and applies them to other figures or the whole layout with a click |
| **Diagram drawing** (new in 1.1, early access) | Draws a whole, editable vector diagram from a topic you write, using your own AI subscription |
| **Submission check** | Checks every figure against a journal's author guidelines, adjusts what they state explicitly and saves the files to send with a report, in CMYK when the journal accepts nothing else |
| **Comment to revise** | Leave notes on a change plan's revised figure to have it redone |
| **External review** | 20 new review links a day instead of one |

Licenses, including a lifetime option, are described on [tavotto.com/premium](https://www.tavotto.com/premium/). Tavotto makes no license requests until you activate a code.

## Get started

### Desktop app in three steps

1. **Install it.** Open the `.dmg` or run the `.exe` from the buttons above. The installer carries its own Python with numpy, matplotlib, pandas, scipy, seaborn and Pillow, so you do not install Python. The download is about 230 MB on macOS (240 MB for Intel) and 200 MB on Windows.
2. **Open your figures or your data.** Drag a matplotlib script (`.py`) onto the window, open the folder that holds your figure scripts, or pick a data file with **Figure from data**. A short guided tour, run in the real workspace on an example copy, takes one figure from data to export.
3. **Edit and export.** Double-click a panel to edit inside it, arrange panels on the page, then press Export. The pre-submission check runs before anything is written.

The Windows installer and every program file it installs are code signed. While the signature is still building reputation, SmartScreen may show a prompt on first run: choose *More info → Run anyway*, or check the file against `SHA256SUMS.txt` on the release page first. More: [installation details](docs/guide/install-advanced.md).

### Use it from an AI coding assistant

With the desktop app installed, open **Settings → Figure assistants → AI editors** and press **Connect** on your editor's row.

| Assistant | With the desktop app | Without it |
| --- | --- | --- |
| Codex | Connect | [Codex plugin](#using-tavotto-in-codex-plugin) |
| Claude Code, WorkBuddy | Connect | [Plugin (Beta)](docs/guide/ai-hosts.md#using-tavotto-with-claude-code-beta) |
| Cursor, VS Code, Trae, ZCode, Claude Desktop | Connect | [Config generator (experimental)](docs/guide/ai-hosts.md#using-tavotto-from-other-ai-editors-and-clients-experimental) |
| DeepSeek Harness, MiniMax Code | Not yet | [Bundle (Beta) or config generator](docs/guide/ai-hosts.md#using-tavotto-with-deepseek-harness-beta) |

### pip, Linux and servers

```sh
pipx install "tavotto[worker]"
tavotto
```

Your browser opens at `http://127.0.0.1:5089`. It needs Python 3.10 or later; on an older Python, `uv tool install --python 3.12 "tavotto[worker]"` fetches one. `tavotto --figures <dir>` opens a figure folder directly. More (uv, SSH to a remote server, your own Python environment): [installation details](docs/guide/install-advanced.md).

In mainland China, downloads from PyPI can stall; install from a domestic mirror instead:

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## Install in an AI coding assistant

The Codex install without the desktop app's Connect button. Every other assistant, and everything beyond the commands, is in [the full reference](docs/guide/ai-hosts.md).

### Using Tavotto in Codex (plugin)

Just want AI inside Tavotto? You don't need this section: open **Settings → Figure assistants** in the app.

> **Regular users: do not clone or build this repository.** Installing from source is only for people working on Tavotto itself.

| What you want to do | What to install |
| --- | --- |
| Codex draws the figure; you keep dragging and tweaking it in the Tavotto desktop window | The Tavotto desktop app + the Codex plugin (no Python engine needed) |
| Use Tavotto's canvas, pre-submission check, editing and export tools directly inside Codex | The Codex plugin + the Tavotto Python engine |
| Change Tavotto itself | See "Contributors: developing from source" below |

#### The full Codex integration

Run these in a terminal, one at a time:

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

In mainland China, if the `pipx` line stalls, run `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/` instead.

Then **close your current Codex session and start a new one.** The plugin's skill and MCP tools do not hot-reload into a session that is already open. If you installed the engine with `pip`/`pipx`, `tavotto codex install` does the two `codex plugin` steps for you and skips what is already healthy; `tavotto codex doctor` only diagnoses.

<details>
<summary><b>Windows: plugin enabled but no tools, or only Codex Desktop (no Git, no <code>codex</code> on PATH)</b></summary>

If the plugin shows up enabled but with no tools, run `tavotto codex install`. If you only have Codex Desktop, skip the two `codex plugin` lines and let Tavotto do them. It finds the CLI bundled in `%LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe`, and when Codex cannot run `git` it downloads the plugin's release branch as a zip and checks every file against the build manifest:

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

Without the Python engine, do the same by hand in PowerShell:

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

A local marketplace has no `codex plugin marketplace upgrade`: upgrade with `tavotto codex upgrade`, or delete `$dir\Tavotto-plugin-stable` and repeat the download. Background and symptoms: [the full reference](docs/guide/ai-hosts.md) and [`codex-plugin/README.md`](codex-plugin/README.md).

</details>

In the new session you can say:

> Draw this figure with Tavotto. Run the Tavotto health check first; only draw once it is healthy, and open the result in Tavotto at the end. Do not install or upgrade any component that is already working.

The plugin installs into your local `~/.codex` configuration, so it loads only in Codex surfaces that read local plugins: the Codex CLI and the Codex desktop app. A surface that does not load local plugins (a cloud-hosted session, an IDE integration that ignores `~/.codex/plugins`) will never show the Tavotto tools; check in a terminal `codex` session first.

#### Handing off to the desktop app only

Install the desktop app plus the plugin (the two `codex plugin` commands above; the `pipx` line is not needed). When you ask Codex to "open it in Tavotto", the plugin's skill hands the figure over with its own script, which finds the CLI inside the desktop app:

```sh
python3 <plugin-dir>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

Do not tell Codex to run a bare `tavotto open` on this route: the desktop installers deliberately leave your `PATH` untouched, so that command only exists after a PyPI install. Keep the script and its output in the same directory, and prefer vector PDF.

#### Let Codex do the install

Send Codex this message, in full:

> Follow the "Using Tavotto in Codex (plugin)" section of the README exactly, as a regular-user install. Do not clone or build the source; do not run pnpm, npm, cargo, Tauri, tests, or an editable install. Install only the Codex plugin and the Tavotto engine it needs, then run the health check; when a new session is required, tell me so explicitly and stop.

## Common questions

**Can I edit a PDF that matplotlib generated?** Yes, when the script that produced it is next to it: `tavotto open figures/Fig1.pdf` matches it to the script in the same project, re-runs it and lets you edit the figure itself, not a flattened picture. A PDF with no script in its project folder can still be placed on a page, arranged, annotated and exported, but not edited inside.

**Does Tavotto change my script?** No. Edits are stored as overrides in the layout and replayed onto a fresh run. "Write back to the original file" is an explicit action, and it can be locked off per project. The optional AI assistant is the other way your script can change, and only when you ask: it shows a change plan first and writes the script only when you press Apply.

**Is my data uploaded?** No. Rendering, layout and export run on your machine. Tavotto does not upload your figures, scripts, projects or data unless you choose a feature that does, such as a review link or Tavotto Agent. If you connect an AI, your request goes to that AI, through its command-line tool or straight to its API, and nowhere else. See [Privacy](#privacy).

**Does it work with figures written by Claude, Codex or ChatGPT?** Yes. Any matplotlib script works, including seaborn and pandas plots. For agents, keep the script and its output in one folder and save the output as vector PDF; the plugin teaches the agent this shape.

**Do I need to install Python?** Not for the desktop app, which carries its own. The PyPI install needs Python 3.10 to 3.14.

**Does it work with R and ggplot2?** Experimentally. Single-panel ggplot2 figures can sit in a layout next to matplotlib figures, and their titles, axis ranges and scales, colors, bars, points, lines and error bars can be edited. It uses your own R installation, which **Run with R** finds. What is covered is listed in [`docs/support-matrix.json`](docs/support-matrix.json).

**What about plotly or Pillow figures?** They are not matplotlib objects, so they cannot be edited inside. Tavotto says so and can ask your connected AI for an editable matplotlib version as a new script, leaving the original alone.

## Privacy

Rendering, composition and export are local; Tavotto does not upload your figures, scripts, projects or data unless you choose a feature that does, such as a review link or Tavotto Agent.

On its own, Tavotto:
- checks for updates at startup and downloads new versions in the background (from GitHub Releases, or `dl.tavotto.cn` depending on your time zone);
- syncs the journal standards catalog at most once a day;
- refreshes your license once a day while Pro is activated (stopping 30 days after it expires);
- updates the Codex plugin when Codex is connected;
- checks for new review comments while you have a review link.

Anonymous usage statistics stay **off until you say yes** and never contain figures, scripts, paths or text. Diagnostics bundles are saved locally, redacted, and sent only if you confirm. Details: [docs/privacy.md](docs/privacy.md) and the [event contract](docs/analytics/telemetry-events.md). Where Tavotto keeps its files: [docs/guide/files-and-data.md](docs/guide/files-and-data.md).

The Windows installer and every program file it installs are code signed, with the maintainer's Certum code signing certificate or by the original publisher (Python, Microsoft); see the [code signing policy](docs/code-signing-policy.md). Report security issues through [private reporting](https://github.com/Tavotto/Tavotto/security/advisories/new), not a public issue.

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers how to verify a change, which boundaries the codebase keeps, and how the Contributor License Agreement works. When you open your first PR, CI will prompt you to sign online with your GitHub account at [cla.tavotto.com](https://cla.tavotto.com). When reporting a bug, **Settings → Help & diagnostics → Export diagnostics** collects what is usually needed, with keys and personal paths redacted. In the desktop app, **Help → Report an Issue** reaches the author without a GitHub account.

**Contributors: developing from source.** This is for changing Tavotto itself, never a fallback for a failed regular install (needs node and pnpm to build the interface):

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # approved fonts (not in git)
python scripts/build_frontend.py
.venv/bin/tavotto
```

## Built on Tavotto

These projects build on Tavotto's open-source code. They are maintained by their own authors, not by the Tavotto project. To list yours, open a pull request.

| Project | What it is |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | The Figure Studio runtime of OmicOS, a modified version of Tavotto |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | Scientific figure editing for Python and R |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | A ggplot2 editor that runs R in the browser through WebR |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | A local Windows workbench for research plots, with templates and Excel/CSV import |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | A local Matplotlib figure editor for battery and materials research |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | A standalone figure workbench that reuses Tavotto's editing modules |

Thanks also to everyone who has contributed code, especially [kingside33](https://github.com/kingside33) for the computational SVG charts, and to everyone who has reported an issue.

## Support the project

Tavotto is free and open source, and maintained by one person. If it saves you time, you can support its development: one-off or monthly on **Ko-fi**, or with Alipay / WeChat Pay on **爱发电** (afdian). Support is voluntary and unlocks no features; what it pays for, and the supporters wall, are on [tavotto.com/support](https://www.tavotto.com/support/).

<p>
  <a href="https://ko-fi.com/tavotto"><img alt="Support Tavotto on Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
  <a href="https://afdian.com/a/Tavotto"><img alt="在爱发电支持 Tavotto" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
</p>

### Sponsors

Supporters on the $50/month **Sponsor** tier on [Ko-fi](https://ko-fi.com/tavotto/tiers) (or the 赞助人 plan on [爱发电](https://afdian.com/a/tavotto)) appear here with their avatar, for as long as they sponsor. The image updates on its own.

<a href="https://www.tavotto.com/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Tavotto sponsors" width="720"></a>

## License

[AGPL-3.0-only](LICENSE).

Using Tavotto, modifying it and running it inside your lab are all unrestricted, and **the figures and PDFs you produce with it are entirely yours** — the license does not reach your work. The obligations apply to distribution: if you give a modified Tavotto to others, or run it as a network service for them, the corresponding source has to be available to those users.

### Contributing

Contributions are accepted under the Tavotto Contributor License Agreement, which lets you **keep the copyright in your contribution** while allowing the project to distribute it under the community license and, where applicable, under separate commercial terms. The Tavotto copyright holder(s) may offer separately licensed editions.

When you open your first pull request, CI will prompt you to sign the Individual CLA online with your GitHub account at [cla.tavotto.com](https://cla.tavotto.com). The agreement takes effect once countersigned by the rights holder. See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/legal/](docs/legal/) for details, including corporate contributions.

### Trademark

**Tavotto™** is an unregistered trademark of the Tavotto project. An open-source copyright license is not a trademark license: forks are welcome and may say they are based on Tavotto, but shouldn't present themselves as the official release. See [TRADEMARKS.md](TRADEMARKS.md).

---

If Tavotto saves you an afternoon on your next figure, consider starring the repository.
