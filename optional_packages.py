"""Runtime installation of Trio's optional feature packages.

Packaged Trio builds do not contain a usable system Python, so they cannot
shell out to an external ``python -m pip`` to add optional features.  The
frozen package therefore bundles pip and this module calls pip's CLI entry
point in-process, installing a fixed allowlist of feature requirements into a
persistent per-user directory below ``platforms.user_dir("data")``.

Only the feature names in :data:`FEATURES` are accepted.  Callers never pass
arbitrary pip requirement strings, and every pip invocation uses
``--only-binary=:all:`` so packages are never built from source inside the
application process.

Installation is transactional.  pip always writes into a fresh temporary
stage directory below ``optional-packages``; after pip succeeds the stage is
atomically renamed to a new generation directory and a small JSON manifest is
atomically replaced to point at that generation and list its enabled
features.  The new generation is populated with both the requested features
and the previously enabled features recorded in the manifest, so it is
self-contained.  Any failure before the manifest switch removes only the new
stage/generation, leaving the previous active manifest and generation
completely unchanged.  In particular, this never tries to restore files into
a directory whose loaded ``.pyd``/DLL files may be locked on Windows.  Old
generations are retained for the lifetime of the current process and stale
staging/generation directories may be removed on a later startup when
possible.
"""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
import importlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import uuid

import platforms


OPTIONAL_DIR_NAME = "optional-packages"
MANIFEST_NAME = "active.json"
GENERATION_PREFIX = "generation-"
STAGE_PREFIX = ".stage-"
_MANIFEST_KEYS = frozenset({"generation", "features"})
_SAFE_GENERATION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@dataclass(frozen=True)
class OptionalFeature:
    """Description of one installable optional feature group."""

    name: str
    title: str
    description: str
    packages: tuple[str, ...]
    modules: tuple[str, ...]
    note: str = ""

    def as_dict(self, installed=None):
        data = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "packages": list(self.packages),
            "requirements": list(self.packages),
            "modules": list(self.modules),
            "note": self.note,
        }
        if installed is not None:
            data["installed"] = bool(installed)
        return data


# Keep the versions aligned with pyproject.toml's optional-dependencies extras.
FEATURES = {
    "ocr": OptionalFeature(
        name="ocr",
        title="Local OCR",
        description="Local screenshot text recognition with RapidOCR and ONNX Runtime.",
        packages=("rapidocr==3.10.1", "onnxruntime==1.32.0"),
        modules=("rapidocr", "onnxruntime"),
    ),
    "speech": OptionalFeature(
        name="speech",
        title="Online speech",
        description="Online Edge TTS voices. Playback still uses a system audio player.",
        packages=("edge-tts==7.4.2",),
        modules=("edge_tts",),
        note="System voices do not need this package; playback needs ffplay, "
             "afplay or TRIO_AUDIO_PLAYER.",
    ),
    "offline": OptionalFeature(
        name="offline",
        title="Offline translation runtime",
        description="Argos Translate runtime for local translation without network calls.",
        packages=("argostranslate>=1.9",),
        modules=("argostranslate",),
        note="Installs only the runtime. Argos language models are a separate "
             "explicit step and are not downloaded or installed here.",
    ),
}
OPTIONAL_FEATURES = FEATURES
FEATURE_NAMES = tuple(FEATURES)


@dataclass(frozen=True)
class InstallResult:
    """Result returned by :func:`install_features` for UI/background callers."""

    success: bool
    message: str
    installed: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    requested: tuple[str, ...] = ()
    log: str = ""

    @property
    def ok(self):
        return self.success

    def as_dict(self):
        return {
            "success": self.success,
            "ok": self.success,
            "message": self.message,
            "installed": list(self.installed),
            "failed": list(self.failed),
            "requested": list(self.requested),
            "log": self.log,
        }

    def __bool__(self):
        return self.success

    def __getitem__(self, key):
        return self.as_dict()[key]

    def get(self, key, default=None):
        return self.as_dict().get(key, default)


