# Trio Translate installation and updates

This document covers the packaged, per-user builds of Trio Translate. They do
not require Python, Git, a compiler, administrator/root rights, an account, or
any API key.

## Release source and download channels

- **Official repository:** <https://github.com/QLLLL07/trio-translate-cross-platform>
- **Build source:** native GitHub Actions builds from the `main` branch.
- **Update source:** only the `latest` release channel of the official repository:
  <https://github.com/QLLLL07/trio-translate-cross-platform/releases/tag/latest>
- The old `QLLLL07/trio` repository (the `origin` remote in some developer
  checkouts) is not used by installers or in-app updates.

Every successful push to `main` (and a manual `main` build with
`update_latest` enabled) publishes or refreshes the `latest` release with:

| Platform | Architecture | Release asset |
| --- | --- | --- |
| Windows | x86_64 | `trio-translate-windows-x86_64.zip` |
| macOS | Apple Silicon (arm64) | `trio-translate-macos-arm64.tar.gz` |
| macOS | Intel (x86_64) | `trio-translate-macos-x86_64.tar.gz` |
| Linux | x86_64 | `trio-translate-linux-x86_64.tar.gz` |

The release also contains `SHA256SUMS.txt` and `latest.json`. They record the
build version, commit, platform asset names, sizes and SHA-256 checksums.
Other architectures are **not built** and the installer/updater reports a clear
error instead of downloading a mismatched package:

- **Windows:** only x86_64 (AMD64) is packaged. Windows on ARM64 and 32-bit
  x86/ARM Windows are unsupported.
- **Linux:** only x86_64 is packaged. Linux on arm64/aarch64, armv7, riscv64
  and other architectures is unsupported.
- **macOS:** only Apple Silicon (arm64) and Intel (x86_64) are packaged. No
  32-bit macOS build exists.

The packaged application uses the Tk window on every platform. GTK 4 remains
an optional front end only when running from a source checkout on Linux.
The packages bundle the core translation/reading dependencies and Pillow.
Packaged builds also bundle `pip` so the app can install its fixed allowlist
of optional feature packages at runtime. Optional Argos language models, GTK
and external screen-capture tools are not bundled; the app shows guidance when
optional features are missing.

## Optional features and runtime downloads

Packaged Trio builds install optional Python features on demand without a
system Python or a source checkout. The installer only accepts these fixed
feature names (arbitrary package names are rejected):

| Feature | Package requirements |
| --- | --- |
| Local OCR | `rapidocr==3.10.1`, `onnxruntime==1.32.0` |
| Online speech | `edge-tts==7.4.2` |
| Offline translation runtime | `argostranslate>=1.9` |

In the Tk window, **Settings** lists these three groups with their
descriptions, package requirements and **Installed** / **Not installed**
status. Feature checkboxes are unchecked by default and no feature is
downloaded automatically. Selecting groups and clicking **Install selected**
runs the installation in the background, reports progress and the final
result, and refreshes the statuses and backend hint. Closing the dialog while
an install finishes is safe; late UI callbacks are ignored.

The bundled `pip` is called in-process through its CLI API with `--target` and
`--only-binary=:all:`; the app never runs `sys.executable -m pip` and never
builds source distributions inside the application process. Packages are
installed into a persistent per-user directory:

- **Linux:** `$XDG_DATA_HOME/trio-translate/optional-packages` (default
  `~/.local/share/trio-translate/optional-packages`)
- **Windows:** `%APPDATA%\trio-translate\optional-packages`
- **macOS:** `~/Library/Application Support/trio-translate/optional-packages`

That directory is added to `sys.path` early during startup in `launch.py`.
On Windows, directories inside it that contain DLLs/`.pyd` files are
registered with `os.add_dll_directory` (with handles kept alive) so ONNX
Runtime and other extension modules can load. Installation requires network
access to the Python package index (PyPI by default; standard pip/proxy
configuration applies). If installation fails, Trio shows the pip error and
keeps the previous optional-package directory and `settings.toml` untouched.
Only package-download traffic is sent to the package index; translation text,
selections and settings are not sent to pip.

