<#
.SYNOPSIS
  Colab 云端 SSH + nohup 后台任务调度、30 秒落地探活、轮询等待、打包下载与清理工具。

.PARAMETER Direct
  让 Colab CLI 直接连接，适用于 SSH 和下载。

.EXAMPLE
  # 后台启动跑图并检查 run.log 是否产生输出。
  .\cloud\cloud_ssh_run.ps1 -Session my-colab-session -Action run -Cmd "python3 -u /content/run_jobs.py --jobs /content/jobs_demo_batch.json"

  # 直连查询进程、云端 PNG 数与最新日志。
  .\cloud\cloud_ssh_run.ps1 -Session my-colab-session -Action status -Direct

  # 轮询后台任务直到结束或达到等待上限。
  .\cloud\cloud_ssh_run.ps1 -Session my-colab-session -Action wait -MaxMinutes 30

  # 打包下载并校验 PNG 数量与签名。
  .\cloud\cloud_ssh_run.ps1 -Session my-colab-session -Action pack -OutDir ".\out\demo_batch" -ArchiveName "demo_batch.tar"

  # 本地核对后清理云端产出与归档。
  .\cloud\cloud_ssh_run.ps1 -Session my-colab-session -Action clean -ArchiveName "demo_batch.tar"
#>
param(
  [Parameter(Mandatory = $true)]
  [string]$Session,

  [Parameter(Mandatory = $true)]
  [ValidateSet('run', 'status', 'wait', 'pack', 'clean')]
  [string]$Action,

  [string]$Cmd = "",
  [string]$LogFile = "/content/logs/run.log",
  [string]$PidFile = "/content/logs/run.pid",
  [string]$RemoteOutDir = "/content/output",
  [int]$WaitStartSec = 30,
  [int]$PollSec = 30,
  [int]$MaxMinutes = 30,
  [string]$ArchiveName = "batch_out.tar",
  [string]$OutDir = "",
  [switch]$Direct
)

$ErrorActionPreference = 'Stop'

try {
  if (((chcp) -replace '\D', '') -eq '65001') {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
  }
} catch { }

$wrapper = Join-Path $PSScriptRoot "colab_via_proxy.py"
$wrapperArgs = @()
if ($Direct) { $wrapperArgs += '--direct' }

if (-not (Test-Path -LiteralPath $wrapper)) {
  Write-Host "[ERROR] 找不到 Colab 包装脚本: $wrapper" -ForegroundColor Red
  exit 2
}

function Invoke-ColabCli([string[]]$commandArgs, [int]$hardTimeoutSec) {
  $oldTimeout = $env:COLAB_HARD_TIMEOUT
  # PowerShell 5.1 wraps native stderr in error records when redirecting it.
  $ErrorActionPreference = 'Continue'
  try {
    $env:COLAB_HARD_TIMEOUT = [string]$hardTimeoutSec
    $out = & python $wrapper @wrapperArgs @commandArgs 2>&1
    $rc = $LASTEXITCODE
    return @{ Code = $rc; Output = @($out | ForEach-Object { "$_" }) }
  } finally {
    if ($null -eq $oldTimeout) { Remove-Item Env:COLAB_HARD_TIMEOUT -ErrorAction SilentlyContinue }
    else { $env:COLAB_HARD_TIMEOUT = $oldTimeout }
  }
}

function Invoke-ColabSsh([string]$bashScript, [int]$hardTimeoutSec = 60) {
  $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($bashScript))
  $remoteCmd = "echo $b64 | base64 -d | bash"
  return (Invoke-ColabCli -commandArgs @('ssh', '-s', $Session, '--', 'bash', '-lc', $remoteCmd) -hardTimeoutSec $hardTimeoutSec)
}

function Invoke-ColabDownload([string]$remotePath, [string]$localPath, [int]$hardTimeoutSec = 300) {
  return (Invoke-ColabCli -commandArgs @('download', '-s', $Session, $remotePath, $localPath) -hardTimeoutSec $hardTimeoutSec)
}

