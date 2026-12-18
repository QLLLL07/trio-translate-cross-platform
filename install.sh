#!/bin/sh
# Trio Translate per-user installer for Linux and macOS.
# No Python, Git or administrator rights are required.
set -eu

REPO="QLLLL07/trio-translate-cross-platform"
BASE="https://github.com/${REPO}/releases/download/latest"
MAX_ARCHIVE_BYTES=1073741824

fail() {
    printf 'Trio Translate installer: %s\n' "$1" >&2
    exit 1
}

download() {
    url="$1"
    output="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 20 -o "$output" "$url" || return 1
    elif command -v wget >/dev/null 2>&1; then
        wget -q --tries=3 --timeout=20 -O "$output" "$url" || return 1
    else
        fail "curl or wget is required to download Trio Translate."
    fi
}

manifest_top_field() {
    field="$1"
    awk -v field="\"$field\"" '
        $0 ~ ("^[[:space:]]*" field "[[:space:]]*:") {
            line=$0
            sub("^[[:space:]]*" field "[[:space:]]*:[[:space:]]*", "", line)
            sub(/,[[:space:]]*$/, "", line)
            if (line ~ /^".*"$/) { sub(/^"/, "", line); sub(/"$/, "", line) }
            print line
            exit
        }
    ' "$tmp_dir/latest.json"
}

manifest_asset_field() {
    key="$1"
    field="$2"
    awk -v key="\"$key\"" -v field="\"$field\"" '
        $0 ~ ("^[[:space:]]*" key "[[:space:]]*:[[:space:]]*[{]") {
            inblock=1
            next
        }
        inblock && $0 ~ "^[[:space:]]*[}],?[[:space:]]*$" {
            inblock=0
            next
        }
        inblock && $0 ~ ("^[[:space:]]*" field "[[:space:]]*:") {
            line=$0
            sub("^[[:space:]]*" field "[[:space:]]*:[[:space:]]*", "", line)
            sub(/,[[:space:]]*$/, "", line)
            if (line ~ /^".*"$/) { sub(/^"/, "", line); sub(/"$/, "", line) }
            print line
            exit
        }
    ' "$tmp_dir/latest.json"
}

os_name=$(uname -s 2>/dev/null || echo unknown)
arch_name=$(uname -m 2>/dev/null || echo unknown)
case "$os_name" in
    Linux)
        case "$arch_name" in
            x86_64|amd64)
                platform="linux-x86_64"
                asset="trio-translate-linux-x86_64.tar.gz"
                archive_root="TrioTranslate"
                ;;
            *)
                fail "Packaged builds are only available for Linux x86_64 (this machine reports $arch_name)."
                ;;
        esac
        ;;
    Darwin)
        case "$arch_name" in
            arm64|aarch64)
                platform="macos-arm64"
                asset="trio-translate-macos-arm64.tar.gz"
                archive_root="Trio Translate.app"
                ;;
            x86_64)
                platform="macos-x86_64"
                asset="trio-translate-macos-x86_64.tar.gz"
                archive_root="Trio Translate.app"
                ;;
            *)
                fail "Packaged builds are only available for macOS Apple Silicon (arm64) and Intel (x86_64); this Mac reports $arch_name."
                ;;
        esac
        ;;
    *)
        fail "This installer supports Linux and macOS. On Windows use install.ps1 in PowerShell."
        ;;
esac

if [ "${1:-}" = "--uninstall" ]; then
    if [ "$os_name" = "Darwin" ]; then
        app="$HOME/Applications/Trio Translate.app"
        exe="$app/Contents/MacOS/TrioTranslate"
    else
        data="${XDG_DATA_HOME:-$HOME/.local/share}/trio-translate"
        app="$data/app"
        exe="$app/TrioTranslate"
    fi
    if [ ! -x "$exe" ]; then
        fail "No packaged Trio Translate installation was found at $app."
    fi
    "$exe" --uninstall || fail "The uninstall step failed. Quit Trio and run the uninstall command again."
    printf 'Trio Translate was removed after exit. Settings, hotkeys, cache and user data were kept.\n'
    exit 0
fi

if [ "${1:-}" != "" ]; then
    fail "Usage: install.sh [--uninstall]"
fi

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/trio-install.XXXXXX") || fail "Couldn't create a temporary folder."
cleanup() {
    if [ -n "${tmp_dir:-}" ] && [ -d "$tmp_dir" ]; then
        rm -rf "$tmp_dir"
    fi
}
trap cleanup EXIT HUP INT TERM

printf 'Downloading Trio Translate latest (%s)...\n' "$platform"
download "$BASE/latest.json" "$tmp_dir/latest.json" || fail "Couldn't download the latest release manifest. Check your internet connection or proxy and try again."
download "$BASE/SHA256SUMS.txt" "$tmp_dir/SHA256SUMS.txt" || fail "Couldn't download the release checksums. Check your internet connection or proxy and try again."
download "$BASE/$asset" "$tmp_dir/$asset" || fail "Couldn't download $asset. Check your internet connection or proxy and try again."