_INSTALL_LOCK = threading.Lock()
_DLL_LOCK = threading.Lock()
_DLL_HANDLES = []
_DLL_DIRECTORIES = set()
_CLEANUP_LOCK = threading.Lock()
_CLEANUP_DONE = False
_SEEN_GENERATIONS = set()
_ACTIVATED_GENERATION_TEXTS = set()


def optional_packages_dir():
    """Persistent per-user directory for runtime-installed optional packages."""
    return platforms.user_dir("data") / OPTIONAL_DIR_NAME


# Convenient aliases for callers and older/newer settings code.
packages_dir = optional_packages_dir
optional_dir = optional_packages_dir


def get_feature(name):
    """Return the :class:`OptionalFeature` for a fixed feature name."""
    try:
        return FEATURES[name]
    except (KeyError, TypeError):
        allowed = ", ".join(FEATURE_NAMES)
        raise ValueError(
            f"Unknown optional feature {name!r}. Choose from: {allowed}."
        ) from None


def _normalize_feature_names(selected):
    if isinstance(selected, str):
        selected = (selected,)
    elif selected is None:
        selected = ()
    else:
        try:
            selected = tuple(selected)
        except TypeError:
            allowed = ", ".join(FEATURE_NAMES)
            raise ValueError(
                "Optional features must be a feature name or a list of feature "
                f"names. Choose from: {allowed}."
            ) from None
    names = []
    for name in selected:
        feature = get_feature(name)
        if feature.name not in names:
            names.append(feature.name)
    return tuple(names)


def _merge_feature_names(*groups):
    names = []
    for group in groups:
        for name in group:
            if name not in names:
                names.append(name)
    return tuple(names)


def _is_safe_generation_name(name):
    """Return True only for a plain generated directory basename."""
    return (
        isinstance(name, str)
        and bool(name)
        and name not in (".", "..")
        and name != MANIFEST_NAME
        and _SAFE_GENERATION_RE.fullmatch(name) is not None
    )


def _safe_generation_path(name):
    if not _is_safe_generation_name(name):
        return None
    base = optional_packages_dir()
    path = base / name
    if path.parent != base:
        return None
    return path


def _generation_directory(name):
    """Return the validated active generation directory, or None."""
    path = _safe_generation_path(name)
    if path is None:
        return None
    try:
        if path.is_symlink() or not path.is_dir():
            return None
        if path.resolve().parent != optional_packages_dir().resolve():
            return None
    except OSError:
        return None
    return path


def _validate_manifest(data):
    """Strictly validate the active manifest and return (generation, features)."""
    if not isinstance(data, dict):
        return None
    if set(data.keys()) != _MANIFEST_KEYS:
        return None
    generation = data.get("generation")
    if not _is_safe_generation_name(generation):
        return None
    features = data.get("features")
    if not isinstance(features, list):
        return None
    names = []
    for name in features:
        if not isinstance(name, str) or name not in FEATURES:
            return None
        if name in names:
            return None
        names.append(name)
    return generation, tuple(names)


def _read_active_manifest():
    """Read and strictly validate the active manifest, ignoring bad files."""
    manifest = optional_packages_dir() / MANIFEST_NAME
    try:
        if manifest.is_symlink() or not manifest.is_file():
            return None
        with manifest.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    return _validate_manifest(data)


def _active_generation_dir(state=None):
    if state is None:
        state = _read_active_manifest()
    if state is None:
        return None
    generation_name = state[0]
    _SEEN_GENERATIONS.add(generation_name)
    return _generation_directory(generation_name)


def _is_generated_entry_name(name):
    return name.startswith(STAGE_PREFIX) or name.startswith(GENERATION_PREFIX)


def _remove_path(path):
    """Best-effort removal of a newly created stage or generation directory."""
    if path is None:
        return
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    except Exception:
        pass


def _cleanup_stale_entries(active_name=None):
    """Best-effort startup cleanup of stale stages and old generations."""
    global _CLEANUP_DONE
    with _CLEANUP_LOCK:
        if _CLEANUP_DONE:
            return
        _CLEANUP_DONE = True
    base = optional_packages_dir()
    if not base.is_dir():
        return
    protected = set(_SEEN_GENERATIONS)
    if active_name:
        protected.add(active_name)
    try:
        entries = list(base.iterdir())
    except Exception:
        return
    for entry in entries:
        name = entry.name
        if name in protected or not _is_generated_entry_name(name):
            continue
        try:
            if entry.is_symlink() or entry.is_file():
                entry.unlink()
            elif entry.is_dir():
                shutil.rmtree(entry)
        except Exception:
            # Locked or otherwise busy leftovers are harmless and may be
            # cleaned up by a later process.
            pass


