$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$genSys = if ($env:COMFY_STUDIO_GEN_SYSTEM) { $env:COMFY_STUDIO_GEN_SYSTEM } else { Join-Path (Split-Path -Parent $PSScriptRoot) 'gen-system' }
. (Join-Path $genSys 'chars.ps1')
. (Join-Path $genSys 'themes.ps1')
. (Join-Path $genSys 'body-profiles.ps1')

function Test-ThemeSfwLocal($t) {
  return ($t.ContainsKey('sfw') -and [bool]$t.sfw)
}

$mdCn = @{}
$cmtCn = @{}

$refMd = Join-Path $genSys '操作手册.md'
if (Test-Path -LiteralPath $refMd) {
  foreach ($ln in [System.IO.File]::ReadAllLines($refMd, [System.Text.Encoding]::UTF8)) {
    if ($ln -match '^\|\s*\*{0,2}`([a-zA-Z0-9_]+)`\*{0,2}\s*\|\s*([^|]*?)\s*\|(?:\s*([^|]*?)\s*\|)?') {
      $k0 = $Matches[1].Trim()
      $c2 = ($Matches[2] -replace '\*\*|`', '').Trim()
      $c3 = if ($Matches[3]) { ($Matches[3] -replace '\*\*|`', '').Trim() } else { '' }
      $pick = if ($c2 -match '[\u4e00-\u9fff]') {
        $c2
      } elseif ($c3 -match '[\u4e00-\u9fff]') {
        $c3
      } elseif ($c2 -and $c2 -notmatch '^(?:-|teen|adult|sfw|中文.*|名字|说明)$' -and $c2 -notmatch '\.safetensors$') {
        $c2
      } else { '' }
      if ($pick -and -not $mdCn.ContainsKey($k0)) { $mdCn[$k0] = $pick }
    }
  }
}

foreach ($pf in @('chars.ps1', 'themes.ps1')) {
  $pp = Join-Path $genSys $pf
  if (-not (Test-Path -LiteralPath $pp)) { continue }
  $pending = ''
  foreach ($ln in [System.IO.File]::ReadAllLines($pp, [System.Text.Encoding]::UTF8)) {
    if ($ln -match '^\s*#\s*(.+)$') {
      $ct = $Matches[1].Trim()
      if ($ct -notmatch '^[-=⚠]|^(?:出处|由来|共同点|注意|同上|原来|实测|原因|解法)' -and $ct -match '[\u4e00-\u9fff]' -and -not $pending) {
        $pending = $ct
      }
      continue
    }
    if ($ln -match '^\s+([a-zA-Z0-9_]+)\s*=\s*["@]') {
      $k0 = $Matches[1]
      if ($pending -and -not $cmtCn.ContainsKey($k0)) { $cmtCn[$k0] = $pending }
      $pending = ''
      continue
    }
    if ([string]::IsNullOrWhiteSpace($ln)) { $pending = '' }
  }
}

$sceneFallback = @{
  blinds      = '室内百叶窗，条纹光斑，戏剧光'
  spotlight   = '暗场单一顶光，轮廓光，棚拍感'
  sunset      = '室内夕阳金光，窗边逆光，镜头光晕'
  fogmirror   = '浴室起雾镜面，雾气玻璃，暖湿反射'
  neonwindow  = '室内夜景，雨窗，青品霓虹，暗房'
  bed         = '卧室床上'
  bath        = '浴室瓷砖'
  shower      = '淋浴水汽'
  street      = '夜晚街道'
  forest      = '户外森林'
  office      = '办公室书桌'
  concre      = '空房水泥墙'
  studio      = '纯色摄影棚'
  park        = '公园绿地'
  mirrorroom  = '落地镜室'
  homeoffice  = '居家书房'
  rainynight  = '雨夜窗边'
  onsen       = '温泉浴池'
  kitchen     = '室内厨房'
  train       = '电车车厢'
  snowfield   = '户外雪原'
  morning     = '晨光卧室'
}

