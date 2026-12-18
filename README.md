# Trio Translate

Trio Translate is a keyboard-driven translator for **English, Japanese and Simplified Chinese**. Type or paste text and it shows translations into the other two languages, with reading hints for Japanese and Chinese. It can also translate text you have selected on Linux + niri, capture a region of the screen and recognize the text locally, copy results, and read text aloud.

On Linux, Trio uses the GTK 4 window by default when GTK 4 / PyGObject is available and falls back to the Tk window when it is not. Windows and macOS use the Tk window. All versions share the same translation, readings, screen capture, speech and clipboard features.

The repository includes Windows and macOS launchers and platform-specific paths, but the automated tests simulate platform behavior. This README does not claim that the Windows or macOS paths have been validated on real Windows or macOS hardware.

![Japanese text from a screen capture, with pronunciation buttons for the input and both translations](preview.png)

## Quick start (shortest working installation path)

You need **Python 3.11 or newer** and a graphical toolkit: GTK 4 / PyGObject or Tk on Linux, and Tk on Windows and macOS. Python from python.org includes Tk; on Linux, install Tk with your package manager if needed (for example `python3-tk` on Debian/Ubuntu). Details and package names are below.

From the project folder, the shortest way to run Trio without installing desktop launchers:

**Linux and macOS**

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
./launch
```

**Windows (PowerShell or Command Prompt)**

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.\launch.cmd
```

The quick start runs directly from the source folder and does not create application or desktop launchers. The platform sections below add niri shortcuts, desktop entries, a Windows launcher and a macOS app, and explain optional screen-capture and speech tools.

Keep the project folder in place after installing a launcher: the launchers point back to this folder. Paths containing spaces and non-ASCII characters are supported.

## Requirements and dependencies

### Python 3.11 or newer

Trio requires **Python 3.11+** and checks this when it starts. On Windows, check `py -3 --version`; if it is older than 3.11, use a specific version such as `py -3.12`. On macOS and Linux, use `python3 --version` and make sure it is 3.11 or newer.

### Python packages

Install the Python dependencies from `requirements.txt` in a virtual environment as shown in the quick start:

```sh
.venv/bin/python -m pip install -r requirements.txt
```

On Windows use `.venv\Scripts\python -m pip install -r requirements.txt`.

`pyproject.toml` records the same project metadata and dependencies; `requirements.txt` is the file used by the commands in this README. The packages cover translation readings (`pykakasi`, `pypinyin`, `ipadic`, `fugashi`, `jaconv`), local text recognition (`rapidocr`, `onnxruntime`), online speech (`edge-tts`) and Windows screen capture (`Pillow`). No account or API key is needed.

### Graphical toolkit

- **Linux (GTK window, recommended on Linux + niri):** install GTK 4 and PyGObject with your system package manager. On Debian/Ubuntu these are `python3-gi` and `gir1.2-gtk-4.0`. Creating `.venv` with `--system-site-packages` lets Trio see these system packages.
- **Linux (Tk window, fallback):** install Tk support, for example `python3-tk` on Debian/Ubuntu or `tk` on Arch/Fedora. Trio uses the Tk window with a message if GTK 4 / PyGObject cannot be loaded.
- **Windows:** use Python from python.org, which includes Tk. If Tk is missing, reinstall Python with Tcl/Tk support.
- **macOS:** the python.org installer includes Tk. With Homebrew Python, run `brew install python-tk`.

### Optional external tools

- **Screen capture:** `slurp` and `grim` on niri/other Wayland sessions, or a desktop tool such as `gnome-screenshot`, `maim`, `xfce4-screenshooter` or `spectacle` on other Linux desktops. macOS uses the built-in `screencapture`; Windows needs no extra capture program beyond `Pillow` from the Python requirements.
- **Speech playback:** FFmpeg's `ffplay` on Linux and Windows; macOS uses the built-in `afplay` first, with `ffplay` optional.
- **Traditional to Simplified Chinese conversion (optional):** the MyMemory fallback can use the `opencc` command when installed (or the path set in `OPENCC_BIN`); a small built-in table is used otherwise.

