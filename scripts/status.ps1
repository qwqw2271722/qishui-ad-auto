# 查看挂机状态（读 runtime\status.json）。加 -Json 直接输出机器可读内容
param([switch]$Json)

$assets = Join-Path (Split-Path $PSScriptRoot -Parent) "assets"
$file = Join-Path $assets "runtime\status.json"

if (-not (Test-Path $file)) {
    if ($Json) { '{"running": false}' } else { Write-Host "没有状态文件：没启动过，或已被清理" }
    exit 1
}
$raw = Get-Content $file -Raw -Encoding utf8
if ($Json) { $raw; exit 0 }

$st = $raw | ConvertFrom-Json
$pidFile = Join-Path $assets "runtime\bot.pid"
$alive = $false
if (Test-Path $pidFile) {
    $bpid = (Get-Content $pidFile -Raw).Trim()
    $alive = [bool](Get-Process -Id $bpid -ErrorAction SilentlyContinue)
}
Write-Host ("进程存活: " + $(if ($alive) { "是" } else { "否（已结束或被杀）" }))
Write-Host ("时间: " + $st.ts)
Write-Host ("已领次数: " + $st.claims)
if ($null -ne $st.days -and "$($st.days)" -ne "") { Write-Host ("首页免费听天数: " + $st.days) }
if ($st.finished) { Write-Host ("结束原因: " + $st.finished + "  (cap=封顶30天  quota=今日已领满)") -ForegroundColor Yellow }
Write-Host ("最后动作: " + $st.last)