The stable installer API is in `optional_packages.py`: `list_features`,
`is_feature_installed`, `installed_features`, `activate_dependency_path` and
`install_features` (safe to call from a background thread, returning an
`InstallResult` with `success`, `message` and the installed/failed feature
names).

Installing the **Offline translation runtime** installs only `argostranslate`.
It does **not** install or download Argos language models. Adding a language
model remains a separate explicit step using Argos's tools or an
`.argosmodel` file; Trio never downloads language models automatically. OCR
runs locally on the device after its packages are installed. Online speech
sends text to Microsoft Edge voices only when you click **Speak** (or press a
speaker shortcut); playback may still need an audio player (`ffplay`, `afplay`
or `TRIO_AUDIO_PLAYER`).

## Install from a clean user environment

All installers install into the current user's home directory. Close Trio
before reinstalling or uninstalling.

### Linux and macOS

Download the installer script, then run it. It needs `sh`, `tar`, `awk`, `sed`,
`grep`, a SHA-256 tool (`sha256sum` or `shasum`) and `curl` or `wget`; these
are standard system tools on supported Linux/macOS systems.

```sh
curl -fsSL -o /tmp/trio-install.sh \
  https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.sh
sh /tmp/trio-install.sh
```

The script selects the matching asset for Linux x86_64, macOS Apple Silicon
or macOS Intel, downloads `latest.json`, `SHA256SUMS.txt` and the prebuilt
archive, checks the manifest repository/channel/asset name/size/checksum,
requires `latest.json` and `SHA256SUMS.txt` to agree, verifies the archive
SHA-256 and exact size, rejects manifests or downloads larger than the
updater's 1 GiB limit before extraction, rejects unsafe archive paths or
links, extracts the archive, and runs the installed app's `--install`
integration step. No Git checkout or Python is needed.

What it installs:

- **Linux:** app files in `$XDG_DATA_HOME/trio-translate/app` (default
  `~/.local/share/trio-translate/app`), launcher symlink
  `~/.local/bin/trio-translate`, desktop entry
  `$XDG_DATA_HOME/applications/local.trio.Translate.desktop`, and on X11
  without niri integration an autostart entry
  `$XDG_CONFIG_HOME/autostart/trio-translate-service.desktop`. If
  `$XDG_CONFIG_HOME/niri/config.kdl` exists, the existing optional niri
  integration is used instead of the background service. The launcher is
  available from the application menu and as `~/.local/bin/trio-translate`.
- **macOS:** app bundle `~/Applications/Trio Translate.app` and the per-user
  background shortcut login item
  `~/Library/LaunchAgents/local.trio.Translate.service.plist`. Open the app
  from Finder or Spotlight.
- **Windows:** app files in
  `%LOCALAPPDATA%\Programs\TrioTranslate\app`, Start Menu shortcut
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Trio Translate.lnk`,
  command launcher `%APPDATA%\trio-translate\trio-translate.cmd` and startup
  entry
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\trio-translate-service.cmd`.
  Launch from the Start Menu.

Existing settings, hotkey bindings, cache, optional tools, runtime-installed
optional packages and other files in Trio's user directories are never
overwritten by installation. A new
`settings.toml` is only written when one does not already exist, with an empty
proxy (direct connection) and the platform's default `[hotkeys]`. Unrelated
files at launcher, desktop-entry, startup or app-bundle locations are left
unchanged and reported as an error.

### Windows x86_64

In a normal (non-administrator) Windows PowerShell prompt:

```powershell
$u = "https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.ps1"
$f = Join-Path $env:TEMP "trio-install.ps1"
Invoke-WebRequest -UseBasicParsing $u -OutFile $f
powershell -NoProfile -ExecutionPolicy Bypass -File $f
```

The script downloads the matching prebuilt archive, verifies its SHA-256
checksum against both `latest.json` and `SHA256SUMS.txt`, extracts it into
`%LOCALAPPDATA%\Programs\TrioTranslate\app`, and runs
`TrioTranslate.exe --install` to create the Start Menu shortcut, launcher
script, background shortcut startup entry and default settings. No Python or
Git is required. It also requires the archive size to match `latest.json`,
rejects manifests or downloads larger than the updater's 1 GiB limit before
extraction, and rejects unsafe or unexpected archive entries before
extraction.