## Linux + niri

### Install

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

System packages for the preferred experience: GTK 4 / PyGObject, `slurp` and `grim` for the screen shortcut, and FFmpeg (`ffplay`) for speech. Tk (`python3-tk`) is useful as a fallback if GTK cannot be loaded. Noto CJK fonts are recommended so Japanese and Chinese text displays cleanly.

Run `install.py` with `--dry-run` first to print planned changes without modifying files.

`install.py` does the following on Linux + niri:

- Patches `$XDG_CONFIG_HOME/niri/config.kdl` (default `~/.config/niri/config.kdl`) with **Super+Shift+T** (`--selection`), **Super+Shift+S** (`--screen`), and a floating window rule for Trio. It validates the edited file with `niri validate` before replacing the original, preserves other bindings, and saves a backup of the previous file in `$XDG_STATE_HOME/trio-translate/` (default `~/.local/state/trio-translate/`).
- Uses `slurp` and `grim` from `PATH` when available. If either is missing, it tries to download and verify Arch packages into `.tools/` (this needs `pacman`, `curl` and `bsdtar`). On non-Arch systems, install `slurp` and `grim` with your package manager before running the installer.
- Creates the launcher `~/.local/bin/trio-translate` as a link to `<project>/launch` and the desktop entry `$XDG_DATA_HOME/applications/local.trio.Translate.desktop` (default `~/.local/share/applications/local.trio.Translate.desktop`).
- Creates `$XDG_CONFIG_HOME/trio-translate/settings.toml` only if it does not already exist, with `proxy = "http://127.0.0.1:10808"` as the existing local fallback.
- Refuses to overwrite unrelated files at those launcher locations. If it cannot find the niri `binds {` section, it leaves the niri configuration unchanged.

### Launch

- Select text in any application and press **Super+Shift+T** (Super is usually the Windows key). Trio opens the floating window and translates the current Wayland selection into the other two languages.
- If an application does not share highlighted text, copy it with **Ctrl+C**, open Trio, paste with **Ctrl+V**, and press **Enter**.
- Press **Super+Shift+S** to select a screen region, recognize the text locally and translate it.
- Open **Trio Translate** from the application launcher, or run `trio-translate` for an empty editor.
- From the project folder, `./launch` starts Trio directly. `trio-translate --selection` and `trio-translate --screen` start the corresponding workflows.

The Linux launcher uses the GTK 4 window by default. If GTK 4 / PyGObject cannot be loaded, it prints a message and uses the Tk window instead.

### Uninstall

```sh
.venv/bin/python install.py --uninstall
```

This removes the shortcuts and floating window rule from `config.kdl` (validating and backing up the change first), the desktop entry, and `~/.local/bin/trio-translate`. It leaves the project files, `.venv`, local `.tools/`, settings, and backups in place.

## Other Linux desktops

### Install

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

If no niri configuration exists at `$XDG_CONFIG_HOME/niri/config.kdl` (default `~/.config/niri/config.kdl`), the installer only creates user-level files:

- `~/.local/bin/trio-translate` (a link to `<project>/launch`)
- `$XDG_DATA_HOME/applications/local.trio.Translate.desktop` (default `~/.local/share/applications/local.trio.Translate.desktop`)
- `$XDG_CONFIG_HOME/trio-translate/settings.toml` (default `~/.config/trio-translate/settings.toml`) if missing, with `proxy = ""` (direct connection)

It never edits desktop shortcuts or niri configuration in this mode. Add your own shortcuts for `trio-translate`, `trio-translate --selection` and `trio-translate --screen` in your desktop settings if desired. `--dry-run` prints planned changes without modifying files.

