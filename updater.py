"""Update check and self-install for the packaged app.

downloads.ethmai.com/soundboard/latest.json describes the newest release:
  {"version": "1.0.3", "date": "2026-12-02", "file": "Soundboard-1.0.3-windows.zip",
   "size": 53000000, "sha256": "...", "notes": ["..."],
   "setup": {"file": "Soundboard-1.0.3-setup.exe", "size": 30000000, "sha256": "..."}}
"file" is the portable zip, which versions before 1.0.3 install by copying it over their folder.
Newer versions use "setup" when it's there: they download it, check its size and SHA-256, and hand
off to a small PowerShell script that waits for the app to exit, runs the installer silently into
the same folder (so a copy that was unzipped somewhere becomes a proper installed app, listed in
Settings > Apps) and reopens Soundboard. Without "setup" they fall back to the zip.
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
if ($Zip -like "*.exe") {
  try {
    $log = Join-Path ([IO.Path]::GetTempPath()) "soundboard-setup.log"
    $p = Start-Process -FilePath $Zip -Wait -PassThru -ArgumentList @(
      "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL", "/LOG=`"$log`"", "/DIR=`"$Dir`"")
  } finally {
    Start-Process -FilePath (Join-Path $Dir $Exe)
    Remove-Item -LiteralPath $Zip -Force -ErrorAction SilentlyContinue
  }
  return
}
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


def _valid(asset, suffix):
    return (isinstance(asset, dict) and all(k in asset for k in ("file", "sha256", "size"))
            and "/" not in asset["file"] and "\\" not in asset["file"] and asset["file"].lower().endswith(suffix))


def check(current):
    """Return the latest release info if it's newer than `current`, else None. Raises on network errors.
    info["asset"] is what to download: the installer when there is one, otherwise the zip."""
    with _get(f"{BASE}/latest.json", current) as r:
        info = json.load(r)
    if "version" not in info:
        raise ValueError("The update information is incomplete.")
    if _valid(info.get("setup"), ".exe"):
        info["asset"] = info["setup"]
    elif _valid(info, ".zip"):
        info["asset"] = {k: info[k] for k in ("file", "sha256", "size")}
    else:
        raise ValueError("The update information is invalid.")
    return info if parse_version(info["version"]) > parse_version(current) else None


def download(info, current, progress=None):
    """Download the release (installer or zip) to a temp file, verify it, and return its path."""
    asset = info["asset"]
    fd, path = tempfile.mkstemp(prefix="soundboard-", suffix=os.path.splitext(asset["file"])[1])
    h = hashlib.sha256()
    done = 0
    try:
        with os.fdopen(fd, "wb") as out, _get(f"{BASE}/{asset['file']}", current) as r:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(min(1.0, done / max(1, asset["size"])))
        if done != asset["size"] or h.hexdigest().lower() != asset["sha256"].lower():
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


def is_installed():
    """True if this copy was put here by Soundboard-setup.exe (it leaves its uninstaller beside the app)."""
    return getattr(sys, "frozen", False) and os.path.exists(os.path.join(install_dir(), "unins000.exe"))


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