### Manual archive install

If you prefer to download an asset from the release page yourself, verify its
checksum first and then run the packaged app's integration step:

- **Linux:** extract `trio-translate-linux-x86_64.tar.gz` so that
  `~/.local/share/trio-translate/app/TrioTranslate` exists, then run
  `~/.local/share/trio-translate/app/TrioTranslate --install`.
- **macOS:** extract `trio-translate-macos-arm64.tar.gz` or the Intel archive
  and move `Trio Translate.app` to `~/Applications/Trio Translate.app`, then
  run
  `"$HOME/Applications/Trio Translate.app/Contents/MacOS/TrioTranslate" --install`.
- **Windows:** extract `trio-translate-windows-x86_64.zip` so that
  `%LOCALAPPDATA%\Programs\TrioTranslate\app\TrioTranslate.exe` exists, then
  run `%LOCALAPPDATA%\Programs\TrioTranslate\app\TrioTranslate.exe --install`.

For manual checksum verification on Linux/macOS:

```sh
shasum -a 256 trio-translate-<platform>.tar.gz   # or sha256sum
```

Compare the output with the matching line in `SHA256SUMS.txt` from the same
`latest` release.

## Updates

Trio has a visible **Update** entry in both interfaces:

- **Tk (all packaged builds):** click **Check for updates** in the header.
- **GTK (Linux source checkouts):** click **Update** in the header.

The update dialog checks the `latest` channel, shows the current version and
the target version/commit, and offers **Download and install update** when a
newer build is available. The updater:

1. Fetches `latest.json` and `SHA256SUMS.txt` only from the fixed official
   `latest` release URL and validates the repository, channel, version,
   commit, platform key, asset filename, size and matching SHA-256 values.
2. Constructs the asset URL from the fixed repository/tag and the whitelisted
   per-platform filename. It never follows a filename or URL supplied by the
   remote manifest.
3. Downloads to a private staging folder next to the installed app and
   verifies the SHA-256 again before unpacking. The archive is extracted with
   path-traversal and unsafe-link checks and must contain the expected app
   layout and executable.
4. Starts a small local helper script (`/bin/sh` on Linux/macOS, Windows
   PowerShell on Windows). The helper waits for Trio (and its background
   shortcut service) to exit. If either process does not exit before the wait
   timeout, the helper cancels the update before moving the app folder,
   preserves the current version, and writes an error asking the user to close
   other Trio windows and retry. Otherwise it moves the old app folder aside,
   puts the staged version in place, checks the expected executable is present,
   restarts Trio, and restarts the shortcut service if it was running.
5. Removes the old backup after a successful switch. If moving or placing the
   new files fails, or the helper cannot start the new version, it restores the
   previous app folder, relaunches it and writes an actionable error that the
   restored app shows on its next start. (The helper checks layout and
   executable presence; it cannot prove a newly launched build stays healthy
   after it starts.)

The installed app replaces only its own app folder and launchers. Settings
(including `[hotkeys]`), cache, tools, runtime-installed optional packages,
downloaded language models, and other user-directory contents are kept. A
running app is never overwritten in place; the swap happens after the app
process exits.

Run from a source checkout, the update dialog still checks and displays
versions, but one-click installation is disabled with a message explaining
that the packaged app is required.

### Network errors and recovery

- If the update server cannot be reached, the dialog shows the reason and
  suggests checking the internet connection or proxy. Nothing is downloaded
  or changed; click **Check again** later.
- A missing `latest` release (HTTP 404) or GitHub rate limit (HTTP 403/429)
  is reported as a retryable message.
- Interrupted downloads, wrong sizes and checksum mismatches are rejected with
  an actionable message. The current version continues to run because the
  staged files are not swapped in until verification succeeds.
- If the post-exit helper cannot swap or restart the new version, it restores
  the old version and the next launch shows the failure message. Re-run the
  update or use the installer to recover.
- If a Trio window or the shortcut service is still running when the wait
  timeout expires, the update is cancelled before any swap, the current app is
  kept intact, and the next launch shows an error asking you to close other
  Trio windows and retry.
