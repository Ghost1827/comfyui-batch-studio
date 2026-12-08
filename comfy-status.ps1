# ============================================================
#  comfy-status.ps1 —— 查 ComfyUI 是开着还是关着
#
#  用法：
#    .\comfy-status.ps1              只看一眼当前状态
#    .\comfy-status.ps1 -Wait 120    等它起来，最多等 120 秒
#
#  退出码：
#    0  正常（进程在、端口在监听、接口有响应）
#    1  没起（进程和端口都没有）
#    2  启动中 / 卡住（有进程但接口还没响应）
#    3  异常（端口被别的进程占着，或进程在但端口没监听）
#
#  为什么不能只查接口：
#    接口连不上有三种完全不同的原因 —— 没起、正在加载模型、卡死了。
#    只看接口会把「正在加载」误判成「没起」，然后又去 schtasks /run 起第二个实例。
#    这里把「进程 / 端口 / 接口」三个信号分开看，才能分辨。
# ============================================================

param(
  [int]$Wait = 0,
  [string]$Comfy = "http://127.0.0.1:8188"
)

$ErrorActionPreference = 'Continue'

function Read-State {
  $proc = @(
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -like '*ComfyUI\main.py*' }
  )
  $listen = @()
  try { $listen = @(Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue) } catch { }

  $api = $null
  $apiErr = $null
  try {
    $api = Invoke-RestMethod -Uri "$Comfy/system_stats" -TimeoutSec 5
  } catch {
    $apiErr = $_.Exception.Message
  }

  $ver = $null
  if ($api) { $ver = $api.system.comfyui_version }

  $state = 'unknown'
  if ($proc.Count -gt 0 -and $listen.Count -gt 0 -and $api) { $state = 'ok' }
  elseif ($proc.Count -eq 0 -and $listen.Count -eq 0) { $state = 'down' }
  elseif ($proc.Count -gt 0 -and -not $api) { $state = 'starting' }
  elseif ($proc.Count -eq 0 -and $listen.Count -gt 0) { $state = 'alien' }
  elseif ($proc.Count -gt 0 -and $listen.Count -eq 0) { $state = 'starting' }

  [pscustomobject]@{
    State   = $state
    ProcNum = $proc.Count
    Pid     = if ($proc.Count -gt 0) { ($proc | ForEach-Object { $_.ProcessId }) -join ',' } else { '' }
    Listen  = ($listen.Count -gt 0)
    Owner   = if ($listen.Count -gt 0) { ($listen | ForEach-Object { $_.OwningProcess }) -join ',' } else { '' }
    Version = $ver
    ApiErr  = $apiErr
  }
}

function Show-State($s) {
  switch ($s.State) {
    'ok' {
      Write-Host ("[开着] ComfyUI {0} 在跑" -f $s.Version) -ForegroundColor Green
      Write-Host ("       pythonw PID {0}    8188 监听中    接口正常" -f $s.Pid)
    }
    'down' {
      Write-Host "[关着] ComfyUI 没在跑" -ForegroundColor Yellow
      Write-Host "       拉起：schtasks /run /tn `"ComfyUI_AutoStart`"   然后等 25 秒（冷启动 70-90 秒）"
    }
    'starting' {
      Write-Host "[启动中] 进程在，但接口还没响应" -ForegroundColor Yellow
      Write-Host ("       pythonw PID {0}    8188 {1}    还在加载模型" -f $s.Pid, $(if ($s.Listen) { '监听中' } else { '未监听' }))
      Write-Host "       再等一下，别重复 schtasks /run（会起第二个实例占显存）"
    }
    'alien' {
      Write-Host "[异常] 8188 被占着，但没有 ComfyUI 的 pythonw 进程" -ForegroundColor Red
      Write-Host ("       占用 PID：{0}" -f $s.Owner)
      Write-Host "       要么是上一条命令留下的孤儿，要么是别的程序。先查这个 PID 再决定杀不杀"
    }
    default {
      Write-Host "[未知] 状态判断不出来" -ForegroundColor Red
      if ($s.ApiErr) { Write-Host ("       接口错误：{0}" -f $s.ApiErr) -ForegroundColor DarkRed }
    }
  }
}

$s = Read-State

if ($Wait -gt 0 -and $s.State -ne 'ok') {
  Write-Host ("等待 ComfyUI 就绪，最多 {0} 秒..." -f $Wait) -ForegroundColor Cyan
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  while ($sw.Elapsed.TotalSeconds -lt $Wait) {
    Start-Sleep -Seconds 3
    $s = Read-State
    if ($s.State -eq 'ok') { break }
  }
  $sw.Stop()
  if ($s.State -eq 'ok') {
    Write-Host ("就绪，用了 {0:N1} 秒" -f $sw.Elapsed.TotalSeconds) -ForegroundColor Green
  } else {
    Write-Host ("等了 {0:N1} 秒还没好" -f $sw.Elapsed.TotalSeconds) -ForegroundColor Yellow
  }
}

Show-State $s

switch ($s.State) {
  'ok'      { exit 0 }
  'down'    { exit 1 }
  'starting'{ exit 2 }
  default   { exit 3 }
}