def _new_generation_name():
    base = optional_packages_dir()
    for _attempt in range(100):
        name = f"{GENERATION_PREFIX}{uuid.uuid4().hex}"
        if not (base / name).exists():
            return name
    raise RuntimeError("Couldn't allocate a new optional package generation")


def _write_manifest_atomic(generation_name, features):
    """Atomically replace the active manifest via a temporary JSON file."""
    base = optional_packages_dir()
    manifest = base / MANIFEST_NAME
    payload = {
        "generation": generation_name,
        "features": list(features),
    }
    descriptor, temp_name = tempfile.mkstemp(
        prefix=".manifest-", suffix=".tmp", dir=str(base))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor = -1
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, manifest)
    except Exception:
        if descriptor != -1:
            try:
                os.close(descriptor)
            except OSError:
                pass
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def list_features():
    """List optional features with requirements, descriptions and status.

    Returns a fresh list of plain dictionaries so Tk or other callers can
    display the result without mutating module state.
    """
    return [
        feature.as_dict(installed=is_feature_installed(feature.name))
        for feature in FEATURES.values()
    ]


describe_features = list_features


def requirements_for(selected):
    """Return the fixed pip requirement strings for selected feature names.

    Raises :class:`ValueError` for unknown feature names; arbitrary package
    names are never accepted.
    """
    requirements = []
    for name in _normalize_feature_names(selected):
        for requirement in get_feature(name).packages:
            if requirement not in requirements:
                requirements.append(requirement)
    return tuple(requirements)


def _module_search_dirs():
    directories = []
    generation = _active_generation_dir()
    if generation is not None:
        directories.append(generation)
    base = optional_packages_dir()
    if base.is_dir():
        directories.append(base)
    return directories


def _module_available(module):
    try:
        if importlib.util.find_spec(module) is not None:
            return True
    except (ImportError, ValueError, AttributeError, OSError):
        pass
    for directory in _module_search_dirs():
        try:
            spec = importlib.machinery.PathFinder.find_spec(
                module, [str(directory)])
        except (ImportError, ValueError, OSError):
            spec = None
        if spec is not None:
            return True
    return False


def is_feature_installed(name):
    """True when every import module for the feature can be found.

    Modules are looked up in the active manifest generation first, with the
    existing ``optional-packages`` root entries kept as a legacy fallback.
    """
    feature = get_feature(name)
    importlib.invalidate_caches()
    return all(_module_available(module) for module in feature.modules)


def installed_features():
    """Return a mapping of every fixed feature name to its installed state."""
    return {name: is_feature_installed(name) for name in FEATURE_NAMES}


def _windows_dll_directories(directory, skip_names=(), prune_generated=False):
    candidates = [directory]
    if not directory.is_dir():
        return candidates
    skipped = set(skip_names)
    try:
        for root, dirs, files in os.walk(directory):
            root_path = Path(root)
            if root_path == directory:
                kept = []
                for name in dirs:
                    if name in skipped:
                        continue
                    if prune_generated and _is_generated_entry_name(name):
                        continue
                    kept.append(name)
                dirs[:] = kept
            if any(name.lower().endswith((".dll", ".pyd"))
                   for name in files):
                if root_path not in candidates:
                    candidates.append(root_path)
    except OSError:
        pass
    return candidates


def _register_windows_dll_directories(directory, skip_names=(),
                                      prune_generated=False):
    """Register generation DLL folders on Windows and retain their handles."""
    if not platforms.is_windows() or not hasattr(os, "add_dll_directory"):
        return
    if not directory.is_dir():
        return
    for candidate in _windows_dll_directories(
            directory, skip_names=skip_names,
            prune_generated=prune_generated):
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate)
        with _DLL_LOCK:
            if resolved in _DLL_DIRECTORIES:
                continue
            try:
                handle = os.add_dll_directory(resolved)
            except (OSError, AttributeError):
                continue
            # Keep every handle alive for the lifetime of the process so
            # extension modules such as onnxruntime can load their DLLs.
            _DLL_HANDLES.append(handle)
            _DLL_DIRECTORIES.add(resolved)