For the best experience, install GTK 4 / PyGObject or Tk, plus one screen-capture tool for your desktop:

- **Wayland / wlroots sessions:** `slurp` and `grim` are tried first when available.
- **X11, GNOME and KDE/Plasma:** Trio tries `gnome-screenshot`, `maim`, `xfce4-screenshooter` and `spectacle` in that order. Install at least one. Interactive `xdg-desktop-portal` capture is not called automatically.
- **Speech:** install FFmpeg (`ffplay`).

### Launch

- Open **Trio Translate** from the application launcher, or run `trio-translate` in a terminal.
- From the project folder, run `./launch` (or `.venv/bin/python launch.py`).
- On Linux, `--selection` tries to read the current primary selection (highlighted text) and translate it; if no selection is available, copy and paste instead.
- `--screen` starts region capture immediately.

Trio uses the GTK 4 window when GTK 4 / PyGObject is available; otherwise it prints a message and uses the Tk window. On Linux, install `python3-tk` (Debian/Ubuntu) or the equivalent Tk package if you want the fallback.

### Uninstall

```sh
.venv/bin/python install.py --uninstall
```

This removes only `~/.local/bin/trio-translate` and the desktop entry. Settings, project files, `.venv` and `.tools/` remain.

## Windows

### Install

Make sure `py -3 --version` reports Python 3.11 or newer (use `py -3.12` or another installed version if needed). In PowerShell or Command Prompt:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python install.py
```

`--dry-run` prints planned changes without modifying files.

`install.py` creates the user-level launcher `%APPDATA%\trio-translate\trio-translate.cmd` and, if missing, `%APPDATA%\trio-translate\settings.toml` with `proxy = ""`. The launcher uses `pythonw` / `pyw` when available to avoid a console window, falling back to `py` / `python`. It prefers the project's `.venv\Scripts\pythonw.exe` when present, so installing the Python requirements into `.venv` ensures the launcher finds them. No administrator rights are needed, and the installer refuses to overwrite an unrelated file at the launcher location.

### Launch

- From the project folder, run `.\launch.cmd` (or double-click it).
- For console output while troubleshooting, run `.venv\Scripts\python launch.py`.
- Run the installed launcher `%APPDATA%\trio-translate\trio-translate.cmd`.
- `--selection` does not simulate Ctrl+C on Windows. It opens Trio and asks you to paste with **Ctrl+V**. Use **Screenshot** or `--screen` for screen capture.
- `--screen` starts region capture immediately.

Windows requires Tk (included with the python.org installer). The Python requirements include `Pillow`, which is used for Windows screen capture; if it is missing, Trio shows a clear message asking you to install Pillow. Local OCR uses `rapidocr` and `onnxruntime` from the requirements. For speech, install FFmpeg and make `ffplay.exe` available on `PATH` or in the project's `.tools\` folder, or set `TRIO_AUDIO_PLAYER`. Temporary audio files are cleaned up.

### Uninstall

```powershell
.venv\Scripts\python install.py --uninstall
```

This removes `%APPDATA%\trio-translate\trio-translate.cmd`. Settings and source files remain.

## macOS

### Install

Make sure `python3 --version` reports Python 3.11 or newer. Use Python from python.org (Tk included) or, with Homebrew Python, run `brew install python-tk` first.

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

`--dry-run` prints planned changes without modifying files.

`install.py` creates the user-level app bundle `~/Applications/Trio Translate.app`. The bundle runs `launch.py` using the project's `.venv/bin/python` when present, otherwise `python3`. No root access is needed. It also creates `~/Library/Application Support/trio-translate/settings.toml` if missing, with `proxy = ""`.

`launch.command` in the project folder is a terminal-friendly launcher script; run `./launch.command` from the project folder. `--screen` starts region capture immediately.

### Launch

- Open `~/Applications/Trio Translate.app` from Finder or Spotlight.
- From the project folder, run `./launch.command` or `./launch`.
- `--selection` does not simulate Command+C on macOS. It opens Trio and asks you to paste with **Command+V**. Use **Screenshot** or `--screen` for screen capture.

macOS needs Tk support: included with the python.org installer, or `brew install python-tk` for Homebrew Python. Screen capture uses the built-in `screencapture` tool; grant **Screen Recording** permission in **System Settings > Privacy & Security** (the exact label varies by macOS version, such as **Screen & System Audio Recording**) before using screen capture. Permission errors are reported clearly, and temporary files are removed.

Speech uses the built-in `afplay` player first, with `ffplay` as an optional fallback if installed. You can also set `TRIO_AUDIO_PLAYER` to another player command.

### Uninstall

```sh
.venv/bin/python install.py --uninstall
```

This removes `~/Applications/Trio Translate.app`. Settings and source files remain.

## First run

1. Start Trio from the quick start or a platform launcher. With the Linux + niri **Super+Shift+T** shortcut, the highlighted text is filled in and translated automatically; otherwise you get an empty editor. There is no account or sign-in step.
2. Type or paste text, then press **Enter** in the editor or click **Translate**. Use **Shift+Enter** for a new line. The input limit is 4,500 characters.
3. The language selector starts at **Detect automatically**. If the text uses only characters shared by Japanese and Chinese, choose **Japanese** or **Chinese** manually; for example, Japanese 手紙 means “letter” while Chinese 手纸 means “toilet paper”. Choosing a language while text is already present starts a translation.
4. Two result panels show translations and readings. For a non-English source, English is always shown first. Japanese results include hiragana and romaji readings; Chinese results include pinyin readings. The input's own reading is shown when available. The header shows which service was used (`Google Translate` or `MyMemory`).
5. Use **Copy**, **Speak**, or **Use as input** on a result. **Use as input** (or **Alt+1** / **Alt+2**) translates that result back as the new input; for example, start with an English sentence, use the Japanese result as input, and get English and Chinese results.
6. If you started from the quick start without running `install.py`, no settings file is required: Trio uses a direct connection and the automatic provider choice. See [Settings and proxy](#settings-and-proxy) for the file format and locations.

Machine translations and readings are study aids and can be inaccurate, especially for names, short fragments, ambiguous characters and words with several pronunciations.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| **Super+Shift+T** | (Linux + niri, when installed) Translate the current selection, or open Trio to paste |
| **Super+Shift+S** | (Linux + niri, when installed) Select a screen region to recognize and translate |
| **F1 / F2 / F3** | Play or stop the input, first result or second result |
| **Enter** | Translate the text in the editor |
| **Shift+Enter** | Insert a new line |
| **Ctrl+V / Command+V** | Paste at the cursor (the **Paste** button replaces the input with clipboard text) |
| **Ctrl+1 / Ctrl+2** (`Command+1` / `Command+2` on macOS) | Copy the first or second translation |
| **Alt+1 / Alt+2** | Use the first or second result as the next input |
| **Ctrl+L / Command+L** | Clear the input and return to automatic detection |
| **Esc** | Cancel screen selection, or close the window |

On Linux + niri, the GTK window opens the language menu with **Alt+L**; in the Tk window use the **Language** dropdown.

Command-line flags:

| Flag | Effect |
| --- | --- |
| `--selection` | On Linux, try to translate the current primary selection. On Windows and macOS it does not copy or paste for you, so use Ctrl+V / Command+V. |
| `--screen` | Start a region capture as soon as Trio opens. |

## Capturing text from the screen

Use the **Screenshot** button (the camera icon in the GTK window), the Linux + niri **Super+Shift+S** shortcut, or the `--screen` flag. Drag a box around a line or short paragraph and release. Trio recognizes the text locally and fills the input, then translates it. Edit the input and press **Enter** to correct recognition errors. Press **Esc** to cancel; on Windows, right-click also cancels. Cancelling closes the window if Trio was started just for capture; on Linux + niri it restores an open Trio window if there was one.

Screen capture tools by platform:

- **Linux + niri / wlroots Wayland:** `slurp` and `grim` are tried first when available. Install them with your package manager; the Linux + niri installer can also set them up from verified Arch packages into `.tools/`.
- **Other Linux sessions:** on X11, GNOME and KDE/Plasma, Trio does not use `slurp`/`grim`; it tries `gnome-screenshot`, `maim`, `xfce4-screenshooter` and `spectacle` in order. If one candidate fails, the next is tried. Cancellation stops the search, and temporary PNG files are cleaned up. Interactive `xdg-desktop-portal` capture is not called automatically, so install one of these tools if your session needs it. If no tool works, the error message lists what was missing or failed.
- **macOS:** the built-in `screencapture` picker is used. Grant **Screen Recording** permission in **System Settings > Privacy & Security** first; permission errors are reported clearly, and temporary files are removed.
- **Windows:** `Pillow` (installed by `requirements.txt`) captures the screens and Trio shows a selection overlay that works across monitors and high-resolution displays. **Esc** or right-click cancels. If Pillow is missing, Trio shows a message asking you to install it instead of failing silently.

Text recognition happens on your computer with RapidOCR. The screenshot is not uploaded; only the recognized text is sent to the translation service, and capturing a region leaves your regular clipboard unchanged. If recognition fails, try selecting a tighter region closer to the text.

## Speech

Click **Speak** or press **F1** for the input, **F2** for the first result, or **F3** for the second result. To hear one word, highlight it inside that text first. Press the same button or key again to stop. Starting another voice stops the previous one.

Trio uses Microsoft Edge online voices through `edge-tts`, so speech needs an internet connection. Text is sent for speech only when you press a speaker button or F key. The speech proxy is `TRIO_TTS_PROXY` if set; otherwise it uses the same proxy as translation. The most recent audio clip for each row is kept in memory for quick replay; editing, starting a new translation, or closing Trio clears the clips.

Audio playback:

- **Linux:** `ffplay` from FFmpeg. Install FFmpeg and make `ffplay` available; FFmpeg is not installed by `pip`.
- **macOS:** the built-in `afplay` player is preferred, with `ffplay` as an optional fallback if installed. Temporary MP3 files are cleaned up.
- **Windows:** `ffplay.exe` from `PATH` or the project's `.tools\` folder; temporary files are cleaned up.
- **Any platform:** set `TRIO_AUDIO_PLAYER` to override the player command, for example `TRIO_AUDIO_PLAYER="ffplay -nodisp -autoexit -f mp3 pipe:0"`. Quote paths that contain spaces.

If no player starts or the player is missing, Trio shows a hint about installing FFmpeg or setting `TRIO_AUDIO_PLAYER`.

## Settings and proxy

Trio reads settings each time it translates, so edits take effect on the next translation. If the file is missing, the defaults are `proxy = ""` and `provider = "auto"`.

| Platform | Settings file | Limit cache / cooldown |
| --- | --- | --- |
| Linux | `$XDG_CONFIG_HOME/trio-translate/settings.toml` (default `~/.config/trio-translate/settings.toml`) | `$XDG_CACHE_HOME/trio-translate/google-limited` (default `~/.cache/trio-translate/google-limited`) |
| Windows | `%APPDATA%\trio-translate\settings.toml` | `%LOCALAPPDATA%\trio-translate\google-limited` |
| macOS | `~/Library/Application Support/trio-translate/settings.toml` | `~/Library/Caches/trio-translate/google-limited` |

Other user-level data and state directories follow the same platform rules: Linux uses `$XDG_DATA_HOME` / `$XDG_STATE_HOME` (defaults `~/.local/share` and `~/.local/state`), Windows uses `%APPDATA%` / `%LOCALAPPDATA%`, and macOS uses `~/Library/Application Support` / `~/Library/Caches`. Existing Linux + niri paths are unchanged.

Example `settings.toml`:

```toml
# Fallback when the desktop has no HTTPS_PROXY. Use "" for direct access.
proxy = ""
# "auto" allows MyMemory when Google is rate limited. Or use "google" or "mymemory".
provider = "auto"
```

- **`provider`:** `"auto"` (default) uses Google Translate first. If Google responds with HTTP 403 or 429, Trio falls back to MyMemory and remembers that fallback for 30 minutes by writing a timestamp to the cache file (no text is stored). `"google"` pins Google Translate and does not fall back; `"mymemory"` pins MyMemory. The service in use is shown in the window header.
- **Service limits:** the default Google Translate web endpoint is keyless, can change, and can limit requests. The editor accepts up to 4,500 characters. MyMemory accepts one short paragraph of up to 500 UTF-8 bytes and has an anonymous daily quota; keep fallback input short. If the quota is reached or the phrase is too long, Trio shows an error.
- **`proxy`:** used as a fallback when no proxy environment variable is set. `HTTPS_PROXY` / `HTTP_PROXY` (or the lowercase forms) take priority over the settings value. A new Linux + niri install writes `proxy = "http://127.0.0.1:10808"` as the existing local fallback; new installs on other Linux desktops, Windows and macOS write `proxy = ""` (direct). If your proxy is at a different address, edit the value; clear it for a direct connection.
- **Existing files:** `install.py` never overwrites an existing `settings.toml`. If the file is malformed or `provider` has an invalid value, Trio reports `Check trio-translate/settings.toml for invalid settings.`
- **Speech:** speech uses the same proxy unless `TRIO_TTS_PROXY` is set to a different value (or to an empty value for a direct connection).

## Privacy

- Your input text is sent to the translation service shown in the header: Google Translate by default, or MyMemory when selected or used as the automatic fallback. Both are external services.
- On Linux + niri, **Super+Shift+T** sends the selected text to the translation service immediately; **Super+Shift+S** sends recognized text after you finish the capture. Avoid using these shortcuts with private or sensitive text.
- Screen images are processed locally on your computer. Only the recognized text is sent for translation, temporary image files are cleaned up, and capturing a region does not change your regular clipboard.
- Speech sends text to Microsoft Edge online voices only when you press a speaker button or F1/F2/F3. The audio clip is kept in memory only until you edit, translate again, or close Trio.
- Trio does not save a translation history or require an account or API key. It stores only your settings file and the `google-limited` timestamp file used for the 30-minute fallback.
- On Linux + niri, the GTK window can remain running hidden after you copy a result so that Wayland can serve the copied text to another application. It does not translate or send text while hidden and exits when another application takes over the clipboard.

## Troubleshooting

- **“Trio Translate requires Python 3.11 or newer”** — Install Python 3.11+ and recreate `.venv` with that interpreter, then install `requirements.txt` again.
- **“Trio could not load a GUI toolkit” or “Tk is unavailable”** — On Linux install GTK 4 / PyGObject (`python3-gi`, `gir1.2-gtk-4.0` on Debian/Ubuntu) or Tk (`python3-tk`). On Windows reinstall Python with Tcl/Tk support. On macOS use the python.org installer or `brew install python-tk`. If Trio prints that GTK is unavailable and uses the Tk window, that is expected fallback behavior.
- **Missing Python module or `ModuleNotFoundError`** — Install the requirements with the same Python that starts Trio. The installed Windows launcher and Unix launchers prefer the project's `.venv`; keeping `.venv` in this folder avoids mixing interpreters. If you upgraded Python, recreate `.venv` and reinstall the requirements.
- **A launcher stops working after moving the project** — Keep the project folder in place. If you move it, remove the old launcher and run `install.py` again from the new location.
- **`--selection` does not paste on Windows or macOS** — That is intentional; Trio does not press Ctrl+C for you because it would replace your clipboard. Copy the text yourself, open Trio, and press Ctrl+V / Command+V. On Linux, copy and paste if the application does not share its primary selection.
- **Screen capture finds no tool** — Install `slurp` and `grim` on niri/other Wayland sessions, or one of `gnome-screenshot`, `maim`, `xfce4-screenshooter`, `spectacle` on other Linux desktops. On macOS grant Screen Recording permission. On Windows make sure the requirements (including Pillow) are installed. The error message lists the tools that were missing or failed.
- **Recognition fails or says no text was found** — Drag a tighter box closer to the text and try again. Make sure `rapidocr` and `onnxruntime` are installed from `requirements.txt`.
- **Speech cannot be loaded** — Speech needs an internet connection to Microsoft Edge voices; check your connection and proxy (`TRIO_TTS_PROXY` or `settings.toml`), and make sure `edge-tts` is installed from the requirements.
- **Speech cannot start or finds no audio player** — Install FFmpeg and put `ffplay` on `PATH` (Linux/Windows) or set `TRIO_AUDIO_PLAYER`. On macOS `afplay` is built in. Check your audio output and volume.
- **“Couldn't reach …” or proxy errors** — Check your internet connection and proxy. The Linux + niri default `http://127.0.0.1:10808` only works if a proxy is running there; change or clear `proxy` in `settings.toml`, or set `HTTP_PROXY` / `HTTPS_PROXY` as needed.
- **Google requests are limited, or MyMemory rejects the text** — With `provider = "auto"`, a Google 403/429 response falls back to MyMemory for 30 minutes; pinned providers do not fall back. MyMemory accepts only a short paragraph up to 500 UTF-8 bytes and has a daily quota.
- **Invalid settings error** — Check that `settings.toml` is valid TOML and that `provider` is `"auto"`, `"google"` or `"mymemory"`.
- **Linux + niri installer cannot patch the configuration** — It requires a recognizable `binds {` section and a working `niri validate` command. If either fails, it leaves `config.kdl` unchanged. Run with `--dry-run` first, and restore a backup from `$XDG_STATE_HOME/trio-translate/` if needed.
- **“Unrelated launcher at …”** — A file at the launcher path was not created by Trio, so the installer left it unchanged. Inspect it and remove it manually only if you are sure it is not needed.
- **Linux + niri installer cannot fetch `slurp`/`grim`** — Install `slurp` and `grim` with your system package manager first. The automatic fallback requires Arch's `pacman`, `curl` and `bsdtar`.
- **Trio window still running after closing on Linux + niri** — If Trio owns the clipboard, it may stay hidden so another Wayland application can paste the copied text. It exits when another application takes over the clipboard.

## Tests

Run the offline unit tests from the project folder.

Linux and macOS:

```sh
.venv/bin/python -m unittest discover -s tests
```

Windows:

```powershell
.venv\Scripts\python -m unittest discover -s tests
```

The regular tests use synthetic images, simulated capture tools, mocked audio and network calls, and temporary directories. They do not need GTK/PyGObject, real fonts, a display server, network access, or real audio. Reading tests are skipped if the optional reading packages are not installed.

Real local OCR model tests are opt-in and need Pillow, RapidOCR, and a CJK-capable font:

```sh
TRIO_RUN_OCR_TESTS=1 .venv/bin/python -m unittest tests.test_media.OcrIntegrationTests
```

On Windows PowerShell:

```powershell
$env:TRIO_RUN_OCR_TESTS = "1"
.venv\Scripts\python -m unittest tests.test_media.OcrIntegrationTests
```

A basic syntax check is also available:

```sh
.venv/bin/python -m compileall -q .
```

On Windows use `.venv\Scripts\python -m compileall -q .`

The test suite simulates platform-specific paths, launchers, capture tools, audio and network behavior. It does not validate real Windows or macOS behavior on actual hardware.