switch ($Action) {
  'run' {
    if ([string]::IsNullOrWhiteSpace($Cmd)) {
      Write-Host "[ERROR] -Action run 必须提供 -Cmd 参数" -ForegroundColor Red
      exit 2
    }
    $logDir = ($LogFile -replace '/[^/]+$', '')
    if (-not $logDir) { $logDir = "/content/logs" }
    $launchScript = @"
set -e
mkdir -p '$logDir' '$RemoteOutDir'
rm -f '$LogFile' '$PidFile'
nohup bash -lc $([char]39)$($Cmd.Replace("'", "'""'""'"))$([char]39) > '$LogFile' 2>&1 < /dev/null &
PID=`$!
echo "`$PID" > '$PidFile'
echo "LAUNCHED_PID=`$PID"
"@
    Write-Host "[run] 通过 colab ssh 后台启动任务 (session=$Session)..." -ForegroundColor Cyan
    $res = Invoke-ColabSsh $launchScript 60
    $res.Output | ForEach-Object { Write-Host "  $_" }
    if ($res.Code -ne 0) {
      Write-Host "[ERROR] SSH 后台启动失败 (rc=$($res.Code))" -ForegroundColor Red
      exit $res.Code
    }

    # 在 WaitStartSec 内检查日志是否已创建且非空。
    $deadline = (Get-Date).AddSeconds($WaitStartSec)
    $landed = $false
    while ((Get-Date) -lt $deadline) {
      Start-Sleep -Seconds 5
      $probeScript = @"
PID=`$(cat '$PidFile' 2>/dev/null || echo '')
ALIVE=0
if [ -n "`$PID" ] && kill -0 "`$PID" 2>/dev/null; then ALIVE=1; fi
LOG_BYTES=0
if [ -f '$LogFile' ]; then LOG_BYTES=`$(wc -c < '$LogFile'); fi
echo "PROBE alive=`$ALIVE pid=`$PID log_bytes=`$LOG_BYTES"
if [ -f '$LogFile' ] && [ "`$LOG_BYTES" -gt 0 ]; then
  head -n 8 '$LogFile'
fi
"@
      $pr = Invoke-ColabSsh $probeScript 45
      if ($pr.Code -eq 0) {
        $probeLine = ($pr.Output | Where-Object { $_ -like 'PROBE *' } | Select-Object -First 1)
        if ($probeLine) { Write-Host "  $probeLine" -ForegroundColor DarkGray }
        if ($probeLine -match 'log_bytes=([1-9]\d*)') {
          $landed = $true
          Write-Host "[OK] 远端任务已落地并产出日志！" -ForegroundColor Green
          $pr.Output | Where-Object { $_ -notlike 'PROBE *' } | ForEach-Object { Write-Host "  | $_" }
          break
        }
      }
    }
    if (-not $landed) {
      Write-Host "[ERROR] 启动后 ${WaitStartSec}s 内未检测到 $LogFile 落地或有输出，判定通道/脚本异常，请立刻排查（勿干等）！" -ForegroundColor Red
      exit 3
    }
  }

  'status' {
    $statusScript = @"
PID=`$(cat '$PidFile' 2>/dev/null || echo '')
ALIVE=0
if [ -n "`$PID" ] && kill -0 "`$PID" 2>/dev/null; then ALIVE=1; fi
PNG_N=`$(find '$RemoteOutDir' -maxdepth 2 -type f -name '*.png' 2>/dev/null | wc -l)
COMFY_CODE=`$(curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8188/system_stats || echo '000')
echo "STATUS alive=`$ALIVE pid=`$PID png=`$PNG_N comfy_http=`$COMFY_CODE"
echo "--- tail $LogFile ---"
tail -n 15 '$LogFile' 2>/dev/null || echo "(no log yet)"
"@
    $res = Invoke-ColabSsh $statusScript 45
    $res.Output | ForEach-Object { Write-Host $_ }
    exit $res.Code
  }

  'wait' {
    $deadline = (Get-Date).AddMinutes($MaxMinutes)
    Write-Host "[wait] 开始轮询后台任务（每 ${PollSec}s 一次，上限 ${MaxMinutes} 分钟）..." -ForegroundColor Cyan
    while ((Get-Date) -lt $deadline) {
      $checkScript = @"
PID=`$(cat '$PidFile' 2>/dev/null || echo '')
ALIVE=0
if [ -n "`$PID" ] && kill -0 "`$PID" 2>/dev/null; then ALIVE=1; fi
PNG_N=`$(find '$RemoteOutDir' -maxdepth 2 -type f -name '*.png' 2>/dev/null | wc -l)
LAST=`$(tail -n 1 '$LogFile' 2>/dev/null || echo '(no log)')
echo "WAIT alive=`$ALIVE pid=`$PID png=`$PNG_N last=`$LAST"
"@
      $res = Invoke-ColabSsh $checkScript 45
      if ($res.Code -ne 0) {
        Write-Host ("  [{0}] 探活 SSH 临时波动 (rc={1})，远端后台不受影响，{2}s 后重试..." -f (Get-Date -Format 'HH:mm:ss'), $res.Code, $PollSec) -ForegroundColor Yellow
      } else {
        $line = ($res.Output | Where-Object { $_ -like 'WAIT *' } | Select-Object -First 1)
        Write-Host ("  [{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $line)
        if ($line -match 'alive=0') {
          Write-Host "[OK] 远端后台任务已结束！最后 10 行日志：" -ForegroundColor Green
          $tailRes = Invoke-ColabSsh "tail -n 10 '$LogFile' 2>/dev/null || true" 45
          $tailRes.Output | ForEach-Object { Write-Host "  | $_" }
          exit 0
        }
      }
      Start-Sleep -Seconds $PollSec
    }
    Write-Host "[WARN] 达到 -MaxMinutes $MaxMinutes 上限，后台任务仍在运行（可先 pack 回收已出图片或继续 wait）。" -ForegroundColor Yellow
    exit 124
  }

  'pack' {
    if ([string]::IsNullOrWhiteSpace($OutDir)) {
      Write-Host "[ERROR] -Action pack 必须提供 -OutDir 本地落盘目录" -ForegroundColor Red
      exit 2
    }
    $remoteTar = "/content/$ArchiveName"
    $packScript = @"
set -euo pipefail
PNG_N=`$(find '$RemoteOutDir' -type f -iname '*.png' -printf '.' | wc -c)
if [ "`$PNG_N" -eq 0 ]; then
  echo "PACK_EMPTY png=0"
  exit 1
fi
rm -f '$remoteTar'
tar -cf '$remoteTar' -C '$RemoteOutDir' .
TAR_BYTES=`$(wc -c < '$remoteTar')
echo "PACK_OK png=`$PNG_N tar_bytes=`$TAR_BYTES"
"@
    Write-Host "[pack] 远端打包 $RemoteOutDir -> $remoteTar ..." -ForegroundColor Cyan
    $pr = Invoke-ColabSsh $packScript 120
    $pr.Output | ForEach-Object { Write-Host "  $_" }
    if ($pr.Code -ne 0) {
      Write-Host "[ERROR] 远端打包失败 (rc=$($pr.Code))" -ForegroundColor Red
      exit $pr.Code
    }

    $packLine = $pr.Output | Where-Object { $_ -like 'PACK_OK *' } | Select-Object -Last 1
    if (-not $packLine -or $packLine -notmatch '^PACK_OK png=([1-9][0-9]*) tar_bytes=[0-9]+\s*$') {
      Write-Host "[ERROR] 缺少有效的远端 PNG 张数。" -ForegroundColor Red
      exit 6
    }
    $remotePngCount = [long]$Matches[1]

    $outputDir = New-Item -ItemType Directory -Path $OutDir -Force
    $stagingDir = Join-Path $outputDir.FullName ('.pack-' + [guid]::NewGuid().ToString('N'))
    $extractDir = Join-Path $stagingDir 'extracted'
    $localTar = Join-Path $stagingDir 'download.tar'
    New-Item -ItemType Directory -Path $extractDir -Force | Out-Null
    try {
      Write-Host "[pack] 下载 $remoteTar -> $localTar ..." -ForegroundColor Cyan
      $dr = Invoke-ColabDownload $remoteTar $localTar 300
      $dr.Output | ForEach-Object { Write-Host "  $_" }
      if ($dr.Code -ne 0 -or -not (Test-Path -LiteralPath $localTar -PathType Leaf)) {
        Write-Host "[ERROR] 下载失败 (rc=$($dr.Code))，严禁清理云端！" -ForegroundColor Red
        exit 4
      }

      Write-Host "[pack] 本地解包并校验 PNG 数量与魔数..." -ForegroundColor Cyan
      & tar -xf $localTar -C $extractDir
      if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 本地 tar 解包失败！" -ForegroundColor Red
        exit 5
      }

      $pngs = @(Get-ChildItem -LiteralPath $extractDir -Recurse -Force -File | Where-Object { $_.Extension -eq '.png' })
      if ($pngs.Count -eq 0 -or $pngs.Count -ne $remotePngCount) {
        Write-Host "[ERROR] PNG 张数不符（远端=$remotePngCount，本次下载=$($pngs.Count)）。" -ForegroundColor Red
        exit 6
      }

      foreach ($png in $pngs) {
        $stream = [System.IO.File]::OpenRead($png.FullName)
        try {
          $reader = New-Object System.IO.BinaryReader($stream)
          $header = $reader.ReadBytes(8)
        } finally {
          $stream.Dispose()
        }
        if ([BitConverter]::ToString($header) -ne '89-50-4E-47-0D-0A-1A-0A') {
          Write-Host "[ERROR] PNG 签名无效：$($png.FullName)" -ForegroundColor Red
          exit 6
        }
      }

      & tar -xf $localTar -C $outputDir.FullName
      if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 写入输出目录失败！" -ForegroundColor Red
        exit 5
      }
      Write-Host "[OK] 本地核验完成：目录=$OutDir，PNG=$remotePngCount 张。" -ForegroundColor Green
    } finally {
      Remove-Item -LiteralPath $stagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host "提示：核对张数无误后，再单独执行 -Action clean 清理云端文件。" -ForegroundColor Yellow
  }

  'clean' {
    $remoteTar = "/content/$ArchiveName"
    $cleanScript = @"
rm -f '$RemoteOutDir'/*.png '$remoteTar'
LEFT=`$(find '$RemoteOutDir' -maxdepth 2 -type f -name '*.png' 2>/dev/null | wc -l)
echo "CLEAN_OK left_png=`$LEFT"
"@
    $cr = Invoke-ColabSsh $cleanScript 60
    $cr.Output | ForEach-Object { Write-Host "  $_" }
    exit $cr.Code
  }
}