- Update downloads use the configured `proxy` from `settings.toml` or the
  standard `HTTP_PROXY`/`HTTPS_PROXY` environment variables. The Linux/macOS
  install script uses `curl`/`wget` proxy environment settings; Windows
  PowerShell uses the system/Windows proxy configuration.

If an older version is running and cannot update itself, re-run the installer
commands above; they replace the installed app while preserving user data.

## Permissions and platform notes

- **All platforms:** installation and updates write only to the current
  user's directories. No administrator/root rights or background Windows
  service installation are used.
- **Global shortcuts:** the existing behavior is preserved. Windows uses
  `RegisterHotKey`, macOS uses Carbon hotkeys and a LaunchAgent, and Linux/X11
  uses `XGrabKey` with an autostart entry. Linux with niri uses niri's
  `config.kdl` bindings if that file exists; other Wayland desktops cannot
  register background global shortcuts and require desktop key bindings for
  `trio-translate --invoke`, `--selection` and `--screen`. Packaged builds
  always use the Tk window, including on Linux; GTK is only an optional source
  front end on Linux.
  In Tk, the **Settings** dialog edits and records the three bindings. On
  Windows, saving hotkeys ensures the single-instance background shortcut
  service is running and that service safely reloads the saved settings and
  re-registers the hotkeys without force-killing processes; failures are shown
  in the UI and logged to the per-user `service.log`. On macOS and Linux/X11,
  restart the background shortcut service (or log out/in) after saving. On
  niri, the dialog writes `settings.toml` only and does not update
  `config.kdl`; run `install.py` again to regenerate the binds.
- **Windows:** elevated applications block synthetic `Ctrl+C` for selection
  translation; copy and paste manually in that case. Windows x86_64 is the
  only packaged Windows target. The `--install`/`--uninstall` integration and
  post-exit update/uninstall helpers use the built-in Windows PowerShell.
  Linux/macOS helpers use `/bin/sh`.
- **macOS:** selection translation needs **Accessibility** permission and
  screen capture needs **Screen Recording** permission in System Settings >
  Privacy & Security. Global hotkey registration itself does not need
  Accessibility.
- **Linux:** X11 global shortcuts need `DISPLAY`. Wayland/niri limits are the
  same as the source documentation. Linux x86_64 is the only packaged Linux
  target. The packaged Tk build reads X11 PRIMARY directly; on Wayland,
  selection translation needs a focused window and `wl-clipboard` (`wl-paste`)
  when available, and otherwise reports the limitation and asks you to paste.
  Screenshot shortcuts need external capture tools (`slurp`/`grim` or another
  supported capture tool), which are not bundled.
- **macOS runner note:** CI builds Apple Silicon packages on `macos-15` and
  Intel packages on `macos-15-intel`. GitHub has announced that Intel macOS
  runners will eventually be retired; if that happens the Intel build needs a
  replacement runner or the platform support must be reconsidered.

## macOS Gatekeeper and unsigned builds

This repository currently has **no Apple Developer ID certificate and no
notarization credentials configured**. The macOS packages are therefore
**unsigned and not notarized** unless a maintainer configures the optional
signing secrets described below. Do not assume the default build is signed or
notarized.

If macOS blocks the first launch (for example, “Trio Translate cannot be
opened because Apple cannot check it for malicious software”):

1. Open **Finder**, go to `~/Applications`, and locate **Trio Translate.app**.
2. **Control-click** (or right-click) the app and choose **Open**.
3. In the dialog, click **Open** to confirm launching this unsigned app.
4. If the app was quarantined and still will not open, either use
   **System Settings > Privacy & Security > Open Anyway**, or run:

   ```sh
   xattr -dr com.apple.quarantine "$HOME/Applications/Trio Translate.app"
   ```

   Then open the app normally. This quarantine removal is a user action; the
   installer does not claim the app is signed or bypass Gatekeeper silently.

