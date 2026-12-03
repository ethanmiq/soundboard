"""Update check and self-install for the packaged app.

downloads.ethmai.com/soundboard/latest.json describes the newest release:
  {"version": "1.0.1", "date": "2026-12-02", "file": "Soundboard-1.0.1-windows.zip",
   "size": 53000000, "sha256": "...", "notes": ["..."]}
Installing downloads the zip, checks its size and SHA-256, then hands off to a small PowerShell
script that waits for the app to exit, copies the new files over the install folder and reopens it.
Settings and sounds live in %APPDATA%, so they are never touched.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request

BASE = "https://downloads.ethmai.com/soundboard"
PAGE = "https://downloads.ethmai.com/#soundboard"
TIMEOUT = 15

INSTALLER_PS1 = r"""
param([string]$Zip, [string]$Dir, [string]$Exe, [int]$AppPid)
try { Wait-Process -Id $AppPid -Timeout 60 -ErrorAction Stop } catch {}
Start-Sleep -Milliseconds 800
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("soundboard-update-" + [guid]::NewGuid())
try {
  Expand-Archive -LiteralPath $Zip -DestinationPath $tmp -Force
  $src = Join-Path $tmp "Soundboard"
  if (-not (Test-Path -LiteralPath (Join-Path $src $Exe))) { $src = $tmp }
  robocopy $src $Dir /E /R:5 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
} finally {
  Start-Process -FilePath (Join-Path $Dir $Exe)
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $Zip -Force -ErrorAction SilentlyContinue
}
"""


def parse_version(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return (0,)


def _get(url, current):
    req = urllib.request.Request(url, headers={"User-Agent": f"Soundboard/{current}"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def check(current):
    """Return the latest release info if it's newer than `current`, else None. Raises on network errors."""
    with _get(f"{BASE}/latest.json", current) as r:
        info = json.load(r)
    if not all(k in info for k in ("version", "file", "sha256", "size")):
        raise ValueError("The update information is incomplete.")
    if "/" in info["file"] or "\\" in info["file"]:
        raise ValueError("The update information is invalid.")
    return info if parse_version(info["version"]) > parse_version(current) else None


def download(info, current, progress=None):
    """Download the release zip to a temp file, verify it, and return its path."""
    fd, path = tempfile.mkstemp(prefix="soundboard-", suffix=".zip")
    h = hashlib.sha256()
    done = 0
    try:
        with os.fdopen(fd, "wb") as out, _get(f"{BASE}/{info['file']}", current) as r:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(min(1.0, done / max(1, info["size"])))
        if done != info["size"] or h.hexdigest().lower() != info["sha256"].lower():
            raise ValueError("The download didn't match the published checksum, so it wasn't installed.")
        return path
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise


def install_dir():
    return os.path.dirname(sys.executable)


def can_install():
    """True if this is the packaged app and its folder is writable (not e.g. Program Files)."""
    if not getattr(sys, "frozen", False):
        return False
    probe = os.path.join(install_dir(), ".update-check")
    try:
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def launch_installer(zip_path):
    """Start the hand-off script. The caller must exit the app right after."""
    script = os.path.join(tempfile.gettempdir(), "soundboard-update.ps1")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(INSTALLER_PS1)
    subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
         "-File", script, "-Zip", zip_path, "-Dir", install_dir(), "-Exe", os.path.basename(sys.executable),
         "-AppPid", str(os.getpid())],
        # no DETACHED_PROCESS: PowerShell without a console exits at once. A hidden console is fine.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )
