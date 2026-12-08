param(
    [string]$Root = $PSScriptRoot,
    [int]$StartPort = 8190
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName Microsoft.VisualBasic

$rootFull = [System.IO.Path]::GetFullPath($Root.Trim('"')).TrimEnd('\')
$rootLeaf = Split-Path -Path $rootFull -Leaf
$imgExts = @('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.avif')
$globalFavPath = Join-Path $env:USERPROFILE '.neko_gallery_favs.json'

function Read-FavStore {
    $favSet = New-Object 'System.Collections.Generic.HashSet[string]'
    $marks = @{}
    if (Test-Path -LiteralPath $globalFavPath -PathType Leaf) {
        try {
            $obj = [System.IO.File]::ReadAllText($globalFavPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            if ($obj.favs) { foreach ($k in $obj.favs) { if ($k) { [void]$favSet.Add([string]$k) } } }
            if ($obj.marks) {
                foreach ($p in $obj.marks.PSObject.Properties) {
                    $marks[$p.Name] = @($p.Value | Where-Object { $_ } | ForEach-Object { [string]$_ })
                }
            }
        } catch {}
    }
    # Auto-merge any legacy per-folder _gallery_favs.json (if present in current directory)
    $legacyPath = Join-Path $rootFull '_gallery_favs.json'
    if (Test-Path -LiteralPath $legacyPath -PathType Leaf) {
        try {
            $old = [System.IO.File]::ReadAllText($legacyPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
            $migrated = $false
            if ($old.favs) { foreach ($k in $old.favs) { if ($k -and $favSet.Add([string]$k)) { $migrated = $true } } }
            if ($old.mark -and -not $marks.ContainsKey($rootLeaf)) {
                $marks[$rootLeaf] = @($old.mark | Where-Object { $_ } | ForEach-Object { [string]$_ })
                $migrated = $true
            }
            if ($migrated) { Write-FavStore $favSet $marks }
        } catch {}
    }
    return @{ favSet = $favSet; marks = $marks }
}

function Write-FavStore($favSet, $marks) {
    $out = @{ favs = @($favSet); marks = $marks }
    $json = $out | ConvertTo-Json -Depth 5 -Compress
    [System.IO.File]::WriteAllText($globalFavPath, $json, (New-Object System.Text.UTF8Encoding($false)))
}

$listener = $null
$port = $StartPort
for ($p = $StartPort; $p -lt $StartPort + 20; $p++) {
    $try = New-Object System.Net.HttpListener
    $try.Prefixes.Add("http://127.0.0.1:$p/")
    try {
        $try.Start()
        $listener = $try
        $port = $p
        break
    } catch {
        $try.Close()
    }
}
if (-not $listener) {
    Write-Host "[ERROR] Cannot bind localhost port $StartPort..$($StartPort+19)" -ForegroundColor Red
    exit 1
}

$url = "http://127.0.0.1:$port/gallery.html"
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host " Gallery Local Server (Recycle Bin Ready)" -ForegroundColor Green
Write-Host " Root : $rootFull"
Write-Host " URL  : $url"
Write-Host " Close this window when done." -ForegroundColor DarkGray
Write-Host "==========================================" -ForegroundColor Cyan
Start-Process $url

function Resolve-TargetPath([string]$rel, [string]$subRoot) {
    if ([string]::IsNullOrWhiteSpace($rel) -or $rel.Contains('..')) { return $null }
    $relWin = $rel.Replace('/', '\').TrimStart('\')
    # 1) Direct match under $rootFull
    $cand = [System.IO.Path]::GetFullPath((Join-Path $rootFull $relWin))
    if ($cand.StartsWith($rootFull + '\', [System.StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
        return $cand
    }
    # 2) User selected a subfolder named $subRoot inside $rootFull
    if (-not [string]::IsNullOrWhiteSpace($subRoot) -and -not $subRoot.Contains('..') -and $subRoot -ne $rootLeaf) {
        $directSub = [System.IO.Path]::GetFullPath((Join-Path (Join-Path $rootFull $subRoot) $relWin))
        if ($directSub.StartsWith($rootFull + '\', [System.StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $directSub -PathType Leaf)) {
            return $directSub
        }
        $dirs = Get-ChildItem -LiteralPath $rootFull -Directory -Recurse -Filter $subRoot -ErrorAction SilentlyContinue
        foreach ($d in $dirs) {
            $p = [System.IO.Path]::GetFullPath((Join-Path $d.FullName $relWin))
            if ($p.StartsWith($rootFull + '\', [System.StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $p -PathType Leaf)) {
                return $p
            }
        }
    }
    return $null
}

function Send-Json($res, [int]$code, $obj) {
    $res.StatusCode = $code
    $res.ContentType = 'application/json; charset=utf-8'
    $bytes = [System.Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress))
    $res.ContentLength64 = $bytes.Length
    $res.OutputStream.Write($bytes, 0, $bytes.Length)
    $res.OutputStream.Close()
}

try {
    while ($listener.IsListening) {
        $ctx = $listener.GetContext()
        $req = $ctx.Request
        $res = $ctx.Response
        try {
            $path = $req.Url.AbsolutePath
            if ($req.HttpMethod -eq 'POST') {
                $reqHost = if ($req.Url) { $req.Url.Host } else { '' }
                $origin  = [string]$req.Headers['Origin']
                $hostOk  = ($reqHost -in @('127.0.0.1', 'localhost'))
                $origOk  = ([string]::IsNullOrWhiteSpace($origin) -or ($origin -match '^https?://(127\.0\.0\.1|localhost)(:\d+)?$'))
                if (-not ($hostOk -and $origOk)) {
                    Send-Json $res 403 @{ ok = $false; error = 'forbidden_origin' }
                    continue
                }
            }
            if ($req.HttpMethod -eq 'GET' -and ($path -eq '/' -or $path -eq '/gallery.html')) {
                $htmlPath = Join-Path $rootFull 'gallery.html'
                if (Test-Path -LiteralPath $htmlPath) {
                    $bytes = [System.IO.File]::ReadAllBytes($htmlPath)
                    $res.StatusCode = 200
                    $res.ContentType = 'text/html; charset=utf-8'
                    $res.Headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
                    $res.ContentLength64 = $bytes.Length
                    $res.OutputStream.Write($bytes, 0, $bytes.Length)
                    $res.OutputStream.Close()
                } else {
                    Send-Json $res 404 @{ ok = $false; error = 'gallery.html not found' }
                }
            }
            elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/info') {
                Send-Json $res 200 @{ ok = $true; canTrash = $true; root = $rootFull; rootName = $rootLeaf }
            }
            elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/favs') {
                $st = Read-FavStore
                $m = if ($st.marks.ContainsKey($rootLeaf)) { @($st.marks[$rootLeaf]) } else { @() }
                Send-Json $res 200 @{ favs = @($st.favSet); mark = $m }
            }
            elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/favs') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyText = $reader.ReadToEnd()
                $reader.Close()
                $data = $bodyText | ConvertFrom-Json
                $st = Read-FavStore
                if ($data.op -eq 'fav') {
                    if ($data.add) { foreach ($k in $data.add) { if ($k) { [void]$st.favSet.Add([string]$k) } } }
                    if ($data.remove) { foreach ($k in $data.remove) { if ($k) { [void]$st.favSet.Remove([string]$k) } } }
                } elseif ($data.op -eq 'mark') {
                    $st.marks[$rootLeaf] = @($data.mark | Where-Object { $_ } | ForEach-Object { [string]$_ })
                } else {
                    if ($data.favs) { foreach ($k in $data.favs) { if ($k) { [void]$st.favSet.Add([string]$k) } } }
                    if ($data.mark) { $st.marks[$rootLeaf] = @($data.mark | Where-Object { $_ } | ForEach-Object { [string]$_ }) }
                }
                Write-FavStore $st.favSet $st.marks
                Send-Json $res 200 @{ ok = $true }
            }
            elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/resolve') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyText = $reader.ReadToEnd()
                $reader.Close()
                $data = $bodyText | ConvertFrom-Json
                $target = Resolve-TargetPath ([string]$data.rel) ([string]$data.rootName)
                if (-not $target) {
                    Send-Json $res 404 @{ ok = $false; error = 'not_found' }
                    continue
                }
                Send-Json $res 200 @{ ok = $true; fullPath = $target }
            }
            elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/trash') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyText = $reader.ReadToEnd()
                $reader.Close()
                $data = $bodyText | ConvertFrom-Json
                $rel = [string]$data.rel
                $target = Resolve-TargetPath $rel ([string]$data.rootName)
                if (-not $target) {
                    Send-Json $res 404 @{ ok = $false; error = 'not_found' }
                    continue
                }
                $ext = [System.IO.Path]::GetExtension($target).ToLowerInvariant()
                if ($imgExts -notcontains $ext) {
                    Send-Json $res 403 @{ ok = $false; error = 'not_image' }
                    continue
                }
                [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile(
                    $target,
                    [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
                    [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin
                )
                Write-Host "[TRASH] $target" -ForegroundColor Yellow
                Send-Json $res 200 @{ ok = $true; rel = $rel }
            }
            elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/reveal') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyText = $reader.ReadToEnd()
                $reader.Close()
                $data = $bodyText | ConvertFrom-Json
                $rel = [string]$data.rel
                $target = Resolve-TargetPath $rel ([string]$data.rootName)
                if (-not $target) {
                    Send-Json $res 404 @{ ok = $false; error = 'not_found' }
                    continue
                }
                Start-Process -FilePath 'explorer.exe' -ArgumentList ('/select,"' + $target + '"')
                Write-Host "[REVEAL] $target" -ForegroundColor Cyan
                Send-Json $res 200 @{ ok = $true; rel = $rel }
            }
            elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/copy-image') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyText = $reader.ReadToEnd()
                $reader.Close()
                $data = $bodyText | ConvertFrom-Json
                $rel = [string]$data.rel
                $target = Resolve-TargetPath $rel ([string]$data.rootName)
                if (-not $target) {
                    Send-Json $res 404 @{ ok = $false; error = 'not_found' }
                    continue
                }
                $copyErr = $null
                $th = New-Object System.Threading.Thread([System.Threading.ThreadStart]{
                    try {
                        Add-Type -AssemblyName System.Windows.Forms
                        $sc = New-Object System.Collections.Specialized.StringCollection
                        [void]$sc.Add($target)
                        [System.Windows.Forms.Clipboard]::SetFileDropList($sc)
                    } catch {
                        $script:copyErr = $_.Exception.Message
                    }
                })
                $th.SetApartmentState([System.Threading.ApartmentState]::STA)
                $th.Start()
                $th.Join()
                if ($script:copyErr) {
                    $msg = $script:copyErr; $script:copyErr = $null
                    Send-Json $res 500 @{ ok = $false; error = $msg }
                } else {
                    Send-Json $res 200 @{ ok = $true; rel = $rel }
                }
            }
            else {
                $res.StatusCode = 404
                $res.OutputStream.Close()
            }
        } catch {
            try { Send-Json $res 500 @{ ok = $false; error = $_.Exception.Message } } catch {}
        }
    }
} finally {
    if ($listener) { $listener.Stop(); $listener.Close() }
}
