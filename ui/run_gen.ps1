param(
  [Parameter(Mandatory = $true)]
  [string]$ArgsFile
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

if (-not (Test-Path -LiteralPath $ArgsFile -PathType Leaf)) {
  Write-Host "错误：找不到参数文件 $ArgsFile" -ForegroundColor Red
  exit 1
}

$raw = [System.IO.File]::ReadAllText($ArgsFile, [System.Text.Encoding]::UTF8)
$cfg = $raw | ConvertFrom-Json

$splat = @{}
if ($cfg.chars -and @($cfg.chars).Count -gt 0) {
  $splat['Char'] = @($cfg.chars | ForEach-Object { [string]$_ })
}
if ($cfg.themes -and @($cfg.themes).Count -gt 0) {
  $splat['Theme'] = @($cfg.themes | ForEach-Object { [string]$_ })
}
if ($cfg.scenes -and @($cfg.scenes).Count -gt 0) {
  $splat['Scene'] = @($cfg.scenes | ForEach-Object { [string]$_ })
}
if ($null -ne $cfg.count) { $splat['Count'] = [int]$cfg.count }
if ($null -ne $cfg.seed -and [int]$cfg.seed -ge 0) { $splat['Seed'] = [int]$cfg.seed }
if ($cfg.stop_time) { $splat['StopTime'] = [string]$cfg.stop_time }
if ([bool]$cfg.dry_run) { $splat['DryRun'] = $true }
if ([bool]$cfg.skip_hires) { $splat['SkipHires'] = $true }
if ($cfg.body) { $splat['Body'] = [string]$cfg.body }
if ($cfg.drop -and @($cfg.drop).Count -gt 0) {
  $splat['Drop'] = @($cfg.drop | ForEach-Object { [string]$_ })
}
if ([bool]$cfg.sfw) { $splat['Sfw'] = $true }
if ($cfg.ref) {
  $splat['Ref'] = [string]$cfg.ref
  if ($null -ne $cfg.cn_strength) { $splat['CnStrength'] = [double]$cfg.cn_strength }
  if ($cfg.cn_type) { $splat['CnType'] = [string]$cfg.cn_type }
  if ($null -ne $cfg.cn_end) { $splat['CnEnd'] = [double]$cfg.cn_end }
}
if ($null -ne $cfg.cfg -and [double]$cfg.cfg -gt 0) { $splat['Cfg'] = [double]$cfg.cfg }
if ($null -ne $cfg.hires_denoise -and [double]$cfg.hires_denoise -gt 0) { $splat['HiresDenoise'] = [double]$cfg.hires_denoise }
if ($null -ne $cfg.lora_str -and [double]$cfg.lora_str -ge 0) { $splat['LoraStr'] = [double]$cfg.lora_str }

$genScript = if ($env:COMFY_STUDIO_GEN_PS1) { $env:COMFY_STUDIO_GEN_PS1 } else { Join-Path (Split-Path -Parent $PSScriptRoot) 'gen-system\gen.ps1' }
& $genScript @splat
exit $LASTEXITCODE
