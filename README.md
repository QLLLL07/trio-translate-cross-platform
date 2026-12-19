# Trio Translate

Trio Translate is a keyboard-driven translator for **English, Japanese and Simplified Chinese**. Type or paste text and it shows translations into the other two languages, with local reading hints for Japanese and Chinese. It can also capture a region of the screen and recognize text locally, copy results, and read text aloud. Global shortcuts can open Trio, translate the text selected in another app, or translate a screen region. It runs on **Windows, macOS and Linux** with the Tk window as the common interface; on Linux, GTK 4 is an optional front end.

Translation uses online services (Google Translate and MyMemory) by default. If you install the optional offline Argos Translate backend and matching language packages, you can also translate completely offline. Speech uses system voices when available (macOS `say`, Windows PowerShell SAPI, Linux `espeak`/`espeak-ng`), with Microsoft Edge TTS as an optional online voice. User-selectable **Auto**, **Online**, **Local** and **Off** modes let you control both.

![Japanese text from a screen capture, with pronunciation buttons for the input and both translations](preview.png)

## Install the packaged app (no Python, Git or admin rights)

Prebuilt, per-user packages are published from the official repository
<https://github.com/QLLLL07/trio-translate-cross-platform> on its `latest`
release channel, built from the `main` branch. The installers download the
prebuilt package, verify its SHA-256 checksum, install into your user folder and
need **no Python, Git, compiler, account or administrator/root rights**.

Supported packages: **Windows x86_64**, **macOS Apple Silicon and Intel**, and
**Linux x86_64**. Other architectures (Windows ARM64 or 32-bit x86/ARM, Linux
arm64/armv7/riscv64 and other non-x86_64 targets, and 32-bit macOS) are not
built; the installers and updater report a clear unsupported-architecture
error instead of downloading a mismatched package. Packaged builds always use
the Tk window; GTK 4 remains the optional Linux source front end.

**Linux and macOS** — copy and run:

```sh
curl -fsSL -o /tmp/trio-install.sh \
  https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.sh
sh /tmp/trio-install.sh
```

**Windows x86_64** — in a normal (non-administrator) PowerShell prompt:

```powershell
$u = "https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.ps1"
$f = Join-Path $env:TEMP "trio-install.ps1"
Invoke-WebRequest -UseBasicParsing $u -OutFile $f
powershell -NoProfile -ExecutionPolicy Bypass -File $f
```

Linux installs to `~/.local/share/trio-translate/app` (or
`$XDG_DATA_HOME/trio-translate/app`) with an application-menu entry and
`~/.local/bin/trio-translate`; macOS installs `~/Applications/Trio Translate.app`
and its background shortcut login item; Windows installs under
`%LOCALAPPDATA%\Programs\TrioTranslate\app` with a Start Menu shortcut and the
per-user shortcut startup entry. Existing settings, hotkeys, cache and user
files are preserved. The default macOS build is unsigned and not notarized
unless maintainers configure Apple credentials; see
[docs/INSTALL_UPDATE.md](docs/INSTALL_UPDATE.md)
for the actual Gatekeeper first-launch steps, uninstall commands, network
recovery, platform limits and the maintainer release process.