def activate_dependency_path():
    """Make the active optional package generation importable early.

    When the active manifest names a valid generation, that generation is put
    at the front of ``sys.path`` and the legacy ``optional-packages`` root is
    kept right behind it as a fallback for old direct installations.  Old
    generations are never deleted during the current process.  On Windows
    every directory containing DLLs/``.pyd`` files in the active generation is
    registered with ``os.add_dll_directory`` and its handle is retained.
    """
    base = optional_packages_dir()
    state = _read_active_manifest()
    generation = _active_generation_dir(state)
    active_name = state[0] if state is not None else None
    _cleanup_stale_entries(active_name)

    base_text = str(base)
    generation_text = str(generation) if generation is not None else None

    for old in list(_ACTIVATED_GENERATION_TEXTS):
        if old == generation_text:
            continue
        while old in sys.path:
            sys.path.remove(old)
        _ACTIVATED_GENERATION_TEXTS.discard(old)

    if generation is not None:
        while generation_text in sys.path:
            sys.path.remove(generation_text)
        while base_text in sys.path:
            sys.path.remove(base_text)
        sys.path.insert(0, generation_text)
        sys.path.insert(1, base_text)
        _ACTIVATED_GENERATION_TEXTS.add(generation_text)
        importlib.invalidate_caches()
        _register_windows_dll_directories(generation)
        _register_windows_dll_directories(
            base,
            skip_names=(generation.name,),
            prune_generated=True,
        )
        return generation

    while base_text in sys.path:
        sys.path.remove(base_text)
    sys.path.insert(0, base_text)
    importlib.invalidate_caches()
    _register_windows_dll_directories(base, prune_generated=True)
    return base


activate = activate_dependency_path
activate_external_dependencies = activate_dependency_path


def _pip_cli_main():
    """Import pip's in-process CLI entry point from the bundled pip package."""
    from pip._internal.cli.main import main as pip_main
    return pip_main


def _run_pip(arguments):
    """Run pip in the current process and return (exit code, combined output)."""
    try:
        pip_main = _pip_cli_main()
    except Exception as error:
        return 1, f"The bundled package installer (pip) is unavailable: {error}"
    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = pip_main(list(arguments))
    except SystemExit as error:
        code = error.code
    except Exception as error:
        stderr.write(f"{type(error).__name__}: {error}\n")
        code = 1
    if code is None:
        code = 0
    elif not isinstance(code, int):
        code = 0 if code is False else 1
    output = "\n".join(
        part.strip() for part in (stdout.getvalue(), stderr.getvalue())
        if part.strip()
    )
    return code, output


def _tail(text, limit=4000):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


def _notify(progress, message):
    if progress is None:
        return
    try:
        progress(message)
    except Exception:
        pass


