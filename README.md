# Trio Translate

Trio Translate is a keyboard-driven translator for English, Japanese and Simplified Chinese. The original **Linux + niri** setup keeps its GTK 4 front end, floating window rule, shortcuts and settings path. Windows, macOS and other Linux desktops use a lightweight Tk front end with the same translation, OCR, speech and clipboard features, and do not require PyGObject.

On Linux+niri, highlight a word or sentence and press **Super+Shift+T** (Super is usually the Windows key). Trio opens a floating window and translates the current Wayland selection into the other two languages. If your application does not share highlighted text, copy it with **Ctrl+C**, open Trio and press **Ctrl+V**, then **Enter**. You can also open **Trio Translate** from the application launcher or run `trio-translate` for an empty editor.

On Windows and macOS, `--selection` is intentionally **not** emulated by pressing Ctrl+C for you: that would overwrite your regular clipboard. Use **Ctrl+V** / **Command+V** to paste, or use the **Screenshot** button / `--screen` to capture a region.

![Japanese text from a screen capture, with pronunciation buttons for the input and both translations](preview.png)

## Requirements and installation

Python **3.11 or newer** is required (`tomllib` is used for settings). The direct Python dependencies are listed in `requirements.txt` and `pyproject.toml`; Pillow and `jaconv` are direct dependencies, while GTK 4/PyGObject, Tk, FFmpeg, OpenCC and RapidOCR model/runtime support are documented below as platform/optional dependencies.

Keep the project folder in place while a launcher is installed. Paths containing spaces and non-ASCII characters are supported; settings and launcher files are read/written as UTF-8.

### Linux + niri (existing behavior preserved)

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
python3 install.py
```

- `install.py` patches `~/.config/niri/config.kdl` with **Super+Shift+T** (`--selection`), **Super+Shift+S** (`--screen`), the floating window rule and the existing local proxy default `http://127.0.0.1:10808` in `~/.config/trio-translate/settings.toml`.
- It validates the edited config with `niri validate`, backs up the previous file in `~/.local/state/trio-translate/`, and creates the launcher symlink `~/.local/bin/trio-translate -> <project>/launch` plus the desktop entry. It uses `slurp`/`grim` from `PATH` when available; otherwise the Arch packages are verified and extracted into `.tools/` without root.
- `python3 install.py --uninstall` removes the shortcuts, window rule, desktop entry and command, leaving source files, settings, backups and `.tools/` in place.
- `python3 install.py --dry-run` prints planned changes without modifying files.

The Linux launcher defaults to the existing GTK 4 front end (`trio.py`). `launch.py` only falls back to the Tk front end (`trio_tk.py`) when GTK/GI cannot be imported, with a clear message. GdkWayland is imported conditionally, so X11, other Wayland desktops, and GTK builds without GdkWayland can still run; the niri app ID is only set on a real Wayland toplevel.

### Other Linux desktops

Run `python3 install.py` (or `python3 install.py --dry-run` first). If no `~/.config/niri/config.kdl` exists, the installer only creates user-level files:

