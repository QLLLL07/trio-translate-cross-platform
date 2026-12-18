# Trio Translate per-user installer for Windows x86_64 (PowerShell).
# No Python, Git or administrator rights are required.
param([switch]$Uninstall)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
} catch {}

$Repo = "QLLLL07/trio-translate-cross-platform"
$Base = "https://github.com/$Repo/releases/download/latest"
$Asset = "trio-translate-windows-x86_64.zip"
$MaxArchiveBytes = 1073741824

function Fail([string]$Message) {
    [Console]::Error.WriteLine("Trio Translate installer: $Message")
    exit 1
}

function Download([string]$Url, [string]$Output) {
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Output -TimeoutSec 60
    } catch {
        Fail "Couldn't download $Url. Check your internet connection or proxy and try again. ($($_.Exception.Message))"
    }
}

$Arch = $env:PROCESSOR_ARCHITEW6432
if (-not $Arch) { $Arch = $env:PROCESSOR_ARCHITECTURE }
if (-not $Arch) { $Arch = "AMD64" }
if ($Arch.ToUpperInvariant() -notin @("AMD64", "X86_64") -or -not [Environment]::Is64BitOperatingSystem) {
    Fail "Packaged builds are only available for Windows x86_64 (this machine reports $Arch)."
}

if ($Uninstall) {
    $AppDir = Join-Path $env:LOCALAPPDATA "Programs\TrioTranslate\app"
    $Exe = Join-Path $AppDir "TrioTranslate.exe"
    if (-not (Test-Path -LiteralPath $Exe)) {
        Fail "No packaged Trio Translate installation was found at $AppDir."
    }
    $proc = Start-Process -FilePath $Exe -ArgumentList '--uninstall' -PassThru -Wait
    if ($proc.ExitCode -ne 0) {
        Fail "The uninstall step failed. Quit Trio and run the uninstall command again."
    }
    Write-Host "Trio Translate was removed after exit. Settings, hotkeys, cache and user data were kept."
    exit 0
}

