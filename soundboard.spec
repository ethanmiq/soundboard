# PyInstaller build for the shareable Windows app. Run build.ps1 rather than this directly.
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

hidden = collect_submodules("av") + ["keyboard._winkeyboard"]
binaries = collect_dynamic_libs("av")

a = Analysis(
    ["soundboard.py"],
    binaries=binaries,
    datas=[("soundboard.ico", ".")],
    hiddenimports=hidden,
    excludes=["matplotlib", "PIL.ImageQt", "PyQt5", "PySide6", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Soundboard",
    icon="soundboard.ico",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Soundboard", upx=False)
