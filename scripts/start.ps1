# 启动挂机（供 AI 或用户执行）。立刻返回，后台跑，状态写 runtime\status.json
# 用法：powershell -ExecutionPolicy Bypass -File scripts\start.ps1 [-MaxClaims 3]
param([int]$MaxClaims = 0)

$root = Split-Path $PSScriptRoot -Parent
$assets = Join-Path $root "assets"
$runtime = Join-Path $assets "runtime"
$py = Join-Path $assets ".venv\Scripts\python.exe"
$statusFile = Join-Path $runtime "status.json"

if (-not (Test-Path $py)) {
    Write-Host "尚未安装依赖：先运行 scripts\setup.ps1"
    exit 3
}
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
if (Test-Path $statusFile) { Remove-Item $statusFile -Force }

$adbExe = Join-Path $assets "platform-tools\adb.exe"
& $adbExe start-server 2>$null | Out-Null
$devRaw = (& $adbExe devices) -join "`n"
$dm = [regex]::Match($devRaw, "([^\r\n\t]+)\tdevice")
if (-not $dm.Success) {
    Write-Host "没有可用设备：先跑 scripts\setup.ps1 -Json 看是哪一步没过（线 / USB调试 / 授权）"
    exit 2
}
$serial = $dm.Groups[1].Value.Trim()
& $adbExe -s $serial shell svc power stayon usb 2>$null | Out-Null   # 插着 USB 时不熄屏
& $adbExe -s $serial shell input keyevent 224 2>$null | Out-Null     # 亮屏（锁屏密码仍需用户解）
$argList = @((Join-Path $assets "qishui_bot.py"))
if ($MaxClaims -gt 0) { $argList += @("--max-claims", "$MaxClaims") }

$proc = Start-Process -FilePath $py -ArgumentList $argList -WorkingDirectory $assets -WindowStyle Hidden -PassThru
$proc.Id | Set-Content -Path (Join-Path $runtime "bot.pid") -Encoding utf8
Write-Host "已启动，PID=$($proc.Id)，日志目录 assets\runtime\logs"

Start-Sleep -Seconds 8
if (Test-Path $statusFile) {
    Write-Host "当前状态："
    Get-Content $statusFile -Raw
} else {
    Write-Host "状态文件还没生成，可能还在加载 OCR，等几秒再查 scripts\status.ps1"
}