- `~/.local/bin/trio-translate` (symlink to this project's `launch`)
- `~/.local/share/applications/local.trio.Translate.desktop`
- `~/.config/trio-translate/settings.toml` with `proxy = ""`

It never edits desktop shortcuts or niri configuration in this mode. Add your own desktop shortcuts for `trio-translate`, `trio-translate --selection` and `trio-translate --screen` if desired. Install Tk support (`python3-tk` on Debian/Ubuntu or `tk` on Arch/Fedora) and a screenshot helper for the Tk fallback. `python3 install.py --uninstall` removes only the launcher and desktop entry.

### Windows

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
py -3 install.py
py -3 launch.py
```

- `launch.cmd` is the repository Windows launcher; `install.py` creates a user-level `trio-translate.cmd` in `%APPDATA%\trio-translate\` that uses `pythonw`/`pyw` when available to avoid a console window, falling back to `py`/`python`.
- Settings go to `%APPDATA%\trio-translate\settings.toml` with `proxy = ""` by default. No administrator rights are needed and no files are written outside user directories.
- Python from python.org includes Tk. Pillow is required for **Screenshot** (`pip install Pillow` is already in `requirements.txt`). FFmpeg `ffplay.exe` is needed for pronunciation; put it on `PATH` or set `TRIO_AUDIO_PLAYER`.
- `python install.py --uninstall` removes the user launcher and leaves settings/source files intact. `--dry-run` is supported too.

### macOS

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
python3 install.py
```

- `install.py` creates `~/Applications/Trio Translate.app` (a user-level app bundle that launches `launch.py` with the virtualenv Python or `python3`). Launching it from Finder/Spotlight does not open a Terminal window. `launch.command` in the project folder is a terminal-friendly executable entry.
- Settings go to `~/Library/Application Support/trio-translate/settings.toml` with `proxy = ""` by default. No root access is needed.
- Tk is included with the python.org installer; with Homebrew Python install `brew install python-tk`. The built-in `screencapture` handles **Screenshot**, and the built-in `afplay` handles pronunciation (FFmpeg `ffplay` is optional and can be set via `TRIO_AUDIO_PLAYER`).
- Grant **Screen Recording** permission in **System Settings > Privacy & Security > Screen & System Audio Recording** (naming varies by macOS version) before using screen capture.
- `python3 install.py --uninstall` removes the app bundle; settings and source files remain.

## Capture text from the screen

On Linux+niri press **Super+Shift+S** or click the camera/`Screenshot` button. Drag a box around a line or short paragraph and release. On Windows/macOS use the **Screenshot** button or run `launch.py --screen` / `launch.command --screen`. Trio reads the region locally with RapidOCR, then translates the recognized text. Edit the top box and press **Enter** to correct recognition errors. **Esc** cancels the capture; on Linux+niri it restores the previous window if it was open.

Screenshot selection is session-aware:

- **Linux+niri / wlroots Wayland:** `slurp` + `grim` are used first when available (the existing niri path).
- **Other Linux sessions:** X11, GNOME and KDE do not blindly invoke `slurp`/`grim` just because they are on `PATH`. Trio tries available desktop tools in order (`gnome-screenshot`, `maim`, `xfce4-screenshooter`, `spectacle`), continues after a failed candidate, treats an explicit cancellation as cancellation, and cleans up temporary PNG files. `xdg-desktop-portal` interactive capture is not invoked automatically; install one of the desktop tools if your session needs it. Errors explain which tools are missing or failed.
- **macOS:** built-in `screencapture -i` is used; screen-recording permission errors are reported clearly and temporary files are always removed.
- **Windows:** Pillow grabs all screens and a Tk overlay is shown on the Tk main thread (DPI-aware, virtual-desktop coordinates for multi-monitor setups, Esc/right-click cancels). The resulting PNG is cropped and returned before OCR runs in a worker thread. If Pillow is missing, Trio says to install Pillow instead of failing silently.

OCR and screenshot acquisition are separate, so OCR may run in a worker thread after the PNG is obtained. Screen images stay in memory on this computer; only recognized text is sent for translation, and capturing a region leaves your regular clipboard unchanged.

## Listen and repeat

Click **Speak** or press **F1** for the input, **F2** for the first result, or **F3** for the second (the GTK window also supports F1/F2/F3). To hear one word, highlight it inside that text first. Press the same button/key again to stop. Starting another voice stops the previous one.

Trio uses Microsoft Edge online voices through `edge-tts`. The TTS proxy comes from `translator.settings()` (including its `HTTPS_PROXY`/`HTTP_PROXY` handling), with the `TRIO_TTS_PROXY` environment variable as an explicit override. Only pressing a speaker/key sends text for speech. The most recent clip per row is kept in memory for quick replay; editing, starting a new translation or closing Trio clears clips.

Audio player selection:

- **Linux:** `ffplay` from FFmpeg reading MP3 data from stdin.
- **macOS:** built-in `afplay` first, then `ffplay` if installed (temporary MP3 is cleaned up).
- **Windows:** configurable `ffplay` (from `PATH`, project `.tools`, or `TRIO_AUDIO_PLAYER`); Windows paths with spaces are parsed without mangling backslashes, `CREATE_NO_WINDOW` avoids a console window, and temporary files are cleaned up.
- Set `TRIO_AUDIO_PLAYER` to override the player command on any platform (for example `TRIO_AUDIO_PLAYER="ffplay -nodisp -autoexit -f mp3 pipe:0"`). Player startup failures, timeouts and missing players include actionable hints (`ffplay`, FFmpeg or `TRIO_AUDIO_PLAYER`). No heavy audio dependency is required.

## Reverse practice and shortcuts

Start with an English sentence. Use **Use as input** (or **Alt+1** / **Alt+2**; GTK also supports Alt+1/Alt+2) to translate the Japanese answer back into English and Chinese. Sources other than English always show English first. With text containing only shared Han characters, choose Japanese or Chinese in the language selector—for example Japanese 手紙 (letter) and Chinese 手纸 (toilet paper). Machine translations and readings are study aids and can be inaccurate for names, short fragments and words with several pronunciations.

| Shortcut | Action |
| --- | --- |
| Super+Shift+T | (Linux+niri) Translate the current selection, or open the editor |
| Super+Shift+S | (Linux+niri) Drag over text on the screen to recognize and translate it |
| F1 / F2 / F3 | Play or stop the input, first result or second result |
| Enter | Translate the text in the editor |
| Shift+Enter | Insert a new line |
| Ctrl+V / Command+V | Paste at the cursor (the **Paste** button replaces the input with clipboard text) |
| Ctrl+1 / Ctrl+2 (Command+1/2 on macOS) | Copy the first or second translation |
| Alt+1 / Alt+2 | Use the first or second result as the next input |
| Ctrl+L / Command+L | Clear and return to automatic detection |
| Esc | Cancel screen selection or dismiss the window/list |

On Linux+niri the language menu is opened with **Alt+L**; in the Tk front end use the **Language** dropdown. Choosing a language with text in the editor starts a translation. GTK-only shortcuts such as Alt+L remain available in the GTK front end.

## Services, settings and privacy

Both global shortcuts on niri send text to the translation service immediately. Avoid private or sensitive text. Trio does not save a translation history. A hidden GTK process can stay alive after copying so that Wayland can serve copied text to another app; the Tk front end follows the platform clipboard conventions.

The default setting uses a keyless Google Translate web endpoint, which can change or limit requests. If Google responds with HTTP 403 or 429, Trio falls back to MyMemory for 30 minutes (only a timestamp is cached, under Trio's cache directory). MyMemory limits a query to 500 UTF-8 bytes and has an anonymous daily quota; keep fallback input short. The Google path accepts up to 4,500 characters.

Settings are read on each translation. File locations:

| Platform | Settings file | Cache / cooldown |
| --- | --- | --- |
| Linux | `$XDG_CONFIG_HOME/trio-translate/settings.toml` (default `~/.config/trio-translate/settings.toml`) | `$XDG_CACHE_HOME/trio-translate/google-limited` (default `~/.cache/...`) |
| Windows | `%APPDATA%\trio-translate\settings.toml` | `%LOCALAPPDATA%\trio-translate\google-limited` |
| macOS | `~/Library/Application Support/trio-translate/settings.toml` | `~/Library/Caches/trio-translate/google-limited` |

Data/state directories follow the same platform rules: Linux XDG (`XDG_DATA_HOME`/`XDG_STATE_HOME`, defaults `~/.local/share`, `~/.local/state`), Windows `APPDATA`/`LOCALAPPDATA`, macOS `Application Support`. Existing Linux+niri paths are unchanged.

- `provider = "auto"` enables the MyMemory fallback; `"google"` or `"mymemory"` pins a service.
- `proxy = "http://127.0.0.1:10808"` is only written by old Linux+niri installs as a fallback when niri has no HTTPS proxy variable. New Linux/non-niri, Windows and macOS installs default to `proxy = ""` (direct connection). Shell `HTTPS_PROXY`/`HTTP_PROXY` variables take priority over the settings fallback. If your network changes, update or clear the proxy value.
- `python3 install.py` never overwrites an existing settings file.

## Files, maintenance and tests

The project runs directly from the source folder: `python3 launch.py` (or `./launch`, `launch.command`, `launch.cmd`). `launch.py` dispatches to `trio.py` on Linux (default GTK, Tk fallback only if GTK/GI import fails) and to `trio_tk.py` on Windows/macOS. No packaging step or large GUI framework is added.

Run the offline unit tests from the project folder:

```sh
.venv/bin/python -m unittest discover -s tests
```

The regular tests use only synthetic/mock images, mocked audio/network and temporary directories; they do not need GI, real fonts, a display server, network or real audio. Real RapidOCR model tests are opt-in:

```sh
TRIO_RUN_OCR_TESTS=1 .venv/bin/python -m unittest tests.test_media.OcrIntegrationTests
```

Static/syntax checks:

```sh
python3 -m compileall -q .
```

To rebuild the virtual environment after a system Python upgrade, run these commands from this folder:

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
python3 install.py
```

Linux+niri installation still requires Python 3.11+, GTK 4/PyGObject, OpenCC (optional; a small simplified-Chinese table is built in), Noto CJK fonts and FFmpeg's `ffplay` for speech. The installer validates niri edits with `niri validate`, saves the original configuration in `~/.local/state/trio-translate/`, and leaves source files, `.venv`, local tools, settings and backups in place on uninstall.
