# Builds dist\Soundboard\Soundboard.exe, zips it to dist\Soundboard-windows.zip and, if Inno Setup is installed,
# wraps it into dist\Soundboard-<version>-setup.exe
Set-Location $PSScriptRoot
.\.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller==6.22.3
if ($LASTEXITCODE) { throw "pip install failed" }
.\.venv\Scripts\pyinstaller --noconfirm --clean --log-level WARN soundboard.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }
$zip = "dist\Soundboard-windows.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist\Soundboard" -DestinationPath $zip
Write-Host "Built $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)"
# the Windows installer, when Inno Setup is on this PC (GitHub Actions always builds it)
try { & .\installer\build-installer.ps1 } catch { Write-Host "Skipped the installer: $($_.Exception.Message)" }
Set-Location $PSScriptRoot