manifest_schema=$(manifest_top_field schema)
manifest_repository=$(manifest_top_field repository)
manifest_channel=$(manifest_top_field channel)
manifest_version=$(manifest_top_field version)
manifest_commit=$(manifest_top_field commit)
manifest_name=$(manifest_asset_field "$platform" name)
manifest_sha=$(manifest_asset_field "$platform" sha256 | tr 'A-F' 'a-f')
manifest_size=$(manifest_asset_field "$platform" size)

if [ "$manifest_schema" != "1" ] \
        || [ "$manifest_repository" != "$REPO" ] \
        || [ "$manifest_channel" != "latest" ] \
        || [ -z "$manifest_version" ] \
        || ! printf '%s\n' "$manifest_commit" | grep -Eq '^[0-9a-f]{7,40}$' \
        || [ "$manifest_name" != "$asset" ]; then
    fail "The latest release metadata failed validation. Nothing was installed."
fi
if ! printf '%s\n' "$manifest_sha" | grep -Eq '^[0-9a-f]{64}$'; then
    fail "The latest release metadata has an invalid checksum. Nothing was installed."
fi
case "$manifest_size" in
    ''|*[!0-9]*)
        fail "The latest release metadata has an invalid download size. Nothing was installed."
        ;;
esac
if [ "${#manifest_size}" -gt 10 ] || [ "$manifest_size" -le 0 ]; then
    fail "The latest release metadata has an invalid download size. Nothing was installed."
fi
if [ "$manifest_size" -gt "$MAX_ARCHIVE_BYTES" ]; then
    fail "The latest release metadata lists a download larger than the 1 GiB limit. Nothing was installed."
fi

expected=$(awk -v name="$asset" '{
    digest=$1; file=$2; sub(/^\*/, "", file)
    if (file == name) { print digest; exit }
}' "$tmp_dir/SHA256SUMS.txt" | tr 'A-F' 'a-f')
if ! printf '%s\n' "$expected" | grep -Eq '^[0-9a-f]{64}$'; then
    fail "The release checksum file is missing a valid checksum for $asset. Nothing was installed."
fi
if [ "$manifest_sha" != "$expected" ]; then
    fail "The latest release metadata and checksum file do not match. Nothing was installed."
fi
actual_size=$(wc -c < "$tmp_dir/$asset" | tr -d '[:space:]')
if [ "$actual_size" -gt "$MAX_ARCHIVE_BYTES" ]; then
    fail "The downloaded update is larger than the 1 GiB limit. Nothing was installed."
fi
if [ "$actual_size" != "$manifest_size" ]; then
    fail "The downloaded update did not match its expected size. Nothing was installed."
fi
if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$tmp_dir/$asset" | awk '{ print $1 }')
elif command -v shasum >/dev/null 2>&1; then
    actual=$(shasum -a 256 "$tmp_dir/$asset" | awk '{ print $1 }')
else
    fail "sha256sum or shasum is required to verify the download."
fi
actual=$(printf '%s\n' "$actual" | tr 'A-F' 'a-f')
if [ "$actual" != "$expected" ]; then
    fail "The downloaded update did not match its SHA-256 checksum. Nothing was installed."
fi

version="$manifest_version"
commit="$manifest_commit"

if ! tar -tzf "$tmp_dir/$asset" > "$tmp_dir/archive-list.txt"; then
    fail "Couldn't inspect the downloaded archive. Nothing was installed."
fi
if ! awk -v root="$archive_root" '
    {
        name=$0
        sub(/\/+$/, "", name)
        if (name == "" || name ~ /\\/ || name ~ /^\// || name ~ /^[A-Za-z]:/ ||
            name ~ /(^|\/)\.\.(\/|$)/ || name ~ /(^|\/)\.(\/|$)/) {
            bad=1
            exit
        }
        if (name != root && index(name, root "/") != 1) {
            bad=1
            exit
        }
    }
    END { exit bad ? 1 : 0 }
' "$tmp_dir/archive-list.txt"; then
    fail "The downloaded archive contains unsafe paths and was rejected. Nothing was installed."
fi
if ! tar -tvzf "$tmp_dir/$asset" > "$tmp_dir/archive-verbose.txt"; then
    fail "Couldn't inspect the downloaded archive links. Nothing was installed."
fi
if ! awk -v root="$archive_root" '
    {
        if (substr($0, 1, 1) != "l") next
        arrow=index($0, " -> ")
        if (arrow == 0) { bad=1; exit }
        target=substr($0, arrow + 4)
        rpos=index($0, root)
        if (rpos == 0) { bad=1; exit }
        member=substr($0, rpos, arrow - rpos)
        sub(/[[:space:]]+$/, "", member)
        if (member == root) {
            rel=""
        } else if (index(member, root "/") == 1) {
            rel=substr(member, length(root) + 2)
        } else {
            bad=1
            exit
        }
        if (target == "" || target ~ /^\// || target ~ /\\/ || target ~ /^[A-Za-z]:/) {
            bad=1
            exit
        }
        count=split(rel, parts, "/")
        depth=count - 1
        if (depth < 0) depth=0
        link_count=split(target, link_parts, "/")
        for (i=1; i<=link_count; i++) {
            if (link_parts[i] == "" || link_parts[i] == ".") continue
            if (link_parts[i] == "..") {
                if (depth == 0) { bad=1; exit }
                depth--
            } else {
                depth++
            }
        }
    }
    END { exit bad ? 1 : 0 }
