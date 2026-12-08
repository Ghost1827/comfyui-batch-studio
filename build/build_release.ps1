param(
  [switch]$SkipVenvInstall
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvDir  = Join-Path $RepoRoot '.build_venv'
$VenvPy   = Join-Path $VenvDir 'Scripts\python.exe'
$ReqFile  = Join-Path $PSScriptRoot 'requirements-build.txt'
$SpecFile = Join-Path $PSScriptRoot 'comfyui_batch_studio.spec'
$IssFile  = Join-Path $PSScriptRoot 'installer.iss'
$RelDir   = Join-Path $RepoRoot 'dist\release'

Write-Host "=== [1/5] Checking isolated build venv ===" -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $VenvPy)) {
  python -m venv $VenvDir
}
if (-not $SkipVenvInstall) {
  & $VenvPy -m pip install -q -r $ReqFile
}

Write-Host "=== [2/5] Generating Windows .ico ===" -ForegroundColor Cyan
& $VenvPy (Join-Path $PSScriptRoot 'make_icon.py')

Write-Host "=== [3/5] Running PyInstaller ===" -ForegroundColor Cyan
$WorkDir = Join-Path $PSScriptRoot 'work'
$DistDir = Join-Path $RepoRoot 'dist'
if (Test-Path -LiteralPath (Join-Path $DistDir 'ComfyUI-Batch-Studio')) {
  Remove-Item -Recurse -Force (Join-Path $DistDir 'ComfyUI-Batch-Studio')
}
& $VenvPy -m PyInstaller --noconfirm --clean --workpath $WorkDir --distpath $DistDir $SpecFile
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

Write-Host "=== [4/5] Compiling Inno Setup installer ===" -ForegroundColor Cyan
$isccCandidates = @(
  (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
  (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
  'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
  'C:\Program Files\Inno Setup 6\ISCC.exe'
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

$Iscc = $isccCandidates | Select-Object -First 1
if (-not $Iscc) {
  throw "Inno Setup 6 (ISCC.exe) not found. Install via: winget install JRSoftware.InnoSetup"
}
& $Iscc $IssFile
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

Write-Host "=== [5/5] Generating SHA256SUMS.txt ===" -ForegroundColor Cyan
$setupExe = Get-ChildItem -Path $RelDir -Filter 'ComfyUI-Batch-Studio-Setup-*.exe' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $setupExe) { throw "Setup executable not found in $RelDir" }
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $setupExe.FullName).Hash.ToLowerInvariant()
$sumFile = Join-Path $RelDir 'SHA256SUMS.txt'
[System.IO.File]::WriteAllText($sumFile, "$hash  $($setupExe.Name)`n", (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "BUILD SUCCESS!" -ForegroundColor Green
Write-Host "  Installer : $($setupExe.FullName) ($([Math]::Round($setupExe.Length / 1MB, 2)) MB)"
Write-Host "  SHA256    : $hash"
Write-Host "  Checksums : $sumFile"
