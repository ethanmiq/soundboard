# Builds the app and publishes it to downloads.ethmai.com, where the app's update button finds it.
# Bump VERSION in soundboard.py first. Usage:
#   .\publish.ps1 -FromRelease -Notes "Added X|Fixed Y"   (separate notes with |)
# -FromRelease (the normal way): push a tag like v1.0.1 first; GitHub Actions builds and signs it,
#   then this copies that release's installer and zip to the download site.
# Without it, they're built on this PC instead (the installer only if Inno Setup is installed), unsigned.
param([string]$Notes = "", [switch]$SkipBuild, [switch]$FromRelease)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$version = (.\.venv\Scripts\python -c "import re;print(re.search(r'^VERSION = \""(.+?)\""', open('soundboard.py',encoding='utf-8').read(), re.M).group(1))").Trim()
$file = "Soundboard-$version-windows.zip"
$zip = "dist\$file"
$setupFile = "Soundboard-$version-setup.exe"
$setup = "dist\$setupFile"
New-Item -ItemType Directory -Force dist | Out-Null
if ($FromRelease) {
  gh release download "v$version" --repo ethanmiq/soundboard --pattern $file --pattern $setupFile --dir dist --clobber
  if ($LASTEXITCODE) { throw "No GitHub release v$version with $file yet. Push the tag and wait for the workflow." }
} else {
  if (-not $SkipBuild) { & .\build.ps1 }
  Copy-Item "dist\Soundboard-windows.zip" $zip -Force
}
$info = [ordered]@{
  version = $version
  date    = (Get-Date -Format "yyyy-MM-dd")
  file    = $file
  size    = (Get-Item $zip).Length
  sha256  = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  notes   = @($Notes -split "\|" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}
# the installer is what the download page offers and what 1.0.3+ updates with; older versions use the zip
if (Test-Path $setup) {
  $info.setup = [ordered]@{
    file   = $setupFile
    size   = (Get-Item $setup).Length
    sha256 = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
  }
} else { Write-Warning "No $setupFile, so this release only has the zip." }
$json = "dist\latest.json"
[IO.File]::WriteAllText((Join-Path $PWD $json), ($info | ConvertTo-Json -Compress))

# cf lives in the downloads project; uploading the zip first means latest.json never points at a missing file
$cf = Join-Path $PSScriptRoot "..\downloads\node_modules\.bin\cf.cmd"
& $cf r2 objects put "soundboard/$file" --bucket-name ethmai-downloads --file (Join-Path $PSScriptRoot $zip) --content-type application/zip -q
if ($LASTEXITCODE) { throw "Uploading the zip failed" }
if ($info.setup) {
  & $cf r2 objects put "soundboard/$setupFile" --bucket-name ethmai-downloads --file (Join-Path $PSScriptRoot $setup) --content-type application/vnd.microsoft.portable-executable -q
  if ($LASTEXITCODE) { throw "Uploading the installer failed" }
}
& $cf r2 objects put "soundboard/latest.json" --bucket-name ethmai-downloads --file (Join-Path $PSScriptRoot $json) --content-type application/json -q
if ($LASTEXITCODE) { throw "Uploading latest.json failed" }
Write-Host "Published Soundboard $version ($([math]::Round($info.size / 1MB, 1)) MB) to https://downloads.ethmai.com/"
