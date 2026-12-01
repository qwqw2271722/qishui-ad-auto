# 环境自检 + 安装依赖。AI 用 -Json 拿机器可读结果（含 hints 话术）。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 [-SkipInstall] [-Json]
param([switch]$SkipInstall, [switch]$Json)

$ErrorActionPreference = "Continue"
$assets = Join-Path (Split-Path $PSScriptRoot -Parent) "assets"
$venvPy = Join-Path $assets ".venv\Scripts\python.exe"
$req = Join-Path $assets "requirements.txt"
$adb = Join-Path $assets "platform-tools\adb.exe"
$mirror = "https://mirrors.aliyun.com/pypi/simple"
$ptUrl = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
$report = [ordered]@{}
$hints = @()
$code = 0

function Step($m) { if (-not $Json) { Write-Host "`n=== $m" -ForegroundColor Cyan } }
function Ok($m) { if (-not $Json) { Write-Host "  [OK] $m" -ForegroundColor Green } }
function Warn($m) { if (-not $Json) { Write-Host "  [注意] $m" -ForegroundColor Yellow } }
function Bad($m) { if (-not $Json) { Write-Host "  [问题] $m" -ForegroundColor Red } }
function Hints($arr) {
  $script:hints += $arr
  if (-not $Json) { $arr | ForEach-Object { Write-Host "    - $_" } }
}
function Finish($c) {
  $report.hints = $script:hints
  $report.ok = ($c -eq 0)
  if ($Json) { $report | ConvertTo-Json -Depth 5 -Compress }
  exit $c
}

# USB 调试还没开时 adb 读不到机型，改从 Windows 已连接的设备名里找品牌线索。
# 返回品牌显示名；找不到返回空字符串，由 Agent 直接问用户品牌型号。
function Guess-BrandFromPnp($names) {
  $joined = ($names -join " ").ToLowerInvariant()
  $pairs = @(
    @("redmi", "小米/红米"), @("xiaomi", "小米/红米"),
    @("huawei", "华为"), @("honor", "荣耀"),
    @("oppo", "OPPO/一加/真我"), @("oneplus", "一加"), @("realme", "真我"),
    @("vivo", "vivo/iQOO"), @("iqoo", "vivo/iQOO"),
    @("samsung", "三星"), @("google", "Google/Pixel"), @("pixel", "Google/Pixel"),
    @("meizu", "魅族"), @("motorola", "摩托罗拉"), @("asus", "华硕"),
    @("sony", "索尼"), @("lg", "LG")
  )
  foreach ($p in $pairs) { if ($joined.Contains($p[0])) { return $p[1] } }
  return ""
}

Step "1/5 Python"
$pyExe = ""; $pyArgs = @(); $pyVer = ""; $hiVer = ""

# 候选：py -3.12 / python / py -3 / uv 装的 3.12 / 常见安装目录
$cands = @(
    @("py", "-3.12"), @("python"), @("py", "-3")
)
foreach ($g in @("$env:APPDATA\uv\python\cpython-3.12*\python.exe",
                 "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                 "C:\Python312\python.exe",
                 "$env:APPDATA\uv\python\cpython-3.11*\python.exe",
                 "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe")) {
    foreach ($f in @(Get-ChildItem -Path $g -ErrorAction SilentlyContinue)) { $cands += ,@($f.FullName) }
}

foreach ($c in $cands) {
    $exe = $c[0]
    $args_ = @($c | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue) -and -not (Test-Path $exe)) { continue }
    $v = (& $exe @args_ -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null)
    if ($LASTEXITCODE -eq 0 -and $v) {
        $v = ($v | Out-String).Trim()
        if ($v -match "^(3\.(9|10|11|12))$") { $pyExe = $exe; $pyArgs = $args_; $pyVer = $v; break }
        if ($v -match "^(3\.(13|14))$") { $hiVer = $v }
    }
}
$pyCmd = @($pyExe) + $pyArgs
if (-not $pyExe) {
    Bad ("没有可用的 Python 3.9~3.12" + $(if ($hiVer) { "（检测到 $hiVer，onnxruntime 1.18 没有它的预编译包）" } else { "" }))
    Hints @("装 Python 3.12（python.org 或 Microsoft Store），安装时勾选 Add python.exe to PATH",
            "已有 uv 的话：uv python install 3.12",
            "装完重开终端再跑一次")
    $report.python = $false
    Finish 1
}
$report.python = $pyVer
Ok ("解释器：" + ($pyCmd -join " ") + "  版本 " + $pyVer)

Step "2/5 adb"
if (-not (Test-Path $adb)) {
    Warn "本地没有 adb，尝试从 Google 官方下载 platform-tools（约 12MB）"
    New-Item -ItemType Directory -Force -Path (Join-Path $assets "platform-tools") | Out-Null
    $zip = Join-Path $env:TEMP "platform-tools.zip"
    if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
        & curl.exe -L --retry 3 -o $zip $ptUrl 2>$null
    } else {
        Invoke-WebRequest -Uri $ptUrl -OutFile $zip -UseBasicParsing
    }
    if (Test-Path $zip) {
        $tmp = Join-Path $env:TEMP "pt_unzip"
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        Copy-Item (Join-Path $tmp "platform-tools\*") (Join-Path $assets "platform-tools") -Recurse -Force
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
if (-not (Test-Path $adb)) {
    Bad "adb 不可用（不影响继续装依赖，但挂机需要它）"
    Hints @("手动下载 platform-tools 解压到 assets\platform-tools\",
            "或把系统 adb 的目录加进 PATH")
    $report.adb = $false
    $code = 2
} else {
    $report.adb = $adb
    Ok "adb 就绪"
}

Step "3/5 手机连接"
# 先扫 Windows 设备列表：USB 调试未开启时 adb 看不到设备，但 MTP/ADB 设备名通常带品牌型号
$pnpNames = @()
try {
  $pnpNames = @(Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match 'Android|ADB|MTP|Portable|Phone|手机|Redmi|HUAWEI|Honor|OPPO|realme|OnePlus|vivo|IQOO|Samsung|Google|Pixel|Meizu|Motorola|ASUS|Sony|LG' } |
    ForEach-Object { $_.Name } | Select-Object -Unique)
} catch {}
$report.pnp_devices = $pnpNames
$report.guess_brand = Guess-BrandFromPnp $pnpNames