$charArr = New-Object System.Collections.ArrayList
foreach ($k in ($CHARS.Keys | Sort-Object)) {
  $c = $CHARS[$k]
  $cnVal = if ($mdCn.ContainsKey($k)) { $mdCn[$k] } elseif ($cmtCn.ContainsKey($k)) { $cmtCn[$k] } else { '' }
  $banAct = @()
  if ($c.ContainsKey('ban_action') -and $c.ban_action) {
    $banAct = @($c.ban_action | ForEach-Object { [string]$_ })
  }
  $null = $charArr.Add([ordered]@{
    key        = [string]$k
    cn         = $cnVal
    body       = if ($c.body) { [string]$c.body } else { 'teen' }
    lora       = [string]$c.lora
    str        = [double]$c.str
    trig       = if ($c.trig) { [string]$c.trig } else { '' }
    look       = if ($c.look) { [string]$c.look } else { '' }
    ban_action = $banAct
    is_auto    = ([string]$k).StartsWith('hf_')
  })
}

$themeArr = New-Object System.Collections.ArrayList
foreach ($k in ($THEMES.Keys | Sort-Object)) {
  $t = $THEMES[$k]
  $desc = if ($t.desc) { [string]$t.desc } else { '' }
  $shortCn = if ($desc) { ($desc -split '[。；;（(]')[0].Trim() } elseif ($mdCn.ContainsKey($k)) { $mdCn[$k] } else { [string]$k }
  $forBody = @()
  if ($t.ContainsKey('for_body') -and $t.for_body) {
    $forBody = @($t.for_body | ForEach-Object { [string]$_ })
  }
  $forceBody = if ($t.ContainsKey('force_body') -and $t.force_body) { [string]$t.force_body } else { '' }
  $noRoulette = ($t.ContainsKey('no_roulette') -and [bool]$t.no_roulette)
  $hasActionLora = $false
  if ($t.ContainsKey('actions') -and $t.actions) {
    foreach ($a in @($t.actions)) {
      if ($a -and $a -isnot [string] -and $a.lora) { $hasActionLora = $true; break }
    }
  }
  $null = $themeArr.Add([ordered]@{
    key             = [string]$k
    cn              = $shortCn
    desc            = $desc
    sfw             = [bool](Test-ThemeSfwLocal $t)
    no_roulette     = $noRoulette
    for_body        = $forBody
    force_body      = $forceBody
    has_action_lora = $hasActionLora
    extra_lora      = if ($t.ContainsKey('extra_lora') -and $t.extra_lora) { [string]$t.extra_lora } else { '' }
  })
}

$tierOrder = @('teen', 'adult', 'sfw')
$sortedBodyKeys = @($tierOrder | Where-Object { $BODY_PROFILES.ContainsKey($_) }) + @($BODY_PROFILES.Keys | Where-Object { $tierOrder -notcontains $_ } | Sort-Object)
$bodyArr = New-Object System.Collections.ArrayList
foreach ($k in $sortedBodyKeys) {
  $b = $BODY_PROFILES[$k]
  $cnVal = if ($mdCn.ContainsKey($k)) { $mdCn[$k] } else { [string]$b.desc }
  $null = $bodyArr.Add([ordered]@{
    key  = [string]$k
    cn   = $cnVal
    desc = [string]$b.desc
    pos  = [string]$b.pos
  })
}

$sceneArr = New-Object System.Collections.ArrayList
foreach ($k in ($P_SCENES.Keys | Sort-Object)) {
  $cnVal = if ($mdCn.ContainsKey($k)) { $mdCn[$k] } elseif ($sceneFallback.ContainsKey($k)) { $sceneFallback[$k] } elseif ($cmtCn.ContainsKey($k)) { $cmtCn[$k] } else { [string]$k }
  $null = $sceneArr.Add([ordered]@{
    key  = [string]$k
    cn   = $cnVal
    tags = [string]$P_SCENES[$k]
  })
}

$outObj = [ordered]@{
  updated_at = [int64]([datetime]::UtcNow - [datetime]'1970-01-01T00:00:00Z').TotalMilliseconds
  chars      = @($charArr)
  themes     = @($themeArr)
  bodies     = @($bodyArr)
  scenes     = @($sceneArr)
  defaults   = [ordered]@{
    cfg           = 5.0
    hires_denoise = 0.45
    cn_strength   = 0.7
    cn_end        = 1.0
    cn_type       = 'hed/pidi/scribble/ted'
    test_char     = 'example_char'
  }
}

$outObj | ConvertTo-Json -Depth 6 -Compress