When Apple credentials are later available, add these GitHub Actions secrets
to the repository: `MACOS_CERTIFICATE_P12_BASE64`,
`MACOS_CERTIFICATE_PASSWORD`, `MACOS_SIGNING_IDENTITY` (for example
`Developer ID Application: Your Name (TEAMID)`), and optionally
`MACOS_NOTARY_APPLE_ID`, `MACOS_NOTARY_TEAM_ID`, `MACOS_NOTARY_APP_PASSWORD`.
The workflow's optional macOS step then imports the Developer ID certificate,
signs the app with hardened runtime and timestamping, submits it to
`notarytool` when notary credentials are present, and staples the ticket. If
those secrets are absent the workflow deliberately produces the unsigned
build described above.

## Uninstall

Quit Trio first, then use the installer script with `--uninstall` (Linux/
macOS) or `-Uninstall` (Windows). The script finds the installed app and runs
the packaged app's own `--uninstall` cleanup.

**Linux and macOS:**

```sh
curl -fsSL -o /tmp/trio-install.sh \
  https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.sh
sh /tmp/trio-install.sh --uninstall
```

**Windows PowerShell:**

```powershell
$u = "https://raw.githubusercontent.com/QLLLL07/trio-translate-cross-platform/main/install.ps1"
$f = Join-Path $env:TEMP "trio-install.ps1"
Invoke-WebRequest -UseBasicParsing $u -OutFile $f
powershell -NoProfile -ExecutionPolicy Bypass -File $f -Uninstall
```

The uninstaller removes only Trio-owned integration files and the installed
app folder after Trio exits. If Trio or the shortcut service is still running
when the helper's wait times out, the helper aborts before deleting the app
folder, writes an actionable error, and leaves no half-removed installation;
close all Trio windows and run the uninstall again.

- Linux: `~/.local/bin/trio-translate` symlink, the desktop entry, the owned
  X11 autostart entry, Trio's niri shortcut lines/window rule (with the
  existing backup behavior), and the app folder
  `$XDG_DATA_HOME/trio-translate/app`.
- macOS: the LaunchAgent
  `~/Library/LaunchAgents/local.trio.Translate.service.plist` and
  `~/Applications/Trio Translate.app`.
- Windows: the launcher cmd, the owned startup cmd, the owned Start Menu
  shortcut and `%LOCALAPPDATA%\Programs\TrioTranslate\app`.

Settings (`settings.toml`), hotkeys, cache, optional tools, runtime-installed
optional packages, Argos language models and other files under the user data
directories are intentionally kept. Unrelated files with the same names or
locations are never deleted. Source checkouts continue to use
`python install.py --uninstall`.

## Maintainer build and release process

The workflow is `.github/workflows/release.yml`:

- **Automatic:** every successful push to `main` builds all four platforms on
  native runners (Windows x86_64, macOS arm64, macOS Intel, Linux x86_64),
  normalizes archive metadata, uploads per-platform artifacts and publishes a
  replacement `latest` release/tag with the four packages,
  `SHA256SUMS.txt` and `latest.json`.
- **Least privilege:** workflow-level permissions are `contents: read`; only
  the publish job has `contents: write`, using the repository's
  `GITHUB_TOKEN`. No private keys or third-party release actions are needed.
- **Recorded build data:** `scripts/write_build_info.py` writes the version,
  full commit SHA and release tag into `build_info.py` (bundled into the
  frozen app) and `build-info.json`; the manifest and release notes record the
  same commit/version. The app never runs Git.
- **Manual formal release:** run **Build and publish releases** via
  `workflow_dispatch` on the `main` branch (the build job only runs on
  `refs/heads/main`), set `version` (for example `1.1.0`) and
  `release_tag` (for example `v1.1.0`). The workflow creates a non-prerelease
  GitHub Release at that tag and, by default (`update_latest`), also
  refreshes the `latest` channel with the same verified assets. Set
  `update_latest` to false to publish only the formal release. Existing
  formal tags are never overwritten. Update `VERSION` in `build_info.py` on
  `main` as part of a formal release commit (or pass `version`) so subsequent
  rolling builds do not revert to an older version number; bumping it also
  updates the version shown by rolling `main` builds.
- **Signed macOS builds:** configure the optional secrets listed above; the
  signing/notarization step is skipped cleanly when they are absent. When
  enabled, the workflow normalizes the macOS app bundle (Info.plist and bundled
  icon) before signing/notarizing and packages the signed bundle afterwards,
  so packaging does not invalidate the signature.