' "$tmp_dir/archive-verbose.txt"; then
    fail "The downloaded archive contains unsafe links and was rejected. Nothing was installed."
fi

mkdir -p "$tmp_dir/stage" || fail "Couldn't create an extraction folder."
tar -xzf "$tmp_dir/$asset" -C "$tmp_dir/stage" || fail "Couldn't unpack the downloaded archive. Nothing was installed."

if [ "$os_name" = "Darwin" ]; then
    new_app="$tmp_dir/stage/Trio Translate.app"
    if [ ! -d "$new_app" ] || [ -L "$new_app" ] \
            || [ ! -f "$new_app/Contents/MacOS/TrioTranslate" ] \
            || [ ! -f "$new_app/Contents/Info.plist" ]; then
        fail "The downloaded macOS app archive is incomplete. Nothing was installed."
    fi
    if ! grep -q 'local.trio.Translate' "$new_app/Contents/Info.plist"; then
        fail "The downloaded macOS app has an unexpected bundle identifier. Nothing was installed."
    fi
    apps_dir="$HOME/Applications"
    mkdir -p "$apps_dir" || fail "Couldn't create $apps_dir."
    app="$apps_dir/Trio Translate.app"
    backup="$apps_dir/.Trio Translate.app.trio-old-$$"
    had_old=0
    if [ -e "$app" ]; then
        if [ ! -f "$app/Contents/Info.plist" ] || ! grep -q 'local.trio.Translate' "$app/Contents/Info.plist"; then
            fail "Unrelated app or file at $app. Left unchanged."
        fi
        mv "$app" "$backup" || fail "Couldn't move the existing Trio app aside. Quit Trio and try again."
        had_old=1
    fi
    if ! mv "$new_app" "$app"; then
        if [ "$had_old" = 1 ]; then mv "$backup" "$app" 2>/dev/null || true; fi
        fail "Couldn't place the Trio app in $app. Nothing was changed."
    fi
    if ! "$app/Contents/MacOS/TrioTranslate" --install; then
        rm -rf "$app" 2>/dev/null || true
        if [ "$had_old" = 1 ]; then
            mv "$backup" "$app" 2>/dev/null || true
            "$app/Contents/MacOS/TrioTranslate" --install >/dev/null 2>&1 || true
        fi
        fail "Couldn't configure the Trio app. The previous installation, if any, was restored."
    fi
    if [ "$had_old" = 1 ]; then rm -rf "$backup" 2>/dev/null || true; fi
    printf 'Installed Trio Translate %s (%s) at %s\n' "$version" "$commit" "$app"
    printf 'Open it from Finder, Spotlight, or ~/Applications. If macOS blocks the unsigned app on first launch, right-click it and choose Open; see the README for Gatekeeper steps.\n'
else
    new_app="$tmp_dir/stage/TrioTranslate"
    if [ ! -d "$new_app" ] || [ -L "$new_app" ] \
            || [ ! -f "$new_app/TrioTranslate" ] || [ ! -f "$new_app/launch" ] \
            || [ ! -f "$new_app/trio.svg" ]; then
        fail "The downloaded Linux archive is incomplete. Nothing was installed."
    fi
    data="${XDG_DATA_HOME:-$HOME/.local/share}/trio-translate"
    mkdir -p "$data" || fail "Couldn't create $data."
    app="$data/app"
    backup="$data/.app.trio-old-$$"
    had_old=0
    if [ -e "$app" ]; then
        if [ ! -f "$app/TrioTranslate" ] || [ ! -f "$app/launch" ] || [ ! -f "$app/trio.svg" ]; then
            fail "Unrelated folder at $app. Left unchanged."
        fi
        mv "$app" "$backup" || fail "Couldn't move the existing Trio app aside. Quit Trio and try again."
        had_old=1
    fi
    if ! mv "$new_app" "$app"; then
        if [ "$had_old" = 1 ]; then mv "$backup" "$app" 2>/dev/null || true; fi
        fail "Couldn't place the Trio app in $app. Nothing was changed."
    fi
    if ! "$app/TrioTranslate" --install; then
        rm -rf "$app" 2>/dev/null || true
        if [ "$had_old" = 1 ]; then
            mv "$backup" "$app" 2>/dev/null || true
            "$app/TrioTranslate" --install >/dev/null 2>&1 || true
        fi
        fail "Couldn't configure Trio Translate. The previous installation, if any, was restored."
    fi
    if [ "$had_old" = 1 ]; then rm -rf "$backup" 2>/dev/null || true; fi
    printf 'Installed Trio Translate %s (%s) at %s\n' "$version" "$commit" "$app"
    printf 'Launch it from your application menu, or run %s/.local/bin/trio-translate.\n' "$HOME"
fi