$TempDir = Join-Path ([IO.Path]::GetTempPath()) ("trio-install-" + [guid]::NewGuid().ToString("N"))
try {
    New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
    $ManifestPath = Join-Path $TempDir "latest.json"
    $ChecksumPath = Join-Path $TempDir "SHA256SUMS.txt"
    $ArchivePath = Join-Path $TempDir $Asset
    Write-Host "Downloading Trio Translate latest (windows-x86_64)..."
    Download "$Base/latest.json" $ManifestPath
    Download "$Base/SHA256SUMS.txt" $ChecksumPath
    Download "$Base/$Asset" $ArchivePath

    try {
        $Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        Fail "The latest release metadata could not be read. Nothing was installed."
    }
    if ($Manifest.schema -ne 1 -or $Manifest.repository -ne $Repo -or
        $Manifest.channel -ne "latest" -or
        [string]::IsNullOrWhiteSpace([string]$Manifest.version) -or
        (-not ([string]$Manifest.commit -match '^[0-9a-f]{7,40}$')) -or
        $null -eq $Manifest.assets -or
        $null -eq $Manifest.assets.'windows-x86_64') {
        Fail "The latest release metadata failed validation. Nothing was installed."
    }
    $Entry = $Manifest.assets.'windows-x86_64'
    $EntrySize = [int64]0
    if ($Entry.name -ne $Asset -or $Entry.sha256 -notmatch '^[0-9a-fA-F]{64}$' -or
        ($Entry.size -is [bool]) -or
        (-not ([int64]::TryParse([string]$Entry.size, [ref]$EntrySize))) -or
        $EntrySize -le 0) {
        Fail "The latest release metadata names an unexpected Windows asset. Nothing was installed."
    }
    if ($EntrySize -gt $MaxArchiveBytes) {
        Fail "The latest release metadata lists a download larger than the 1 GiB limit. Nothing was installed."
    }
    $ChecksumLine = Get-Content -LiteralPath $ChecksumPath -Encoding UTF8 |
        Where-Object { $_ -match "\s+\*?$([regex]::Escape($Asset))$" } |
        Select-Object -First 1
    if (-not $ChecksumLine) {
        Fail "The release checksum file is missing an entry for $Asset. Nothing was installed."
    }
    $ChecksumDigest = ($ChecksumLine -split '\s+')[0].ToLowerInvariant()
    if ($ChecksumDigest -notmatch '^[0-9a-f]{64}$') {
        Fail "The release checksum file has an invalid checksum for $Asset. Nothing was installed."
    }
    if ($ChecksumDigest -ne $Entry.sha256.ToLowerInvariant()) {
        Fail "The release manifest and checksum file do not match. Nothing was installed."
    }
    $ArchiveSize = [int64](Get-Item -LiteralPath $ArchivePath).Length
    if ($ArchiveSize -gt $MaxArchiveBytes) {
        Fail "The downloaded update is larger than the 1 GiB limit. Nothing was installed."
    }
    if ([int64]$ArchiveSize -ne $EntrySize) {
        Fail "The downloaded update did not match its expected size. Nothing was installed."
    }
    $ActualHash = (Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($ActualHash -ne $ChecksumDigest) {
        Fail "The downloaded update did not match its SHA-256 checksum. Nothing was installed."
    }

    $Stage = Join-Path $TempDir "stage"
    $ZipError = $null
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        $Zip = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
        try {
            $Seen = @{}
            foreach ($ZipEntry in $Zip.Entries) {
                if ($ZipEntry.FullName.Contains('\')) {
                    $ZipError = "The downloaded archive contains unsafe paths and was rejected. Nothing was installed."
                    break
                }
                $Name = $ZipEntry.FullName
                if ($Name.Length -eq 0 -or $Name -match '^/' -or
                    $Name -match '^[A-Za-z]:' -or
                    $Name -match '(^|/)\.\.(/|$)' -or
                    $Name -match '(^|/)\.(/|$)') {
                    $ZipError = "The downloaded archive contains unsafe paths and was rejected. Nothing was installed."
                    break
                }
                $Trimmed = $Name.TrimEnd('/')
                if ($Trimmed -ne "TrioTranslate" -and
                    -not $Trimmed.StartsWith("TrioTranslate/")) {
                    $ZipError = "The downloaded archive has an unexpected layout and was rejected. Nothing was installed."
                    break
                }
                $Mode = ($ZipEntry.ExternalAttributes -shr 16) -band 0xF000
                if ($Mode -eq 0xA000) {
                    $ZipError = "The downloaded archive contains unsupported links and was rejected. Nothing was installed."
                    break
                }
                if ($Seen.ContainsKey($Trimmed)) {
                    $ZipError = "The downloaded archive contains duplicate entries and was rejected. Nothing was installed."
                    break
                }
                $Seen[$Trimmed] = $true
            }
        } finally {
            $Zip.Dispose()
        }
    } catch {
        $ZipError = "The downloaded archive couldn't be inspected. Nothing was installed. ($($_.Exception.Message))"
    }
    if ($ZipError) {
        Fail $ZipError
    }
    Expand-Archive -LiteralPath $ArchivePath -DestinationPath $Stage -Force
    $NewApp = Join-Path $Stage "TrioTranslate"
    if (-not (Test-Path -LiteralPath $NewApp -PathType Container) -or
        -not (Test-Path -LiteralPath (Join-Path $NewApp "TrioTranslate.exe") -PathType Leaf)) {
        Fail "The downloaded Windows archive is incomplete. Nothing was installed."
    }
    $ProgramsDir = Join-Path $env:LOCALAPPDATA "Programs\TrioTranslate"
    $AppDir = Join-Path $ProgramsDir "app"
    $Backup = Join-Path $ProgramsDir (".app.trio-old-" + $PID)
    New-Item -ItemType Directory -Path $ProgramsDir -Force | Out-Null
    $HadOld = $false
    if (Test-Path -LiteralPath $AppDir) {
        if (-not (Test-Path -LiteralPath (Join-Path $AppDir "TrioTranslate.exe"))) {
            Fail "Unrelated folder at $AppDir. Left unchanged."
        }
        if (Test-Path -LiteralPath $Backup) {
            Remove-Item -LiteralPath $Backup -Recurse -Force -ErrorAction SilentlyContinue
        }
        try {
            Move-Item -LiteralPath $AppDir -Destination $Backup -Force -ErrorAction Stop
            $HadOld = $true
        } catch {
            Fail "Couldn't move the existing Trio app aside. Quit Trio and the shortcut service, then try again."
        }
    }
    try {
        Move-Item -LiteralPath $NewApp -Destination $AppDir -Force -ErrorAction Stop
    } catch {
        if ($HadOld) {
            try { Move-Item -LiteralPath $Backup -Destination $AppDir -Force -ErrorAction Stop } catch {}
        }
        Fail "Couldn't place the Trio app in $AppDir. The previous installation, if any, was restored."
    }
    $InstalledExe = Join-Path $AppDir "TrioTranslate.exe"
    $installProcess = Start-Process -FilePath $InstalledExe -ArgumentList '--install' -PassThru -Wait
    if ($installProcess.ExitCode -ne 0) {
        Remove-Item -LiteralPath $AppDir -Recurse -Force -ErrorAction SilentlyContinue
        if ($HadOld) {
            try {
                Move-Item -LiteralPath $Backup -Destination $AppDir -Force -ErrorAction Stop
                Start-Process -FilePath (Join-Path $AppDir "TrioTranslate.exe") -ArgumentList '--install' -Wait | Out-Null
            } catch {}
        }
        Fail "Couldn't configure Trio Translate. The previous installation, if any, was restored."
    }
    if ($HadOld) {
        Remove-Item -LiteralPath $Backup -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host "Installed Trio Translate $($Manifest.version) ($($Manifest.commit)) at $AppDir"
    Write-Host "Launch it from the Start Menu, or run `"$InstalledExe`"."
} finally {
    if ($TempDir -and (Test-Path -LiteralPath $TempDir)) {
        Remove-Item -LiteralPath $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
