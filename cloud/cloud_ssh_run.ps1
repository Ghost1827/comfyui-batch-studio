<#
.SYNOPSIS
  Colab 云端 SSH + nohup 后台任务调度、30 秒落地探活、轮询等待、打包下载与清理工具。
  彻底替代易僵死/单队列堵塞的 `colab exec`。

.EXAMPLE
  # 1) 后台启动跑图并在 30 秒内自动校验 run.log 落地（未落地直接非 0 退出，绝不傻等 35 分钟）
  .\cloud\cloud_ssh_run.ps1 -Session cloud1207 -Action run -Cmd "python3 -u /content/run_jobs.py --jobs /content/jobs_part031_060.json"

  # 2) 随时查进程、云端 PNG 数与最新日志
  .\cloud\cloud_ssh_run.ps1 -Session cloud1207 -Action status

  # 3) 轻量轮询等到后台任务结束（默认每 30 秒探一次，单次 SSH 断线自动重试不丢远端进度）
  .\cloud\cloud_ssh_run.ps1 -Session cloud1207 -Action wait -MaxMinutes 30

  # 4) 打包下载到本地并自动校验 PNG 数量与魔数（不自动删云端！）
  .\cloud\cloud_ssh_run.ps1 -Session cloud1207 -Action pack -OutDir ".\out\cloud_batch_01" -ArchiveName "part031_060.tar"

  # 5) 本地核对无误后，再单独显式清理云端产出与 tar 包
  .\cloud\cloud_ssh_run.ps1 -Session cloud1207 -Action clean -ArchiveName "part031_060.tar"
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

$wrapper = if ($Direct) {
  (Join-Path $PSScriptRoot "colab_via_proxy.py")
} else {
  (Join-Path $PSScriptRoot "colab_via_proxy.py")
}

if (-not (Test-Path -LiteralPath $wrapper)) {
  Write-Host "[ERROR] 找不到 Colab 包装脚本: $wrapper" -ForegroundColor Red
  exit 2
}

function Invoke-ColabSsh([string]$bashScript, [int]$hardTimeoutSec = 60) {
  $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($bashScript))
  $remoteCmd = "echo $b64 | base64 -d | bash"
  $oldTimeout = $env:COLAB_HARD_TIMEOUT
  try {
    $env:COLAB_HARD_TIMEOUT = [string]$hardTimeoutSec
    $out = & python $wrapper ssh -s $Session -- bash -lc $remoteCmd 2>&1
    $rc = $LASTEXITCODE
    return @{ Code = $rc; Output = @($out | ForEach-Object { "$_" }) }
  } finally {
    if ($null -eq $oldTimeout) { Remove-Item Env:COLAB_HARD_TIMEOUT -ErrorAction SilentlyContinue }
    else { $env:COLAB_HARD_TIMEOUT = $oldTimeout }
  }
}

function Invoke-ColabDownload([string]$remotePath, [string]$localPath, [int]$hardTimeoutSec = 300) {
  $oldTimeout = $env:COLAB_HARD_TIMEOUT
  try {
    $env:COLAB_HARD_TIMEOUT = [string]$hardTimeoutSec
    $out = & python $wrapper download -s $Session $remotePath $localPath 2>&1
    $rc = $LASTEXITCODE
    return @{ Code = $rc; Output = @($out | ForEach-Object { "$_" }) }
  } finally {
    if ($null -eq $oldTimeout) { Remove-Item Env:COLAB_HARD_TIMEOUT -ErrorAction SilentlyContinue }
    else { $env:COLAB_HARD_TIMEOUT = $oldTimeout }
  }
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

    # 30 秒落地探活：确认日志已创建且非空（或进程已成功结束），防止白烧 CU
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
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
    $remoteTar = "/content/$ArchiveName"
    $packScript = @"
set -e
PNG_N=`$(find '$RemoteOutDir' -maxdepth 2 -type f -name '*.png' 2>/dev/null | wc -l)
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

    $localTar = Join-Path $OutDir $ArchiveName
    Write-Host "[pack] 下载 $remoteTar -> $localTar ..." -ForegroundColor Cyan
    $dr = Invoke-ColabDownload $remoteTar $localTar 300
    $dr.Output | ForEach-Object { Write-Host "  $_" }
    if ($dr.Code -ne 0 -or -not (Test-Path -LiteralPath $localTar)) {
      Write-Host "[ERROR] 下载失败 (rc=$($dr.Code))，严禁清理云端！" -ForegroundColor Red
      exit 4
    }

    Write-Host "[pack] 本地解包并校验 PNG 魔数..." -ForegroundColor Cyan
    & tar -xf $localTar -C $OutDir
    if ($LASTEXITCODE -ne 0) {
      Write-Host "[ERROR] 本地 tar 解包失败！" -ForegroundColor Red
      exit 5
    }
    Remove-Item -LiteralPath $localTar -Force -ErrorAction SilentlyContinue

    $pngs = @(Get-ChildItem -LiteralPath $OutDir -Filter *.png -File)
    $badMagic = 0
    foreach ($f in $pngs) {
      $fs = [System.IO.File]::OpenRead($f.FullName)
      $hdr = New-Object byte[] 8
      $n = $fs.Read($hdr, 0, 8)
      $fs.Close()
      if ($n -lt 8 -or $hdr[0] -ne 0x89 -or $hdr[1] -ne 0x50 -or $hdr[2] -ne 0x4E -or $hdr[3] -ne 0x47) {
        $badMagic++
      }
    }
    Write-Host ("[OK] 本地核验完成：目录={0} | PNG={1} 张 | badmagic={2}" -f $OutDir, $pngs.Count, $badMagic) -ForegroundColor Green
    if ($badMagic -gt 0) {
      Write-Host "[ERROR] 存在损坏 PNG，请先排查，切勿执行 clean！" -ForegroundColor Red
      exit 6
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
