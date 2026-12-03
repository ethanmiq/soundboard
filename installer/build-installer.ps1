# Wraps a built app folder (dist\Soundboard by default) into Soundboard-<version>-setup.exe with Inno Setup 6.
# Used by build.ps1 and the GitHub Actions workflow. Install Inno Setup from https://jrsoftware.org/isinfo.php
# (or `choco install innosetup`) to build the installer locally.
param([string]$AppDir = "..\dist\Soundboard", [string]$OutDir = "..\dist", [string]$Version = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $Version) {
  $Version = (Select-String -Path ..\soundboard.py -Pattern '^VERSION = "(.+?)"').Matches[0].Groups[1].Value
}
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
  $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) { throw "Inno Setup 6 isn't installed, so the installer wasn't built." }

$AppDir = (Resolve-Path $AppDir).Path
New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
& $iscc /Q "/DAppVersion=$Version" "/DAppDir=$AppDir" "/DOutDir=$OutDir" soundboard.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
$setup = Join-Path $OutDir "Soundboard-$Version-setup.exe"
Write-Host "Built $setup ($([math]::Round((Get-Item $setup).Length / 1MB, 1)) MB)"
