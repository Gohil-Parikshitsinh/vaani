"""Microsoft Store Python file-redirection awareness.

The Microsoft Store build of Python is an MSIX-packaged app. Windows silently redirects its
writes under %APPDATA% and %LOCALAPPDATA% into a private per-package folder:
    %LOCALAPPDATA%\\Packages\\<PackageFamilyName>\\LocalCache\\Roaming\\...   (for %APPDATA%)
    %LOCALAPPDATA%\\Packages\\<PackageFamilyName>\\LocalCache\\Local\\...     (for %LOCALAPPDATA%)
Inside the Python process everything looks normal (the redirected file is visible at the
original path), but other programs, Explorer and the Tauri desktop app see nothing at the
original path. Found on the owner's PC: `python -m vaani serve` printed
`C:\\Users\\DELL\\AppData\\Roaming\\Vaani\\session.json`, which did not exist in Explorer.

This module only *reports* the real location so messages are truthful; the desktop app
(desktop-app/src-tauri/src/session.rs) independently searches the same package folders.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path, PureWindowsPath

_PACKAGE_PREFIX = "PythonSoftwareFoundation.Python."


def store_python_family(prefix: str | None = None) -> str | None:
    """Package family name (e.g. "PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0") when
    running under Microsoft Store Python, else None.

    Store Python's install folder is
    ...\\WindowsApps\\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0, i.e.
    "<name>_<version>_<arch>__<publisher id>"; the family name is "<name>_<publisher id>".
    """
    candidates = [prefix] if prefix is not None else [sys.base_prefix, sys.executable]
    for candidate in candidates:
        if not candidate:
            continue
        for part in PureWindowsPath(candidate).parts:
            if part.startswith(_PACKAGE_PREFIX) and "__" in part:
                name = part.split("_", 1)[0]
                publisher = part.rsplit("__", 1)[1]
                if name and publisher:
                    return f"{name}_{publisher}"
    return None


def redirected_location(
    path: str | os.PathLike[str],
    *,
    family: str | None,
    appdata: str | None,
    localappdata: str | None,
) -> Path | None:
    """Where Windows actually stores `path` for an MSIX-packaged Python, or None when no
    redirection applies (not Store Python, or `path` is outside %APPDATA%/%LOCALAPPDATA%)."""
    if not family or not localappdata:
        return None
    target = PureWindowsPath(path)
    local = PureWindowsPath(localappdata)
    package_root = Path(local / "Packages" / family / "LocalCache")
    # %LOCALAPPDATA%\Packages\... itself is never redirected again.
    if _is_relative_to(target, local / "Packages"):
        return None
    if appdata and _is_relative_to(target, PureWindowsPath(appdata)):
        return Path(package_root / "Roaming" / target.relative_to(PureWindowsPath(appdata)))
    if _is_relative_to(target, local):
        return Path(package_root / "Local" / target.relative_to(local))
    return None


def real_location(path: str | os.PathLike[str]) -> Path | None:
    """`redirected_location` for this process (Windows only)."""
    if os.name != "nt" or os.environ.get("VAANI_HOME"):
        return None
    return redirected_location(
        path,
        family=store_python_family(),
        appdata=os.environ.get("APPDATA"),
        localappdata=os.environ.get("LOCALAPPDATA"),
    )


def _is_relative_to(path: PureWindowsPath, base: PureWindowsPath) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True