Both interfaces have a visible update entry (**Check for updates** in Tk,
**Update** in GTK). The updater checks the `latest` channel, shows the current
and target versions, downloads and verifies the matching platform package, and
uses a local helper script after Trio exits to swap versions and restart.
Settings, hotkeys and user data are kept, and a failed switch restores the
older version with an actionable error. See
[docs/INSTALL_UPDATE.md](docs/INSTALL_UPDATE.md#updates).

## Quick start from source

Use this section if you are developing Trio or running it directly from a
checkout with Python installed. End users should use the packaged installer
above.

You need **Python 3.11 or newer** and a graphical toolkit: Tk on Windows, macOS and Linux (GTK 4 / PyGObject is optional on Linux). Python from python.org includes Tk; on Linux install Tk with your package manager if needed (for example `python3-tk` on Debian/Ubuntu).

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

`requirements.txt` installs the core translation and reading packages plus Pillow for Windows screen capture. Optional features can be added to the same `.venv`:

```sh
# Online Edge TTS speech and local screenshot OCR
.venv/bin/python -m pip install edge-tts rapidocr onnxruntime
# Offline translation backend (then install language models as shown below)
.venv/bin/python -m pip install argostranslate
```

On Windows use `.venv\Scripts\python -m pip install ...` for the same commands.

Packaged builds do not use these manual commands: they include `pip` and a
runtime installer for the allowlisted optional features listed under
[Optional features and runtime downloads](#optional-features-and-runtime-downloads).

The quick start runs directly from the source folder and does not create application or desktop launchers, login items or global shortcuts. The platform sections below add desktop entries, a Windows launcher, a macOS app, per-user background shortcut service startup on supported platforms, and explain optional screen-capture and speech tools.

Keep the project folder in place after installing a launcher: the launchers point back to this folder. Paths containing spaces and non-ASCII characters are supported.

## Requirements and dependencies

### Python 3.11 or newer

Trio requires **Python 3.11+** and checks this when it starts. On Windows check `py -3 --version`; if it is older than 3.11, use a specific version such as `py -3.12`. On macOS and Linux use `python3 --version`.

### Python packages

Install the core requirements in a virtual environment as shown in the quick start:

```sh
.venv/bin/python -m pip install -r requirements.txt
```

On Windows use `.venv\Scripts\python -m pip install -r requirements.txt`.

`requirements.txt` and `pyproject.toml` record the same core metadata and dependencies. The core packages cover local reading hints (`pykakasi`, `pypinyin`, `ipadic`, `fugashi`, `jaconv`) and Windows screen capture (`Pillow`). `pyproject.toml` also declares optional extras: `offline` (Argos Translate), `speech` (Edge TTS), `ocr` (RapidOCR and ONNX Runtime), `gtk` (PyGObject on Linux) and `all`. No account or API key is needed.

### Graphical toolkit

- **Windows and macOS:** use the Tk front end. Python from python.org includes Tk. On macOS with Homebrew Python, run `brew install python-tk`.
- **Linux (Tk, always available fallback):** install Tk support, for example `python3-tk` on Debian/Ubuntu or `tk` on Arch/Fedora.
- **Linux (GTK 4, optional):** install GTK 4 and PyGObject with your system package manager. On Debian/Ubuntu these are `python3-gi` and `gir1.2-gtk-4.0`. Creating `.venv` with `--system-site-packages` lets Trio see these system packages. If GTK cannot be loaded, the launcher prints a message and uses the Tk window.

### Optional external tools

- **Offline translation:** the optional Python package `argostranslate` plus at least one language package installed through Argos. Packaged builds can install the `argostranslate` runtime through the optional-feature installer; language models remain a separate explicit step and Trio never downloads models automatically.
- **Local speech:** `espeak-ng` or `espeak` on Linux, built-in `say` on macOS, and Windows PowerShell SAPI on Windows. These need no extra cloud service.
- **Online speech:** `edge-tts` from the optional extras (or the packaged runtime installer), plus an audio player: FFmpeg's `ffplay` on Linux/Windows, macOS built-in `afplay`, or another player set with `TRIO_AUDIO_PLAYER`.
- **Screen capture:** `slurp` and `grim` on niri/wlroots Wayland sessions, or `gnome-screenshot`, `maim`, `xfce4-screenshooter` or `spectacle` on other Linux desktops. macOS uses built-in `screencapture`; Windows uses Pillow from the core requirements.
- **Local text recognition:** the optional OCR packages `rapidocr` and `onnxruntime` (installable through the packaged runtime installer or `pip` in a source checkout). Without them, translation, readings and speech still work and screen capture shows an install hint.
- **Selection translation helpers:** Windows/macOS use built-in clipboard and input APIs (macOS selection capture needs Accessibility permission). On Linux, Tk reads X11 PRIMARY directly; `wl-clipboard` (`wl-paste`) on Wayland and `xclip`/`xsel` on X11 provide extra fallbacks. Global hotkeys on Linux/X11 use the system `libX11`; Windows and macOS use built-in system APIs.
- **Traditional to Simplified Chinese conversion (optional):** MyMemory results can use the `opencc` command when installed (or the path set in `OPENCC_BIN`); a small built-in table is used otherwise.

### Optional features and runtime downloads

Packaged Trio builds do not require a system Python. They bundle `pip` and
expose this fixed allowlist of optional features to the app's settings:

| Feature | Packages | Notes |
| --- | --- | --- |
| Local OCR | `rapidocr==3.10.1`, `onnxruntime==1.32.0` | Local screenshot recognition |
| Online speech | `edge-tts==7.4.2` | Edge TTS voices; an audio player is still needed |
| Offline translation runtime | `argostranslate>=1.9` | Runtime only; language models are a separate step |

In the Tk window, click **Settings** to see each feature group with its
description, package requirements and **Installed** / **Not installed** status.
Select one or more groups and click **Install selected**; checkboxes start
unchecked and nothing is downloaded automatically. The installation runs in the
background, shows progress and the final result, and refreshes the statuses and
backend hint when it finishes. Closing the settings dialog does not break a
finishing background install.

When you choose to install a feature, the app calls pip's in-process CLI API
with `--target` and `--only-binary=:all:` and installs it into the persistent
per-user data directory (`$XDG_DATA_HOME/trio-translate/optional-packages` on
Linux, `%APPDATA%\trio-translate\optional-packages` on Windows, or
`~/Library/Application Support/trio-translate/optional-packages` on macOS).
It never calls `sys.executable -m pip`, never accepts arbitrary package names,
and never builds packages from source inside the application process. The
directory is activated at early startup; on Windows DLL folders inside it are
registered with `os.add_dll_directory` for ONNX Runtime and other extensions.
Installation needs network access to the Python package index. If it fails,
Trio reports the pip error and keeps the existing optional-package directory
and `settings.toml` unchanged. Updates and uninstalls also keep this directory.

Installing `offline` installs only the Argos Translate runtime. Trio does
**not** download or install Argos language models; add a matching language
model separately with Argos's own tools or `.argosmodel` files (see
[Offline model setup](#offline-model-setup)). OCR and Argos translation then
run locally on this device; `edge-tts` contacts Microsoft Edge voices only when
you click **Speak** (or press a speaker shortcut), and playback may still need
an audio player such as `ffplay`, `afplay` or `TRIO_AUDIO_PLAYER`.

## Platform install and launch

### Linux

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

Run `install.py --dry-run` first to print planned changes without modifying files. On Linux the installer creates only per-user files:

- `~/.local/bin/trio-translate` (a link to `<project>/launch`)
- `$XDG_DATA_HOME/applications/local.trio.Translate.desktop` (default `~/.local/share/applications/local.trio.Translate.desktop`)
- `$XDG_CONFIG_HOME/trio-translate/settings.toml` (default `~/.config/trio-translate/settings.toml`) only if it does not exist. New installs always use `proxy = ""` (direct connection) and include platform-appropriate `[hotkeys]`.
- On **X11** desktops (when niri integration is not active): `$XDG_CONFIG_HOME/autostart/trio-translate-service.desktop` (default `~/.config/autostart/trio-translate-service.desktop`), a per-user autostart entry for Trio's background shortcut service.

It refuses to overwrite unrelated launcher, desktop-entry or autostart files. On X11 the background service registers the default global shortcuts `Ctrl+Alt+Shift+I` (open Trio), `Ctrl+Alt+Shift+T` (selection) and `Ctrl+Alt+Shift+S` (screen region); log out and back in (or run `trio-translate --service` in the background) after installing. On **Wayland without niri**, ordinary apps cannot register global shortcuts, so Trio deliberately does not install a background hotkey service. Assign custom shortcuts in your desktop's keyboard settings to `trio-translate --invoke`, `trio-translate --selection` and `trio-translate --screen` (or install the optional niri integration). A generic xdg-desktop-portal GlobalShortcuts service is not universally implemented and is not assumed.

Launch from the application launcher, run `trio-translate` in a terminal, or run `./launch` from the project folder. Launching Trio again brings the existing window up instead of opening a second window. On Linux, `--selection` reads the current primary selection (highlighted text) and translates it; `--invoke` just shows the window. `--screen` starts region capture immediately. Trio uses the optional GTK 4 window when PyGObject is available, otherwise it prints a message and uses the Tk window.

Uninstall with `.venv/bin/python install.py --uninstall`. This removes the launcher, desktop entry and any Trio-owned autostart entry; project files, `.venv`, settings and any tools under the user data directory remain. Unrelated files at those locations are never deleted.

#### Linux + niri (optional integration)

If `$XDG_CONFIG_HOME/niri/config.kdl` exists, `install.py` also offers the existing niri integration:

- Patches `config.kdl` with **Super+Shift+T** (`--selection`), **Super+Shift+S** (`--screen`), **Super+Shift+I** (`--invoke`) and a floating window rule for Trio. The existing selection and screenshot bindings are preserved, and the new invoke binding is distinct. It validates the edited file with `niri validate`, preserves other bindings, and saves a backup in `$XDG_STATE_HOME/trio-translate/` (default `~/.local/state/trio-translate/`).
- Uses `slurp` and `grim` from `PATH` when available. If either is missing and the Arch tools `pacman`, `curl` and `bsdtar` exist, it may fetch and verify those packages into the user data tools directory (`$XDG_DATA_HOME/trio-translate/tools`). Otherwise install `slurp` and `grim` with your system package manager before running the installer.
- Still creates `settings.toml` with `proxy = ""` (direct connection) and `[hotkeys]` defaults for niri. No personal proxy address is written.
- Does not install a background hotkey service on niri; niri handles the bindings itself. If you change `[hotkeys]` in `settings.toml`, run `install.py` again to regenerate the Trio entries in `config.kdl`.

If the niri file cannot be validated or the `binds {` section cannot be found, the installer leaves it unchanged. `--uninstall` removes only the Trio shortcuts and window rule (backed up in `$XDG_STATE_HOME/trio-translate/`), any Trio-owned autostart entry, the desktop entry and `~/.local/bin/trio-translate`; other bindings remain intact.

### Windows

Make sure `py -3 --version` reports Python 3.11 or newer (use `py -3.12` or another installed version if needed). In PowerShell or Command Prompt:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python install.py
```

`--dry-run` prints planned changes without modifying files.

`install.py` creates the user-level launcher `%APPDATA%\trio-translate\trio-translate.cmd`, a per-user startup entry `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\trio-translate-service.cmd`, and, if missing, `%APPDATA%\trio-translate\settings.toml` with `proxy = ""` (direct connection) and `[hotkeys]` defaults. The launcher uses `pythonw` / `pyw` when available to avoid a console window, falling back to `py` / `python`, and prefers the project's `.venv\Scripts\pythonw.exe` when present. No administrator rights are needed, and the installer refuses to overwrite unrelated files at the launcher or startup location. The background shortcut service uses Win32 `RegisterHotKey` (per-user, no admin hook) and registers `Ctrl+Alt+Shift+I`, `Ctrl+Alt+Shift+T` and `Ctrl+Alt+Shift+S`. Log out and back in or run `trio-translate.cmd --service` to start it immediately.

Launch from the project folder with `.\launch.cmd` (or double-click it), run `%APPDATA%\trio-translate\trio-translate.cmd`, or run `.venv\Scripts\python launch.py` for console output while troubleshooting. `--invoke` shows Trio; `--selection` copies the selected text from the focused app with a synthetic **Ctrl+C**, reads it, restores your previous text clipboard content, opens Trio and translates it. Windows blocks synthetic input to elevated (administrator) windows from a normal app; if the source app runs elevated, copy and paste with **Ctrl+V** instead. `--screen` hides Trio, starts region capture immediately, then recognizes and translates the text.

Windows needs Tk (included with the python.org installer). For local speech Trio uses Windows PowerShell SAPI with no extra install. Local OCR requires the optional `rapidocr` and `onnxruntime` packages. Online Edge TTS speech requires `edge-tts` and an audio player such as `ffplay.exe` on `PATH` (or set `TRIO_AUDIO_PLAYER`). Temporary audio files are cleaned up.

Uninstall with `.venv\Scripts\python install.py --uninstall`. This removes `%APPDATA%\trio-translate\trio-translate.cmd` and the Trio-owned startup entry; settings and source files remain.

### macOS

Make sure `python3 --version` reports Python 3.11 or newer. Use Python from python.org (Tk included) or, with Homebrew Python, run `brew install python-tk` first.

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python install.py
```

`--dry-run` prints planned changes without modifying files.

`install.py` creates the user-level app bundle `~/Applications/Trio Translate.app` and a login item `~/Library/LaunchAgents/local.trio.Translate.service.plist` for the background shortcut service. The bundle runs `launch.py` using the project's `.venv/bin/python` when present, otherwise `python3`. No root access is needed. It also creates `~/Library/Application Support/trio-translate/settings.toml` if missing, with `proxy = ""` (direct connection) and `[hotkeys]` defaults. The service registers global hotkeys with the native Carbon hotkey API (`Ctrl+Alt+Shift+I/T/S`, which is **Control+Option+Shift** on a Mac keyboard) without administrator rights; registering the hotkey does not itself need Accessibility permission. The installer tries to load the LaunchAgent immediately; otherwise it loads at the next login (`launchctl bootstrap gui/$(id -u)` is done for you when available).

Open `~/Applications/Trio Translate.app` from Finder or Spotlight, or run `./launch.command` (or `./launch`) from the project folder. `--invoke` shows Trio; `--selection` copies selected text from the focused app with a synthetic **Command+C**, reads it, restores your previous text clipboard content, opens Trio and translates it. macOS requires **Accessibility** permission for synthetic copy: the first attempt shows a clear error; enable Trio (or the Python/Terminal app that launches it) in **System Settings > Privacy & Security > Accessibility**. You can always copy and press **Command+V** in Trio. `--screen` hides Trio, starts region capture immediately, then recognizes and translates the text.

macOS speech uses the built-in `say` voice in Auto/Local mode, so no extra speech package is needed. Screen capture uses built-in `screencapture`; grant **Screen Recording** permission in **System Settings > Privacy & Security** (the exact label varies by macOS version, such as **Screen & System Audio Recording**) before using it. Permission errors are reported clearly, and temporary files are removed. Online Edge TTS speech needs `edge-tts`; `afplay` is built in for playback.

Uninstall with `.venv/bin/python install.py --uninstall`. This removes `~/Applications/Trio Translate.app` and the Trio-owned LaunchAgent (with `launchctl bootout` when available); settings and source files remain.

### Packaged installs: updates and uninstall

The packaged installation is updated from inside the app (**Check for updates**
in Tk, or **Update** in the GTK source window) using the official `latest`
channel. The update source is always
<https://github.com/QLLLL07/trio-translate-cross-platform>; the old
`QLLLL07/trio` repository is not used. The updater verifies the platform
package and SHA-256 checksums before installing, waits for Trio and its
shortcut service to exit before replacing files, restarts them after a
successful switch, and restores the old version if moving/placing the new files
or starting the new version fails (it cannot verify that a launched build stays
healthy). Settings, hotkeys, cache, tools and other user data are kept.

To uninstall a packaged install, quit Trio and rerun the same install script
with `--uninstall` on Linux/macOS or `-Uninstall` with `install.ps1` on
Windows. The full commands, manual archive checks, Gatekeeper steps and
recovery notes are in [docs/INSTALL_UPDATE.md](docs/INSTALL_UPDATE.md).

## First run

1. Start Trio from the quick start or a platform launcher. Global shortcuts can open Trio, translate the current selection from another app, or translate a screen region; on Linux with the optional niri integration those are **Super+Shift+I**, **Super+Shift+T** and **Super+Shift+S**, and on Windows, macOS and Linux/X11 the background service uses **Ctrl+Alt+Shift+I/T/S** by default. Without a selection you get an empty editor. There is no account or sign-in step.
2. Type or paste text, then press **Enter** in the editor or click **Translate**. Use **Shift+Enter** for a new line. The input limit is 4,500 characters.
3. The language selector starts at **Detect automatically**. If the text uses only characters shared by Japanese and Chinese, choose **Japanese** or **Chinese** manually; for example, Japanese 手紙 means “letter” while Chinese 手纸 means “toilet paper”. Choosing a language while text is already present starts a translation.
4. Choose how translations are performed in the **Options** menu (GTK) or the **Translation / Speech** selectors (Tk):
   - **Auto (online, then local)** — default. Tries online translation first; if the request fails, tries the local Argos backend. If no local model is installed, the window explains both the online failure and the local next step.
   - **Online** — uses Google Translate (default) or the provider selected in `settings.toml`. With `provider = "auto"`, Google rate limits (HTTP 403/429) fall back to MyMemory for 30 minutes.
   - **Local (Argos)** — translates with your installed Argos Translate models and never makes network calls. Missing package or model errors are shown with installation guidance; Trio never downloads models by itself.
   Your selected backend is saved to `settings.toml` immediately and applies without restarting. The header shows the active service or backend, and a notice appears when Auto falls back to local translation.
5. Two result panels show translations and readings. For a non-English source, English is always shown first. Japanese results include hiragana and romaji readings; Chinese results include pinyin readings. The input's own reading is shown when available. Reading hints are generated locally and work offline.
6. Use **Copy**, **Speak**, or **Use as input** on a result. **Use as input** (or **Alt+1** / **Alt+2**) translates that result back as the new input; for example, start with an English sentence, use the Japanese result as input, and get English and Chinese results.
7. If you started from the quick start without running `install.py`, no settings file is required: Trio uses a direct connection and the automatic backend. See [Settings and proxy](#settings-and-proxy) for the file format and locations.

Machine translations and readings are study aids and can be inaccurate, especially for names, short fragments, ambiguous characters and words with several pronunciations.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| **Ctrl+Alt+Shift+I** (**Control+Option+Shift+I** on macOS) | Show the Trio window (Windows, macOS and Linux/X11 background service default) |
| **Ctrl+Alt+Shift+T** (**Control+Option+Shift+T** on macOS) | Translate the text selected in another app (Windows, macOS and Linux/X11 default) |
| **Ctrl+Alt+Shift+S** (**Control+Option+Shift+S** on macOS) | Hide/dismiss Trio, select a screen region, recognize and translate it (Windows, macOS and Linux/X11 default) |
| **Super+Shift+I** | (Linux + niri, optional, when installed) Show Trio |
| **Super+Shift+T** | (Linux + niri, optional, when installed) Translate the current selection |
| **Super+Shift+S** | (Linux + niri, optional, when installed) Select a screen region to recognize and translate |
| **F1 / F2 / F3** | Play or stop the input, first result or second result |
| **Enter** | Translate the text in the editor |
| **Shift+Enter** | Insert a new line |
| **Ctrl+V / Command+V** | Paste at the cursor (the **Paste** button replaces the input with clipboard text) |
| **Ctrl+1 / Ctrl+2** (`Command+1` / `Command+2` on macOS) | Copy the first or second translation |
| **Alt+1 / Alt+2** | Use the first or second result as the next input |
| **Ctrl+L / Command+L** | Clear the input and return to automatic detection |
| **Esc** | Cancel screen selection, or close the window |

In the GTK window, **Alt+L** opens the language menu; in the Tk window use the **Language** dropdown.

Command-line flags:

| Flag | Effect |
| --- | --- |
| `--invoke` | Show/bring up the existing Trio window (same as launching with no flags when an instance is already running) without clearing your input. |
| `--selection` | Translate the text currently selected in another app (Linux primary selection; Windows/macOS synthetic copy with clipboard restore). If none is available, Trio shows a clear message and you can paste manually. |
| `--screen` | Hide/dismiss Trio, start region capture, run local OCR and translate the recognized text. |
| `--service` | Run the background global-shortcut service in the foreground (normally started at login by the installer). |

### Global shortcuts and background service

On Windows, macOS and Linux/X11, `install.py` sets up a per-user background shortcut service (`--service`) that registers the configured bindings with native APIs and forwards each action to the running Trio window; if no window is running, `launch.py` starts one. Only one GUI instance is kept: a second launch or shortcut sends its action to the existing window over a user-private local socket (Unix socket on Linux/macOS, loopback socket guarded by a per-user mutex on Windows). The window receives the action and shows itself without creating another window.

Default bindings:

| Action | Windows | macOS | Linux/X11 | Linux + niri |
| --- | --- | --- | --- | --- |
| Open Trio (`--invoke`) | `Ctrl+Alt+Shift+I` | `Ctrl+Alt+Shift+I` | `Ctrl+Alt+Shift+I` | `Super+Shift+I` |
| Translate selection (`--selection`) | `Ctrl+Alt+Shift+T` | `Ctrl+Alt+Shift+T` | `Ctrl+Alt+Shift+T` | `Super+Shift+T` |
| Screen screenshot/OCR (`--screen`) | `Ctrl+Alt+Shift+S` | `Ctrl+Alt+Shift+S` | `Ctrl+Alt+Shift+S` | `Super+Shift+S` |

`Ctrl` is Control, `Alt` is Option on macOS and `Super` is the Windows/Linux key or Command on macOS. The `Ctrl+Alt+Shift` combos avoid common system shortcuts such as `Cmd+Shift+T`, `Super+Space`, `Print` and `Super+Shift+S` on GNOME/KDE; the niri defaults intentionally keep the existing **Super+Shift+T** and **Super+Shift+S** bindings and add a distinct **Super+Shift+I** for invoke. All three actions still work with both the Tk and optional GTK front ends; GTK on Linux reads the primary selection after its window becomes active for Wayland, while Tk reads X11 PRIMARY or uses `wl-paste`/`xclip`/`xsel` when available.

**Configure hotkeys** in `settings.toml`:

```toml
[hotkeys]
invoke = "Ctrl+Alt+Shift+I"
selection = "Ctrl+Alt+Shift+T"
screenshot = "Ctrl+Alt+Shift+S"
```

Useful modifier names are `Ctrl`/`Control`, `Alt`/`Option`, `Shift` and `Super`/`Meta`/`Win`/`Cmd`/`Command`; keys can be a letter, digit, `F1`–`F24` or a named key such as `Space`, `Enter`, `PageUp` or `Home`. At least one modifier is required, duplicate modifiers and conflicting action bindings are rejected with a clear message, and invalid settings report `Check trio-translate/settings.toml for invalid settings.`. To **reset** a binding to the platform default, leave it empty (`invoke = ""`) or remove the `[hotkeys]` table; then on Windows the background service reloads the saved change, on macOS/Linux/X11 restart the background service (or log out/in), and on niri run `install.py` again so `config.kdl` is regenerated. Changing a binding to a key already owned by the desktop produces a clear conflict error with the action and binding name.

In the Tk window, **Settings** also provides a simple hotkey editor for
`invoke` (Open Trio), `selection` (Translate selection) and `screenshot`
(Translate screen region). Click **Record** for an action and press a
combination; the recorder formats it as `Ctrl`/`Alt`/`Shift`/`Super` + key and
ignores modifier-only key presses. Press **Esc** to cancel recording. You can
also edit the binding text directly. **Save settings** validates all three
bindings with `hotkeys.validate_bindings` (format, key support on the current
platform and conflicts), writes `settings.toml` once while keeping your
explicit `proxy` (never an `HTTP_PROXY`/environment override), `provider`,
`backend` and `speech` values, and refreshes the window's status.

On **Windows**, saving hotkeys applies them immediately: the UI makes sure the
background shortcut service is running (single-instance coordination avoids a
second service), and the service detects the debounced `settings.toml` change,
safely reloads the bindings and re-registers the hotkeys without force-killing
any process. Registration failures are shown in the dialog/window and written
to the per-user `service.log`. On **macOS** and **Linux/X11**, saving updates
`settings.toml` only; restart the background shortcut service (or log out and
back in) to apply new bindings. On **Linux Wayland**, the dialog does not
modify niri's `config.kdl`: niri users must run `install.py` again, and other
Wayland desktops must assign shortcuts in their own keyboard settings. The
dialog shows this platform boundary.

**Platform limits and permissions (honest notes):**

- **Windows:** uses `RegisterHotKey` and synthetic `Ctrl+C` per user, with no administrator-only hook and no service installation. Saving hotkeys in the Tk Settings dialog safely reloads the per-user background shortcut service so new bindings apply immediately without force-closing processes; startup/reload failures are logged to the per-user `service.log`. If a source app runs elevated, Windows UIPI blocks synthetic input; paste manually instead. Clipboard restore covers text clipboard content.
- **macOS:** uses Carbon `RegisterEventHotKey` (no Accessibility permission needed to register) and synthetic `Command+C` via Quartz for selection capture. Selection capture requires **Accessibility** permission for Trio/the launching Python/Terminal app; screen capture requires **Screen Recording**. Clipboard restore covers text clipboard content.
- **Linux X11:** uses `XGrabKey` on the root window from the background service. If a combo is already grabbed by the desktop, registration fails with an actionable conflict message. Tk/X11 primary selection works directly; installing `xclip` or `xsel` adds a fallback reader. In an X11 session make sure `DISPLAY` is available to the background service.
- **Linux Wayland (niri):** niri's own `config.kdl` bindings are the global shortcut mechanism; `install.py` patches them after validating and backing up `config.kdl`. There is no background hotkey service on niri. Selection uses the compositor's primary selection, which on Wayland is only delivered to a focused surface (the GTK window handles this by reading the primary clipboard after activation; the Tk window tries XWayland PRIMARY and `wl-paste`).
- **Linux Wayland (other desktops):** ordinary apps cannot grab global keys, and generic `xdg-desktop-portal` GlobalShortcuts support is not universally implemented/available, so Trio does not claim to register them there and does not install the background service. Assign custom shortcuts in your desktop's keyboard settings to `trio-translate --invoke`, `trio-translate --selection` and `trio-translate --screen`. Install `wl-clipboard` (`wl-paste`) for primary-selection reading if your compositor allows it; otherwise copy and paste with Ctrl+V.
- **Selection clipboard restore:** on Windows and macOS Trio saves the previous text clipboard content, copies the selection, reads it, and restores the saved text even when capture fails. Non-text clipboard formats (images, files, rich formats) are not preserved by the text clipboard bridge; on Linux Trio reads the primary selection and never overwrites the regular clipboard.

## Translation backends and offline translation

Trio has a small backend abstraction with online services and one offline adapter:

- **Online services:** Google Translate (keyless web endpoint) and MyMemory. With `provider = "auto"`, Google is tried first; on HTTP 403/429 Trio falls back to MyMemory for 30 minutes and records only a timestamp in the cache file. `provider = "google"` and `provider = "mymemory"` pin that online service.
- **Local backend:** [Argos Translate](https://github.com/argosopentech/argos-translate). It is optional and loaded only when needed. Trio checks the installed local language packages and translates only when a matching English/Japanese/Chinese direction exists. Once the runtime and a language model are installed, the local backend makes no network calls and never downloads models.

### Offline model setup

1. Install the optional package into the same `.venv` (or use the packaged
   optional-feature installer for the runtime only):

   ```sh
   .venv/bin/python -m pip install argostranslate
   ```

   In a packaged build, installing the **Offline translation runtime** feature
   installs only `argostranslate`; it does not install any language model.

2. Install at least one matching language package using Argos's own package manager. For example, for English ↔ Japanese and English ↔ Chinese:

   ```sh
   argospm update
   argospm install translate-en_ja
   argospm install translate-ja_en
   argospm install translate-en_zh
   argospm install translate-zh_en
   ```

   On Windows `argospm` is usually at `.venv\Scripts\argospm.exe` after installing `argostranslate`. If your Argos installation does not provide `argospm`, use its package manager to install the same models. Package names and available directions depend on the Argos release. You can also install `.argosmodel` files from Argos's package manager. Trio does **not** run these downloads for you; installing a model is an explicit user action. To translate Japanese ↔ Chinese directly offline, install the matching `ja_zh` / `zh_ja` package if available, or rely on Auto falling back after the online request fails.

3. Select **Local (Argos)** or leave **Auto** selected. In Local mode, if the runtime, language model or direction is missing, Trio shows which language pair is missing and the next installation step instead of crashing or retrying forever.

### Offline readings and speech

- Japanese kana/romaji (`fugashi`, `ipadic`, `pykakasi`, `jaconv`) and Chinese pinyin (`pypinyin`) readings are generated locally and keep working offline. If those optional reading dictionaries are not installed, translations still work and the reading line is simply omitted.
- Speech can use local system voices with no internet connection. See [Speech](#speech).

## Speech

Click **Speak** or press **F1** for the input, **F2** for the first result, or **F3** for the second result. To hear one word, highlight it inside that text first. Press the same button or key again to stop. Starting another voice stops the previous one.

Choose speech behavior in **Options** (GTK) or the **Speech** dropdown (Tk):

- **Auto (system voice, then online)** — default. Uses a discovered local system voice if available; otherwise uses online Edge TTS.
- **Local system voice** — uses macOS `say`, Windows PowerShell SAPI, or Linux `espeak-ng`/`espeak`. No network call is made. On Linux install `espeak-ng` (recommended) or `espeak`; on macOS and Windows the built-in commands are discovered automatically.
- **Online (Edge TTS)** — uses Microsoft Edge online voices through the optional `edge-tts` package (installable at runtime in packaged builds). Text is sent for speech only when you press a speaker button or F key.
- **Off** — disables speech; pressing a speaker button shows a short notice and translation continues normally.

Speech failures never stop translation or reading hints. A missing local command, missing `edge-tts`, network error or missing audio player produces a clear message with a suggestion (install `espeak-ng`, install `edge-tts`, choose another mode, install FFmpeg or set `TRIO_AUDIO_PLAYER`).

Online speech proxy: `TRIO_TTS_PROXY` if set; otherwise it uses the same proxy resolution as translation. Local speech ignores proxies because it runs entirely on your computer.

Audio playback for online Edge TTS:

- **Linux:** `ffplay` from FFmpeg, or `TRIO_AUDIO_PLAYER`.
- **macOS:** built-in `afplay` is preferred, with `ffplay` as an optional fallback. Temporary MP3 files are cleaned up.
- **Windows:** `ffplay.exe` from `PATH` or the user tools directory, or `TRIO_AUDIO_PLAYER`. Temporary files are cleaned up.
- **Any platform:** set `TRIO_AUDIO_PLAYER` to override the player command, for example `TRIO_AUDIO_PLAYER="ffplay -nodisp -autoexit -f mp3 pipe:0"`. Quote paths that contain spaces. For local `espeak`/`espeak-ng`, `TRIO_ESPEAK_VOICE` can override the voice name.

The most recent online audio clip for each row is kept in memory for quick replay; editing, starting a new translation, or closing Trio clears the clips.

## Capturing text from the screen

Use the **Screenshot** button (the camera icon in the GTK window), the **Ctrl+Alt+Shift+S** global shortcut (or niri **Super+Shift+S**), or the `--screen` flag. With an existing window, the screenshot action hides/dismisses Trio so it does not cover the desktop, captures the region, recognizes the text locally with RapidOCR, fills the input and translates it. Drag a box around a line or short paragraph and release. Edit the input and press **Enter** to correct recognition errors. Press **Esc** to cancel; on Windows, right-click also cancels.

Screen capture tools by platform:

- **Linux Wayland / niri:** `slurp` and `grim` are tried first when available. Install them with your package manager. On other Wayland sessions not identified as GNOME/KDE they are also tried first.
- **Other Linux sessions (X11, GNOME, KDE/Plasma):** Trio tries `gnome-screenshot`, `maim`, `xfce4-screenshooter` and `spectacle` in order. If one candidate fails, the next is tried. Cancellation stops the search, and temporary PNG files are cleaned up. Interactive `xdg-desktop-portal` capture is not called automatically.
- **macOS:** built-in `screencapture` picker is used. Grant **Screen Recording** permission in **System Settings > Privacy & Security** first; permission errors are reported clearly, and temporary files are removed.
- **Windows:** Pillow captures the screens and Trio shows a selection overlay that works across monitors and high-resolution displays. **Esc** or right-click cancels. If Pillow is missing, Trio shows a message asking you to install it.

Text recognition happens on your computer with RapidOCR. The screenshot is not uploaded; only the recognized text is sent to the selected translation backend. Capturing a region leaves your regular clipboard unchanged. If OCR packages are missing, Trio shows an install hint (use the packaged optional-feature installer, or `pip install rapidocr onnxruntime` in a source checkout) and the rest of the application remains usable. If recognition fails, try selecting a tighter region closer to the text.

## Settings and proxy

Trio reads settings each time it translates or speaks, so edits and options selected in the window take effect immediately. If the file is missing, the defaults are `proxy = ""`, `provider = "auto"`, `backend = "auto"`, `speech = "auto"` and the platform default `[hotkeys]`. In Tk, the **Settings** dialog edits the three global hotkeys and installs optional features; its save action preserves your explicit `proxy`, `provider`, `backend` and `speech` settings. On Windows the background shortcut service watches for saved `settings.toml` changes and safely reloads the hotkeys; on macOS/Linux/X11 restart it (or log out/in) after editing bindings, and on niri rerun `install.py` to regenerate `config.kdl`.

| Platform | Settings file | Limit cache / cooldown |
| --- | --- | --- |
| Linux | `$XDG_CONFIG_HOME/trio-translate/settings.toml` (default `~/.config/trio-translate/settings.toml`) | `$XDG_CACHE_HOME/trio-translate/google-limited` (default `~/.cache/trio-translate/google-limited`) |
| Windows | `%APPDATA%\trio-translate\settings.toml` | `%LOCALAPPDATA%\trio-translate\google-limited` |
| macOS | `~/Library/Application Support/trio-translate/settings.toml` | `~/Library/Caches/trio-translate/google-limited` |

Other user-level data and state directories follow the same platform rules: Linux uses `$XDG_DATA_HOME` / `$XDG_STATE_HOME` (defaults `~/.local/share` and `~/.local/state`), Windows uses `%APPDATA%` / `%LOCALAPPDATA%`, and macOS uses `~/Library/Application Support` / `~/Library/Caches`. Optional unpacked tools live under `$XDG_DATA_HOME/trio-translate/tools` on Linux (or the equivalent data directory on Windows/macOS), not inside the project folder.

Example `settings.toml`:

```toml
# Leave proxy empty for a direct connection. HTTPS_PROXY/HTTP_PROXY override it.
proxy = ""
# Online service: "auto" (Google, then MyMemory on rate limits), "google" or "mymemory".
provider = "auto"
# Translation backend: "auto" (online, then local), "online" or "local".
backend = "auto"
# Speech backend: "auto" (system voice, then online), "local", "online" or "off".
speech = "auto"
# Global shortcuts. Leave a value empty to use the platform default; run
# install.py again after changing bindings to update niri/autostart.
[hotkeys]
invoke = "Ctrl+Alt+Shift+I"
selection = "Ctrl+Alt+Shift+T"
screenshot = "Ctrl+Alt+Shift+S"
```

- **`proxy`:** optional user-configured HTTP(S) proxy, for example `http://proxy.example:8080`. Leave empty for a direct connection. `HTTPS_PROXY` / `HTTP_PROXY` (or the lowercase forms) take priority over the settings value. New installs on every platform write `proxy = ""`; no localhost proxy is assumed.
- **`provider`:** online service selection. `"auto"` (default) uses Google Translate first and falls back to MyMemory for 30 minutes on HTTP 403/429. `"google"` pins Google; `"mymemory"` pins MyMemory.
- **`backend`:** translation backend selection: `"auto"` (online, then local Argos on failure), `"online"` (online only) or `"local"` (Argos offline only). Legacy files with `provider = "google"` or `"mymemory"` are still accepted and map to the online backend with that provider; `provider = "online"` and `provider = "local"` are accepted as aliases for the backend selector for convenience. Changing the backend in the window updates this key.
- **`speech`:** speech selection: `"auto"` (system voice, then online Edge TTS), `"local"` (system voice only), `"online"` (Edge TTS only) or `"off"`. `speech_backend` is accepted as an alias.
- **`[hotkeys]`:** global shortcut bindings for `invoke`, `selection` and `screenshot`. Values are validated (modifier + key, no duplicate/conflicting actions); an empty value or omitting the table uses the platform default. The installer writes platform defaults (niri defaults on Linux with niri, `Super+Shift+I/T/S`; otherwise `Ctrl+Alt+Shift+I/T/S`). Existing `settings.toml` files are never overwritten by `install.py`.
- **Existing files:** `install.py` never overwrites an existing `settings.toml`. If the file is malformed or a value is invalid, Trio reports `Check trio-translate/settings.toml for invalid settings.` and keeps running with defaults for speech/UI where possible.
- **Service limits:** the default Google Translate web endpoint is keyless, can change, and can limit requests. The editor accepts up to 4,500 characters. MyMemory accepts one short paragraph of up to 500 UTF-8 bytes and has an anonymous daily quota. Argos models have their own local quality and speed limits.
- **Speech proxy:** online speech uses `TRIO_TTS_PROXY` if set, otherwise the same proxy resolution as translation. Local speech and Argos local translation ignore proxy settings.

## Privacy

- **Online translation:** your input text is sent to the online translation service shown in the header: Google Translate by default, or MyMemory when selected or used as the automatic online fallback. Both are external services. Do not use online mode for text you do not want to send to them.
- **Local translation:** with Argos Translate selected (or as an Auto fallback), text stays on your computer and no translation network request is made once the runtime and a language model are installed. Installing the runtime through the optional-feature installer is an explicit action; language models are a separate explicit action you run with Argos tools. Trio never downloads language models automatically.
- **Screen capture:** images are processed locally on your computer with RapidOCR. Only the recognized text is sent to the selected translation backend. Temporary image files are cleaned up, and capturing a region does not change your regular clipboard.
- **Speech:** local speech sends nothing over the network. Online Edge TTS sends text to Microsoft Edge voices only when you press a speaker button or F1/F2/F3. The audio clip is kept in memory only until you edit, translate again, or close Trio.
- **Optional feature downloads:** only when you choose to install an optional feature, the packaged app uses its bundled pip to contact the Python package index (PyPI by default) and download binary wheels for the fixed allowlisted requirements. It does not send translations, selections, settings or other personal files to pip; standard pip/proxy configuration applies. No feature is downloaded automatically on startup, and a failed install keeps the existing optional-package directory and settings.
- **Global shortcuts and selection capture:** On Linux, selection translation reads the primary selection without touching the regular clipboard. On Windows and macOS, Trio briefly simulates Ctrl+C / Command+C in the focused app and saves/restores the previous text clipboard content. The background shortcut service only registers shortcuts, forwards small action names locally, and does not store translated text or selections. Avoid using shortcuts with private or sensitive text while online mode is selected.
- **macOS permissions:** Global hotkey registration does not need Accessibility; simulated copy for selection translation does, and screen capture needs Screen Recording. Windows global shortcuts use ordinary per-user APIs and synthetic Ctrl+C; elevated apps may reject synthetic input.
- **Storage:** Trio does not save a translation history or require an account or API key. It stores your settings file, the `google-limited` timestamp file used for the 30-minute online fallback, optional runtime packages you choose to install under `optional-packages`, Argos language models you install separately, and any optional tools you choose to unpack under the user data directory.
- **Clipboard on Linux Wayland:** the GTK window can remain running hidden after you copy a result so that Wayland can serve the copied text to another application. It does not translate or send text while hidden and exits when another application takes over the clipboard.

## Troubleshooting

- **“Trio Translate requires Python 3.11 or newer”** — Install Python 3.11+ and recreate `.venv` with that interpreter, then install `requirements.txt` again.
- **“Trio could not load a GUI toolkit” or “Tk is unavailable”** — On Linux install Tk (`python3-tk`) or optional GTK 4 / PyGObject (`python3-gi`, `gir1.2-gtk-4.0`). On Windows reinstall Python with Tcl/Tk support. On macOS use the python.org installer or `brew install python-tk`. If Trio says GTK is unavailable and uses the Tk window, that is expected fallback behavior.
- **Missing Python module or `ModuleNotFoundError`** — Install the requirements with the same Python that starts Trio. The installed Windows launcher and Unix launchers prefer the project's `.venv`; keeping `.venv` in this folder avoids mixing interpreters. If you upgraded Python, recreate `.venv` and reinstall the requirements.
- **A launcher stops working after moving the project** — Keep the project folder in place. If you move it, remove the old launcher and run `install.py` again from the new location.
- **“Trio could not load a GUI toolkit” / screenshots need OCR** — In a packaged build, install the **Local OCR** optional feature at runtime; in a source checkout install `rapidocr` and `onnxruntime` into the same `.venv` (`python -m pip install rapidocr onnxruntime`). The screenshot button then works without changing anything else.
- **Local translation says Argos is not installed or no model matches** — Install the optional Argos runtime (through the packaged optional-feature installer, or `pip install argostranslate` in a source `.venv`), then install the needed language package separately with Argos's `argospm` (for example `argospm install translate-en_ja`) or an `.argosmodel` file. Trio does not download models automatically; installing the runtime does not install any language model. Choose Online or Auto if you do not need offline translation.
- **Auto translation fails with both online and local errors** — Check your internet connection and proxy settings for the online error, and check the Argos installation/model hint for the local error. Selecting Online or Local explicitly can help isolate which backend is unavailable.
- **“Couldn't reach …” or proxy errors** — Check your internet connection and any configured proxy. New installs use a direct connection; only set `proxy` in `settings.toml` or `HTTP_PROXY`/`HTTPS_PROXY` if you actually use a proxy.
- **Google requests are limited, or MyMemory rejects the text** — With `provider = "auto"`, a Google 403/429 response falls back to MyMemory for 30 minutes; pinned providers do not fall back. MyMemory accepts only a short paragraph up to 500 UTF-8 bytes and has a daily quota. Auto with Argos can fall back to local translation when online providers fail.
- **Speech does nothing or says a speech backend is unavailable** — Check the **Speech** selector. For local speech on Linux install `espeak-ng` or `espeak`; on macOS `say` is built in; on Windows PowerShell SAPI is used. For online speech install the optional `edge-tts` feature (or `pip install edge-tts` in a source checkout), check your connection/proxy, and install an audio player (`ffplay` or `TRIO_AUDIO_PLAYER`; macOS uses `afplay`). Translation works even if speech fails.
- **Local speech says a voice command is missing on Linux** — Install `espeak-ng` with your package manager (for example `sudo apt install espeak-ng`), then retry without restarting; or select Online/Off in options.
- **Invalid settings error** — Check that `settings.toml` is valid TOML and that `backend` is `"auto"`, `"online"` or `"local"`, `provider` is `"auto"`, `"google"` or `"mymemory"`, and `speech` is `"auto"`, `"local"`, `"online"` or `"off"`. Legacy `provider = "google"` / `"mymemory"` files remain valid.
- **Linux + niri installer cannot patch the configuration** — It requires a recognizable `binds {` section and a working `niri validate` command. If either fails, it leaves `config.kdl` unchanged. Run with `--dry-run` first, and restore a backup from `$XDG_STATE_HOME/trio-translate/` if needed.
- **“Unrelated launcher at …”** — A file at the launcher path was not created by Trio, so the installer left it unchanged. Inspect it and remove it manually only if you are sure it is not needed.
- **Linux + niri installer cannot fetch `slurp`/`grim`** — Install `slurp` and `grim` with your system package manager first. The automatic fallback requires Arch's `pacman`, `curl` and `bsdtar`.
- **Trio window still running after closing on Linux Wayland** — If Trio owns the clipboard, it may stay hidden so another Wayland application can paste the copied text. It exits when another application takes over the clipboard.
- **macOS screen capture permission** — Grant **Screen Recording** in **System Settings > Privacy & Security**, then retry. Temporary files are removed automatically.
- **Global shortcuts do nothing after installation** — On Windows/macOS/Linux/X11 the background service starts at login; log out and back in, or run `trio-translate --service` (or `trio-translate.cmd --service` on Windows) in the background to start it now. Check for a startup file: Windows Startup `trio-translate-service.cmd`, macOS `~/Library/LaunchAgents/local.trio.Translate.service.plist`, Linux X11 `~/.config/autostart/trio-translate-service.desktop`. On Linux Wayland without niri, register desktop shortcuts for the three CLI actions instead; Trio does not install a service there.
- **Shortcut conflict or “Couldn't register …”** — Another app/desktop already owns that combo. Change the relevant value under `[hotkeys]` in `settings.toml`, restart the background service (or rerun `install.py` on niri to update `config.kdl`). On X11 `DISPLAY` must be available to the service; on Wayland use desktop shortcut settings or niri.
- **Selection translation says no selected text** — Select text in another app first. On macOS grant **Accessibility** to Trio/the launching Python/Terminal app. On Windows, elevated apps block synthetic Ctrl+C; copy and press Ctrl+V instead. On Linux Wayland the primary selection needs a focused window and `wl-clipboard` (`wl-paste`); on X11 install `xclip`/`xsel` if needed, or copy and press Ctrl+V.
- **Changing hotkeys has no effect** — Restart the background service after editing `[hotkeys]` (`trio-translate --service` after stopping the old one, or log out/in). On niri rerun `install.py` so the `config.kdl` lines are updated. To reset, blank the values or delete the `[hotkeys]` table, then rerun `install.py`.
- **Wayland global shortcut limitations** — On niri, use the installer's `config.kdl` integration; on other Wayland desktops the compositor security model does not let a background app grab arbitrary keys, and generic xdg-desktop-portal GlobalShortcuts is not assumed. Create custom desktop shortcuts for `--invoke`, `--selection` and `--screen` in system settings.
- **Update check fails or says the latest channel is not published** — Check your internet connection or proxy, then click **Check again**. A 404 means the `latest` release has not been published yet; a 403/429 is a GitHub rate limit that clears after a short wait. Interrupted downloads and checksum mismatches never install anything; try again from a stable connection.
- **macOS says Trio Translate cannot be opened** — The default macOS package is unsigned and not notarized. Open `~/Applications/Trio Translate.app` from Finder with **Control-click > Open**, or follow the Gatekeeper steps in [docs/INSTALL_UPDATE.md](docs/INSTALL_UPDATE.md#macos-gatekeeper-and-unsigned-builds). Signed builds require maintainer-configured Apple credentials.
- **A packaged update failed** — The old version is restored and the next launch shows the reason. Close any other Trio windows, check write permission/disk space, then retry the update or re-run the install script. Source checkouts use `python install.py --uninstall` before switching to the packaged installer if an old source launcher exists.

## Tests and validation

Run the offline unit tests from the project folder.

Linux and macOS:

```sh
.venv/bin/python -m unittest discover -s tests
```

Windows:

```powershell
.venv\Scripts\python -m unittest discover -s tests
```

The regular tests use synthetic images, simulated capture tools, mocked audio and network calls, and temporary directories. They do not need GTK/PyGObject, real fonts, a display server, network access, Argos models or real audio. Offline tests cover hotkey parsing/defaults, single-instance action delivery, selection clipboard restore mocks, and installer startup-entry ownership/dry-run behavior. Reading tests are skipped if optional reading packages are not installed.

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

The test suite simulates platform-specific paths, launchers, capture tools, audio, speech discovery and network behavior. It does not validate real Windows or macOS hardware, real screen recording permissions or live online services.
