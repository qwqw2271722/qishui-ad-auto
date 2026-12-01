---
name: qishui-ad-auto
description: 汽水音乐「看广告领免费听」自动挂机：在 Windows 上通过 adb + 本地 OCR 驱动一台真机安卓手机，自动进出激励视频、关掉广告自身声音、点「领取奖励」形成闭环，领到单日 30 天封顶自动结束。当用户说「帮我领奖励」「帮我挂汽水音乐」「自动看广告领免费听」，或要安装/部署/排错这个挂机工具、反馈点不到/卡弹窗/换手机不能用时，使用本技能。
---

# 汽水音乐自动领免费听（真机 + adb）

用户只负责插手机、点设置、登录；其余（检测、引导、启动、盯进度、封顶收工）都由你执行。

## 0. 安装（仓库根目录即 skill 根目录）

```powershell
$repo = "https://github.com/qwqw2271722/qishui-ad-auto"
$skills = Join-Path $env:USERPROFILE ".workbuddy\skills\qishui-ad-auto"
curl.exe -L "$repo/archive/refs/heads/main.zip" -o "$env:TEMP\qs.zip"
Expand-Archive "$env:TEMP\qs.zip" "$env:TEMP\qs" -Force
New-Item -ItemType Directory -Force -Path $skills | Out-Null
Copy-Item "$env:TEMP\qs\qishui-ad-auto-main\*" $skills -Recurse -Force
```

重载 skill 后生效。仓库里带 adb，但没带 `.venv`，依赖由 `setup.ps1` 现装。

## 1. 接管流程（用户说「帮我领奖励」就按序执行，别跳步）

1. **体检**：`powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Json`
   拿回 JSON：`python / adb / device / model / brand / manufacturer / android / screen / guess_brand / pnp_devices / deps / selfcheck`。
   `brand/model` 来自 adb（已授权时）；**USB 调试没开时 adb 读不到机型**，此时用 `guess_brand` / `pnp_devices`（从 Windows 设备列表推断）。
2. **按结果分支**：
   | 结果 | 你该做什么 |
   |---|---|
   | `python=false` | 让用户装 Python 3.12 并勾选 Add to PATH，装完重开终端 |
   | `adb=false` | 网络取不到 platform-tools，让用户手动下载解压到 `assets\platform-tools\` |
   | `device=null` | 没识别到设备：按 `guess_brand` 判断品牌（见第 3 步）；先换数据线、选「传输文件」、再引导开 USB 调试 |
   | 设备状态 `unauthorized` | 让用户看手机屏幕点「允许 USB 调试」 |
   | `deps=false` | 去掉 `-SkipInstall` 重跑 setup，等依赖装完（2~5 分钟） |
   | 全部通过 | 进第 4 步 |
3. **识别品牌并引导开 USB 调试**（不要套用 OPPO 那套通用步骤）：
   - 从体检 JSON 取 `brand` / `model`；没有就取 `guess_brand` / `pnp_devices`；还是没有就直接问用户「品牌、型号、系统版本」，不要瞎猜。
   - 打开 [references/usb-debugging.md](references/usb-debugging.md)，找到**对应品牌**的分步路径，照抄给用户，一次给全，别只说「去开开发者选项」。
   - 先告诉用户「我识别到你的手机是 XX（来源：adb / 电脑设备列表）」，再给步骤；用户说找不到就换该品牌的备选路径或追问系统版本。
   - **OPPO / 真我 / 一加必须再打开「USB 调试（安全设置）」**，不开能截图但点不动；其他品牌按文档里的对应要求。
   - 用户开完后**重新跑 `setup.ps1 -Json` 验证** `device` 和 `brand`，不要假设已经成功。
   - 插线弹「允许 USB 调试」→ 让用户点允许（可勾选始终允许）。
4. **让用户就位**：手机解锁并保持常亮；打开汽水音乐并登录；停在首页（能看到右下「免费听N天」胶囊的播放页）。登录必须用户自己做，你无法代登。
5. **校准**：`assets\.venv\Scripts\python.exe scripts\calibrate.py`
   确认输出里有「首页入口『免费听』：1 个」。是 0 个就让用户切到正确页面再跑。
6. **启动**：`powershell -ExecutionPolicy Bypass -File scripts\start.ps1`
   脚本会自动 `svc power stayon usb`（插着 USB 不熄屏）+ 亮屏，然后后台跑，立刻返回。
7. **盯进度**：每 60 秒 `powershell -ExecutionPolicy Bypass -File scripts\status.ps1 -Json`
   读 `{ts, pid, last, days, claims, ad, finished}`，只在有变化时向用户简报一句：已领 N 次 / 当前免费听 X 天。
8. **收工判定**：
   - `finished=cap` → 今日 30 天封顶，汇报「今天领满了，免费听 30 天」并结束
   - `finished=quota` → 今日已领满（非 30 天也可能触发），同样汇报结束
   - 状态文件超过 3 分钟不更新且进程不在 → 异常退出，读 `assets\runtime\logs\` 最近日志排错
9. 用户随时说停：`powershell -ExecutionPolicy Bypass -File scripts\stop.ps1`

## 2. 状态文件

`assets\runtime\status.json`，每秒刷新：

```json
{"ts":"2026-12-01 09:12:33","pid":12345,"last":"→ 领取奖励 @(360,893)","days":12,"claims":7,"ad":true}
```

`days` 来自首页胶囊；`claims` 是本次运行累计；`finished` 只在结束时出现（`cap` / `quota`）。

## 3. 排错

| 症状 | 处理 |
|---|---|
| 能截图、点不动 | OPPO/真我 没开「USB 调试（安全设置）」 |
| 一直"待机"不进广告 | 不在首页播放页，或入口文案变了 → 跑 calibrate 看能否认出「免费听」 |
| 卡在短剧弹窗 | 规则要求「继续观看」优先于「取消」，别自己改顺序 |
| 广告还有声音 | 喇叭没定位到 → 跑 calibrate 看「广告喇叭」两行；亮色底/异形徽标会退化到 OCR 推算 |
| 频繁重启 App | 空闲阈值必须按秒算，不能按轮数（0.2s 轮询下 8 轮只有 1.6 秒） |
| 掉进直播间出不来 | 返回键被广告容器吞掉，只能 `am force-stop` 重进，脚本已内置 |

改逻辑前先读 [references/rules.md](references/rules.md)（42 条规则 + 实测数据 + 每条的原因）。

## 4. 换机型或 App 改版

先 `calibrate.py` 拿事实，再改 `assets\qishui_bot.py` 顶部常量：`HOME_ENTRY_KEYWORD`、`CLAIM_BUTTON`、`CLAIM_BADGE`、`CONTINUE_WATCH`、`LIVE_PROMPT`、`QUOTA_KEYWORDS`、`FORBIDDEN`、`CAP_DAYS`。
分辨率不用改：模板按屏宽缩放，OCR 定位全用相对比例，已在 480/720/900/1080/1440 五种宽度验证。

## 5. 边界

- 自动化点击违反汽水音乐用户协议，账号有被限制的可能；只做自己一台机器的自用，不做多账号矩阵。
- 单日上限 30 天，到点自动结束，不需要人盯着。
- 手机必须真机；模拟器/虚拟环境的广告 SDK 判定更严，容易拿不到奖励。
