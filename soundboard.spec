# PyInstaller build for the shareable Windows app. Run build.ps1 (or the GitHub Actions workflow) rather than this directly.
import re

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

# product name and version are stamped into the exe so the signed file says exactly what it is
VERSION = re.search(r'^VERSION = "(.+?)"', open("soundboard.py", encoding="utf-8").read(), re.M).group(1)
nums = tuple(int(x) for x in VERSION.split("."))
nums = (nums + (0, 0, 0, 0))[:4]
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=nums, prodvers=nums),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Soundboard contributors"),
            StringStruct("FileDescription", "Soundboard"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "Soundboard"),
            StringStruct("LegalCopyright", "MIT License"),
            StringStruct("OriginalFilename", "Soundboard.exe"),
            StringStruct("ProductName", "Soundboard"),
            StringStruct("ProductVersion", VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

hidden = collect_submodules("av") + ["keyboard._winkeyboard"]
binaries = collect_dynamic_libs("av")

a = Analysis(
    ["soundboard.py"],
    binaries=binaries,
    datas=[("soundboard.ico", "."), ("assets/logo-*.png", "assets")],
    hiddenimports=hidden,
    excludes=["matplotlib", "PIL.ImageQt", "PyQt5", "PySide6", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Soundboard",
    icon="soundboard.ico",
    version=version_info,
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Soundboard", upx=False)
