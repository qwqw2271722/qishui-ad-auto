# 停止挂机：先按 bot.pid 精确杀，找不到就按命令行匹配 qishui_bot.py
$assets = Join-Path (Split-Path $PSScriptRoot -Parent) "assets"
$pidFile = Join-Path $assets "runtime\bot.pid"

$stopped = 0
if (Test-Path $pidFile) {
    $bpid = (Get-Content $pidFile -Raw).Trim()
    $p = Get-Process -Id $bpid -ErrorAction SilentlyContinue
    if ($p) { Stop-Process -Id $bpid -Force; $stopped++ }
}
$procs = Get-CimInstance Win32_Process -Filter "Name like '%python%'" |
    Where-Object { $_.CommandLine -like "*qishui_bot.py*" }
foreach ($proc in $procs) {
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    $stopped++
}
Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
Write-Host "已停止 $stopped 个挂机进程"