$serial = ""; $state = ""
if ($report.adb) {
    & $adb start-server 2>$null | Out-Null
    $raw = (& $adb devices) -join "`n"
    $m = [regex]::Matches($raw, "([^\r\n\t]+)\t(device|unauthorized|offline|no permissions)")
    if ($m.Count -gt 0) { $serial = $m[0].Groups[1].Value.Trim(); $state = $m[0].Groups[2].Value }
}
if (-not $serial) {
    Bad "没检测到任何设备"
    $brandHint = if ($report.guess_brand) {
        "已从电脑识别到品牌线索：$($report.guess_brand)。AI 会按该品牌给你精确的 USB 调试步骤"
    } else {
        "AI 没认出品牌，请直接告诉 AI 你的手机品牌和型号，再按对应步骤操作"
    }
    Hints @("换一根能传数据的线（很多充电线只有电没有数据）",
            "手机解锁后重新插拔，选「传输文件」模式",
            $brandHint,
            "不同品牌入口不同，不要只按 OPPO 那套找；详见 references/usb-debugging.md",
            "手机上弹出「是否允许 USB 调试」时点【允许】")
    $report.device = $null
    $code = 2
} elseif ($state -ne "device") {
    Bad "设备状态是 $state（未授权或离线）"
    $authHints = @("看手机屏幕，点【允许 USB 调试】并勾选始终允许；看不到弹窗就拔线重插",
                   "若显示 offline：adb kill-server 后重插")
    if ($report.guess_brand) { $authHints += "已从电脑识别到品牌线索：$($report.guess_brand)，可按该品牌的步骤找开发者选项" }
    Hints $authHints
    $report.device = $null
    $report.device_state = $state
    $code = 2
} else {
    $report.device = $serial
    Ok "设备 $serial"
    $model = ((& $adb -s $serial shell getprop ro.product.model) -join "").Trim()
    $ver = ((& $adb -s $serial shell getprop ro.build.version.release) -join "").Trim()
    $brand = ((& $adb -s $serial shell getprop ro.product.brand) -join "").Trim()
    $manufacturer = ((& $adb -s $serial shell getprop ro.product.manufacturer) -join "").Trim()
    $size = ((((& $adb -s $serial shell wm size) -join " ") -replace "Physical size:", "").Trim())
    $density = ((((& $adb -s $serial shell wm density) -join " ") -replace "Physical density:", "").Trim())
    $report.model = $model
    $report.android = $ver
    $report.brand = $brand
    $report.manufacturer = $manufacturer
    $report.screen = $size
    $report.density = $density
    Ok "$brand $model / Android $ver / $size / 密度 $density"
    if ($size -match "(\d+)x(\d+)") {
        if ([int]$Matches[2] -gt [int]$Matches[1]) { Ok "竖屏，模板按屏宽自动缩放，换分辨率不用改代码" }
        else { Warn "当前横屏，挂机前请转回竖屏" }
    }
}

Step "4/5 依赖"
if ($SkipInstall) {
    Warn "跳过安装"
} elseif (Test-Path $venvPy) {
    Ok "已存在 .venv，跳过"
} else {
    Warn "创建 venv 并安装依赖（首次 2~5 分钟，走阿里云镜像，失败自动换官方源）"
    & $pyExe @pyArgs -m venv (Join-Path $assets ".venv")
    & $venvPy -m pip install --upgrade pip -i $mirror | Out-Null
    & $venvPy -m pip install -r $req -i $mirror
    if ($LASTEXITCODE -ne 0) {
        Warn "镜像源装不上，改用官方源重试"
        & $venvPy -m pip install -r $req -i https://pypi.org/simple
    }
    if ($LASTEXITCODE -ne 0) {
        Bad "依赖安装失败"
        Hints @("换个镜像：-i https://pypi.tuna.tsinghua.edu.cn/simple 或 https://pypi.org/simple",
                "公司网络需要代理时先设 HTTP_PROXY",
                "确认 Python 是 3.9~3.12（3.13 没有 onnxruntime 1.18 的预编译包）")
        $report.deps = $false
        Finish 3
    }
    Ok "依赖安装完成"
}
$report.deps = Test-Path $venvPy

Step "5/5 自检"
if (Test-Path $venvPy) {
    Push-Location $assets
    $chk = & $venvPy -c "import cv2,numpy,onnxruntime,rapidocr_onnxruntime as r;print('cv2',cv2.__version__,'numpy',numpy.__version__,'ort',onnxruntime.__version__);e=r.RapidOCR();print('ocr ok')" 2>&1
    Pop-Location
    if ($LASTEXITCODE -eq 0) { Ok "OCR 与依赖自检通过"; $report.selfcheck = $true }
    else { Bad ($chk -join " | "); $report.selfcheck = $false; $code = 3 }
} else {
    $report.selfcheck = $false
}

Finish $code
