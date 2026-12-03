# Builds the app and publishes it to downloads.ethmai.com, where the app's update button finds it.
# Bump VERSION in soundboard.py first. Usage:
#   .\publish.ps1 -FromRelease -Notes "Added X|Fixed Y"   (separate notes with |)
# -FromRelease (the normal way): push a tag like v1.0.1 first; GitHub Actions builds and signs it,
#   then this copies that release's zip to the download site.
# Without it, the zip is built on this PC instead, and it isn't signed.
param([string]$Notes = "", [switch]$SkipBuild, [switch]$FromRelease)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$version = (.\.venv\Scripts\python -c "import re;print(re.search(r'^VERSION = \""(.+?)\""', open('soundboard.py',encoding='utf-8').read(), re.M).group(1))").Trim()
$file = "Soundboard-$version-windows.zip"
$zip = "dist\$file"
New-Item -ItemType Directory -Force dist | Out-Null
if ($FromRelease) {
  gh release download "v$version" --repo ethanmiq/soundboard --pattern $file --dir dist --clobber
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
$json = "dist\latest.json"
[IO.File]::WriteAllText((Join-Path $PWD $json), ($info | ConvertTo-Json -Compress))

# cf lives in the downloads project; uploading the zip first means latest.json never points at a missing file
$cf = Join-Path $PSScriptRoot "..\downloads\node_modules\.bin\cf.cmd"
& $cf r2 objects put "soundboard/$file" --bucket-name ethmai-downloads --file (Join-Path $PSScriptRoot $zip) --content-type application/zip -q
if ($LASTEXITCODE) { throw "Uploading the zip failed" }
& $cf r2 objects put "soundboard/latest.json" --bucket-name ethmai-downloads --file (Join-Path $PSScriptRoot $json) --content-type application/json -q
if ($LASTEXITCODE) { throw "Uploading latest.json failed" }
Write-Host "Published Soundboard $version ($([math]::Round($info.size / 1MB, 1)) MB) to https://downloads.ethmai.com/"
