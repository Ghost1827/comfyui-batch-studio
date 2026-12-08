param(
  [ValidateSet('status', 'start', 'stop', 'restart', 'logs')]
  [string]$Action = 'status',
  [int]$Port = 8192
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$uiRoot = $PSScriptRoot
$vbs    = Join-Path $uiRoot 'launch_ui_hidden.vbs'
$log    = Join-Path $uiRoot '_tmp\server.log'
$task   = 'NekoGenUI_AutoStart'

function Get-UiProcs {
  @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*ui\server.py*' -or $_.CommandLine -like '*ui/server.py*' })
}

function Test-UiHttp {
  try {
    $null = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/run/state" -TimeoutSec 2
    return $true
  } catch {
    return $false
  }
}

function Stop-Ui {
  $procs = Get-UiProcs
  if ($procs.Count -eq 0) {
    Write-Host "[已停止] 当前没有运行中的 ComfyUI Studio UI 进程" -ForegroundColor Yellow
    return
  }
  foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
  }
  Start-Sleep -Milliseconds 600
  Write-Host "[已停止] 已结束 $($procs.Count) 个 ComfyUI Studio UI 进程" -ForegroundColor Green
}

function Start-Ui {
  if (Test-UiHttp) {
    Write-Host "[运行中] http://127.0.0.1:$Port/ 已在线，无需重复启动" -ForegroundColor Green
    return
  }
  $hasTask = $false
  try {
    $null = Get-ScheduledTask -TaskName $task -ErrorAction Stop
    $hasTask = $true
  } catch {}

  if ($hasTask) {
    Start-ScheduledTask -TaskName $task
  } else {
    Start-Process -FilePath 'wscript.exe' -ArgumentList "//nologo `"$vbs`"" -WindowStyle Hidden
  }

  for ($i = 0; $i -lt 24; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-UiHttp) {
      $procs = Get-UiProcs
      $pids = ($procs | ForEach-Object { $_.ProcessId }) -join ','
      Write-Host "[就绪] ComfyUI Studio UI 已在后台静默运行 (PID: $pids)" -ForegroundColor Green
      Write-Host "       本机: http://127.0.0.1:$Port/" -ForegroundColor Cyan
      Write-Host "       局域网/隧道: http://<你的局域网或隧道IP>:$Port/" -ForegroundColor Cyan
      return
    }
  }
  Write-Host "[警告] 等待 12 秒仍未检测到端口 $Port 就绪，请查看日志: $log" -ForegroundColor Red
  exit 1
}

switch ($Action) {
  'status' {
    $procs = Get-UiProcs
    $ok = Test-UiHttp
    if ($ok) {
      $pids = ($procs | ForEach-Object { $_.ProcessId }) -join ','
      Write-Host "[开着] ComfyUI Studio UI 运行正常 (PID: $pids)" -ForegroundColor Green
      Write-Host "       本机: http://127.0.0.1:$Port/"
      Write-Host "       局域网/隧道: http://<你的局域网或隧道IP>:$Port/"
    } elseif ($procs.Count -gt 0) {
      Write-Host "[启动中/异常] 进程在但接口未就绪 (PID: $(($procs | ForEach-Object { $_.ProcessId }) -join ','))" -ForegroundColor Yellow
    } else {
      Write-Host "[关着] ComfyUI Studio UI 未运行，执行: .\ui\ui-ctl.ps1 start" -ForegroundColor Yellow
    }
  }
  'start'   { Start-Ui }
  'stop'    { Stop-Ui }
  'restart' { Stop-Ui; Start-Ui }
  'logs' {
    if (Test-Path -LiteralPath $log) {
      Get-Content -LiteralPath $log -Tail 40 -Encoding UTF8
    } else {
      Write-Host "暂无日志文件: $log" -ForegroundColor Yellow
    }
  }
}
