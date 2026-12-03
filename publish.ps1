# Builds the app and publishes it to downloads.ethmai.com, where the app's update button finds it.
# Bump VERSION in soundboard.py first. Usage:
#   .\publish.ps1 -Notes "Added X|Fixed Y"     (separate notes with |)
param([string]$Notes = "", [switch]$SkipBuild)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$version = (.\.venv\Scripts\python -c "import re;print(re.search(r'^VERSION = \""(.+?)\""', open('soundboard.py',encoding='utf-8').read(), re.M).group(1))").Trim()
if (-not $SkipBuild) { & .\build.ps1 }
$file = "Soundboard-$version-windows.zip"
$zip = "dist\$file"
Copy-Item "dist\Soundboard-windows.zip" $zip -Force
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
