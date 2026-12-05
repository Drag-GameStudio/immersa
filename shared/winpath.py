"""Finds the Claude Code executable even when this process was started with an old or short PATH
(Explorer, an installer, or a service started before Claude Code was installed): PATH from the registry plus the usual install folders."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

_cache: dict[str, str] = {}


def _registry_path() -> list[str]:
    if os.name != "nt":
        return []
    out: list[str] = []
    try:
        import winreg
        for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"), (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    val, _ = winreg.QueryValueEx(k, "Path")
                    out += [os.path.expandvars(p) for p in str(val).split(os.pathsep) if p.strip()]
            except OSError:
                pass
    except ImportError:
        pass
    return out


def _known_dirs() -> list[str]:
    h = Path.home()
    env = os.environ.get
    cand = [h / ".local" / "bin", h / ".claude" / "local", h / ".npm-global" / "bin", h / ".bun" / "bin", h / "AppData" / "Roaming" / "npm",
            Path(env("APPDATA", "")) / "npm", Path(env("LOCALAPPDATA", "")) / "Programs" / "claude", Path(env("LOCALAPPDATA", "")) / "AnthropicClaude",
            Path(env("ProgramFiles", r"C:\Program Files")) / "nodejs", Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    return [str(c) for c in cand if str(c) not in ("", ".")]


def claude_exe(cmd: str = "claude") -> str:
    """Full path of Claude Code, or the plain name if nothing is found (the caller then reports a clear error)."""
    if cmd in _cache and Path(_cache[cmd]).exists():
        return _cache[cmd]
    if os.path.isabs(cmd) and Path(cmd).exists():
        return cmd
    found = shutil.which(cmd)
    if not found:
        path = os.pathsep.join(dict.fromkeys([*os.environ.get("PATH", "").split(os.pathsep), *_registry_path(), *_known_dirs()]))
        found = shutil.which(cmd, path=path)
    if found:
        _cache[cmd] = found
        return found
    return cmd