def install_features(selected, progress=None):
    """Install one or more allowlisted optional features in a background thread.

    ``selected`` is an iterable of feature names from :data:`FEATURES` (or a
    single name).  The function never raises for invalid selections, pip
    failures or locked directories; it returns an :class:`InstallResult` with
    a user-readable ``message``.

    pip installs into a fresh staging directory below ``optional-packages``,
    never into the currently active generation.  Previously enabled feature
    names are read from the strictly validated local manifest and included
    with the new selection so the new generation contains the complete set.
    After pip succeeds the stage is renamed to a new generation and the active
    manifest is replaced atomically.  If anything fails before that switch,
    the new stage/generation is removed while the previous active manifest and
    generation remain completely unchanged.
    """
    try:
        requested = _normalize_feature_names(selected)
    except ValueError as error:
        return InstallResult(False, str(error))
    if not requested:
        return InstallResult(False, "Select at least one optional feature.")
    titles = ", ".join(get_feature(name).title for name in requested)

    if not _INSTALL_LOCK.acquire(blocking=False):
        return InstallResult(
            False,
            "Another optional package installation is already running. "
            "Wait for it to finish and try again.",
            failed=requested,
            requested=requested,
        )

    base = optional_packages_dir()
    stage = None
    generation_path = None
    committed = False
    log = ""
    try:
        if base.exists() and not base.is_dir():
            return InstallResult(
                False,
                f"The optional package path {base} is not a directory. "
                "Existing files were left unchanged.",
                failed=requested,
                requested=requested,
            )
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            return InstallResult(
                False,
                f"Couldn't create the optional package directory: {error}",
                failed=requested,
                requested=requested,
            )

        # The manifest is the only trusted local record of currently enabled
        # feature names; invalid files are ignored and fall back to legacy.
        state = _read_active_manifest()
        existing_features = state[1] if state is not None else ()
        if state is not None:
            _SEEN_GENERATIONS.add(state[0])
        _cleanup_stale_entries(state[0] if state is not None else None)

        target_features = _merge_feature_names(existing_features, requested)
        requirements = requirements_for(target_features)

        try:
            stage = Path(tempfile.mkdtemp(
                prefix=STAGE_PREFIX, dir=str(base)))
        except OSError as error:
            return InstallResult(
                False,
                "Couldn't create a temporary staging directory for optional "
                f"packages: {error}. Existing optional packages and settings "
                "were kept unchanged.",
                failed=requested,
                requested=requested,
            )

        _notify(progress, f"Installing optional features: {titles}…")
        arguments = [
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--only-binary=:all:",
            "--upgrade",
            "--target",
            str(stage),
            *requirements,
        ]
        code, log = _run_pip(arguments)
        if code != 0:
            _remove_path(stage)
            stage = None
            message = (
                f"Couldn't install optional features: {titles}. "
                "Existing optional packages and settings were kept unchanged."
            )
            detail = _tail(log)
            if detail:
                message += f"\n{detail}"
            return InstallResult(
                False,
                message,
                failed=requested,
                requested=requested,
                log=log,
            )

        generation_name = _new_generation_name()
        generation_path = base / generation_name
        try:
            os.replace(stage, generation_path)
            stage = None
        except OSError as error:
            _remove_path(stage)
            stage = None
            _remove_path(generation_path)
            generation_path = None
            return InstallResult(
                False,
                f"Couldn't finalize optional features: {titles}. "
                "Existing optional packages and settings were kept unchanged. "
                f"({error})",
                failed=requested,
                requested=requested,
                log=log,
            )

        try:
            _write_manifest_atomic(generation_name, target_features)
        except Exception as error:
            _remove_path(generation_path)
            generation_path = None
            return InstallResult(
                False,
                f"Couldn't activate optional features: {titles}. "
                "Existing optional packages and settings were kept unchanged. "
                f"({error})",
                failed=requested,
                requested=requested,
                log=log,
            )
        committed = True
        _SEEN_GENERATIONS.add(generation_name)
        try:
            activate_dependency_path()
        except Exception:
            # The manifest switch already succeeded; activation can be
            # retried by the next call/process without touching the new files.
            pass

        _notify(progress, f"Installed optional features: {titles}.")
        message = f"Installed optional features: {titles}."
        if "offline" in requested:
            message += (
                " Argos language models are not included; install a matching "
                "language model separately before using offline translation."
            )
        return InstallResult(
            True,
            message,
            installed=requested,
            requested=requested,
            log=log,
        )
    except Exception as error:
        if committed:
            message = f"Installed optional features: {titles}."
            return InstallResult(
                True,
                message,
                installed=requested,
                requested=requested,
                log=log,
            )
        _remove_path(stage)
        _remove_path(generation_path)
        message = (
            f"Couldn't install optional features: {titles}. "
            "Existing optional packages and settings were kept unchanged. "
            f"({type(error).__name__}: {error})"
        )
        return InstallResult(
            False,
            message,
            failed=requested,
            requested=requested,
            log=log,
        )
    finally:
        _INSTALL_LOCK.release()


install_optional_packages = install_features
install_selected = install_features
