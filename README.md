# 汽水音乐自动领免费听（真机 + adb）

一套在 Windows 上通过 **adb + 本地 OCR** 驱动安卓真机，自动完成汽水音乐「看广告领免费听」闭环的工具。它会自动进出激励视频、关掉**广告自身的声音**、处理弹窗与挽留、点「领取奖励」，并在单日 30 天封顶后自动收工。

> ⚠️ **风险与合规声明**
>
> - 自动化点击**违反汽水音乐用户协议**，账号存在被限制的可能；请自行评估并仅在自己账号上自用。
> - 本项目仅供个人学习与自用尝试，**不用于多账号矩阵、代刷牟利或商业分发**。
> - 必须使用**真机**（模拟器/虚拟环境的广告 SDK 判定更严，通常拿不到奖励）。
> - 作者不对账号风险、设备兼容性或平台规则变化负责；使用即表示你已理解上述风险。

---

## 它能做什么

- 从首页播放页右下角「免费听 N 天」胶囊进入激励视频
- 每条广告自动点左上角喇叭，**只静音广告音轨，不动手机媒体音量**
- 自动处理：开屏「跳过 N」、短剧「继续观看」挽留、「N 秒后进入直播间」取消、券弹窗、权益弹窗
- 掉进直播间或广告卡死时自动逃生（返回 / 回桌面重进 / `am force-stop` 强杀）
- 识别「领取成功」红底白字角标并点右侧 ×，形成领奖闭环
- 单日封顶（30 天）或「今日已领完」时主动停止，不空转
- 每秒写一次 `status.json`，方便 AI Agent 或脚本轮询进度

## 运行环境

| 项目 | 要求 |
|---|---|
| 电脑 | Windows 10/11，PowerShell 可用 |
| Python | 3.9~3.12，推荐 **3.12**（依赖已锁版本；3.13/3.14 没有 onnxruntime 1.18 的预编译包） |
| 手机 | 安卓真机，USB 数据线可传数据（很多线只能充电） |
| App | 汽水音乐 `com.luna.music`，**已由用户本人登录** |
| 调试 | 开发者选项 → USB 调试；**OPPO / 真我 / 一加还需打开「USB 调试（安全设置）」**，否则能截图但点不动 |

依赖固定为：`onnxruntime==1.18.1`、`opencv-python==4.10.0.84`、`numpy==1.26.4`、`rapidocr-onnxruntime==1.4.4`。不要随意升级 onnxruntime（1.32 在部分老 Xeon 上会直接崩溃）。

---

## 快速开始

以下全部命令都在**仓库根目录**执行。

### 1. 下载

```powershell
git clone https://github.com/qwqw2271722/qishui-ad-auto.git
cd qishui-ad-auto
```

仓库自带 `adb.exe`，但不带 Python 虚拟环境，依赖由 `setup.ps1` 现装。

### 2. 插线，让 AI 识别你的手机

先把手机用数据线连上电脑（解锁，USB 用途选「传输文件」），然后让 AI 跑一次体检：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Json
```

脚本会从两个来源认手机：

- adb 已授权时：读 `brand`、`model`、`manufacturer`、`android`
- **USB 调试还没开、adb 看不到设备时**：从 Windows 设备列表里找线索，输出 `guess_brand`、`pnp_devices`（例如设备名里带 "Redmi K60"、"HUAWEI P30"）

如果两类都拿不到，直接告诉 AI 你的手机品牌、型号和系统版本即可。

### 3. 按 AI 给的品牌步骤开启 USB 调试（必须手动完成）

AI 会根据识别结果，从 [`references/usb-debugging.md`](references/usb-debugging.md) 里挑出**你这台手机**的路径，告诉你具体怎么点。不同品牌入口差别很大：

| 品牌 | 关键路径摘要 |
|---|---|
| 小米 / 红米 | 我的设备 → 全部参数 → 连点「OS 版本」7 次 → 更多设置 → 开发者选项 |
| 华为 / 荣耀 | 关于手机 → 连点版本号 7 次 → 系统和更新 → 开发人员选项 |
| vivo / iQOO | 系统管理 → 关于手机 → 版本信息 → 连点软件版本号 7 次 → 开发者选项 |
| OPPO / 真我 / 一加 | 关于本机 → 连点版本号 7 次 → 其他设置 → 开发者选项；**还要开「USB 调试（安全设置）」** |
| 三星 | 关于手机 → 软件信息 → 连点版本号 7 次 → 开发者选项 |
| Pixel / 原生 Android | 关于手机 → 连点版本号 7 次 → 系统 → 开发者选项 |

上表只是摘要，**完整步骤和备选路径以 AI 给你的品牌引导为准**。开启后手机弹「允许 USB 调试」→ 点「允许」（可勾选始终允许）。

然后打开汽水音乐并登录，停在首页播放页（能看到右下角「免费听 N 天」胶囊）。登录必须用户本人操作，脚本无法代登录。

> AI 会重新跑一次体检确认 `device` 和 `brand` 已能读到，不会假设你开完就一定成功。

### 4. 环境体检 + 安装依赖

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Json
```

返回的 JSON 关键字段：`python`、`adb`、`device`、`model`、`android`、`screen`、`deps`、`selfcheck`、`hints`。

| 结果 | 处理方式 |
|---|---|
| `python=false` | 安装 Python 3.12 并勾选 Add to PATH，装完重开终端 |
| `adb=false` | 手动下载 platform-tools 解压到 `assets\platform-tools\` |
| `device=null` | 换数据线 / 选传输文件 / 开 USB 调试 / 点手机上的允许 |
| `device_state=unauthorized` | 看手机屏幕点「允许 USB 调试」 |
| `deps=false` | 去掉 `-SkipInstall` 重新运行 setup，等 2~5 分钟装完 |
| `selfcheck=false` | 按日志排查依赖版本，尤其是 Python 与 onnxruntime |

### 5. 校准（换机型或 App 改版后必做）

```powershell
assets\.venv\Scripts\python.exe scripts\calibrate.py
```

确认输出里有「首页入口『免费听』：1 个」；如果是 0 个，把手机切回正确的首页播放页再跑一次。

### 6. 启动挂机

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

脚本会设置 `svc power stayon usb`（插着 USB 不熄屏）+ 亮屏，然后后台启动并立即返回。也可以直接双击 `assets\汽水音乐一键启动.bat`。

### 7. 查看进度

```powershell
powershell -ExecutionPolicy Bypass -File scripts\status.ps1 -Json
```

`assets\runtime\status.json` 每秒刷新，字段说明：

| 字段 | 含义 |
|---|---|
| `ts` | 最近更新时间 |
| `pid` | 挂机进程号 |
| `last` | 最近一次动作，如 `→ 领取奖励 @(360,893)` |
| `claims` | **本次运行**累计领取次数 |
| `days` | 首页胶囊显示的免费听天数 |
| `ad` | 当前是否处于广告页 |
| `finished` | 只在结束时出现：`cap`（30 天封顶）/ `quota`（今日已领满） |

建议每 60 秒轮询一次，只在有变化时汇报。状态文件超过 3 分钟不更新且进程不在，说明异常退出，去看 `assets\runtime\logs\` 里最新日志。

### 8. 停止

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
```

按 `bot.pid` 精确杀进程，找不到再按命令行匹配 `qishui_bot.py` 兜底。

---

## 给 AI Agent 使用

`SKILL.md` 是给 Agent 的操作手册：体检 → **识别手机品牌** → 按 [`references/usb-debugging.md`](references/usb-debugging.md) 给用户对应品牌的 USB 调试步骤 → 复检 → 校准 → 启动 → 每 60 秒读状态 → 收工。将整个仓库目录放到 WorkBuddy 的 user skills 目录（`$env:USERPROFILE\.workbuddy\skills\qishui-ad-auto`）后重载即可。

Agent 负责识别与引导、跑脚本、轮询状态。**不要自己算坐标、不要自己点手机、不要把 OPPO 的步骤套给所有品牌。**

## 目录结构

```
qishui-ad-auto/
├── SKILL.md                       # Agent 操作手册
├── README.md                      # 本说明
├── assets/
│   ├── qishui_bot.py              # 核心挂机程序
│   ├── requirements.txt           # 锁版本依赖
│   ├── tpl_spk_on.png             # 广告喇叭模板（有声态）
│   ├── tpl_spk_off.png            # 广告喇叭模板（静音态）
│   ├── platform-tools/adb.exe     # 自带 adb
│   ├── 汽水音乐一键启动.bat        # 手动双击启动
│   └── runtime/                   # 运行时生成：status.json / logs / shots / bot.pid
├── references/
│   ├── rules.md                   # 42 条实测规则与踩坑记录
│   └── usb-debugging.md           # 按品牌识别与开启 USB 调试的引导手册
└── scripts/
    ├── setup.ps1                  # 环境体检 + 依赖安装
    ├── calibrate.py               # 识别校准
    ├── start.ps1                  # 后台启动
    ├── status.ps1                 # 读进度
    └── stop.ps1                   # 停止
```

## 工作原理（摘要）

主循环是固定优先级的决策链，顺序不能调换：

> 喇叭静音 → 额度判定 → 领取奖励 → 关券弹窗 → 继续观看 → 取消进直播间 → 领取成功角标 → 倒计时等待 → 顶部条重认 → 直播间逃生 → 首页入口

几个关键点：

- **倒计时必须排在直播间逃生之前**，否则直播形式的正常广告会被误杀。
- **「继续观看」必须排在「取消」之前**，短剧弹窗是模态层，压住底部取消按钮。
- 后台线程持续抓原始 `screencap` 帧（RGBA，比 PNG 快约 0.2s），主循环只取最新帧，单次决策约 0.9 秒。
- 所有空闲阈值按**秒**算，不按轮数（0.2s 轮询下 8 轮只有 1.6 秒）。
- 喇叭定位有两条路：模板匹配（按屏宽缩放，阈值 0.86）+ OCR 徽标比例推算（带白像素校验），不写死坐标。已在 480/720/900/1080/1440 五种宽度验证。
- 封顶判定三路：首页胶囊天数 ≥ 30、出现「第 30 日畅听」弹窗、入口连点 3 次进不去广告。

完整规则与实测数据见 [`references/rules.md`](references/rules.md)。

## 换机型 / App 改版

先跑 `calibrate.py` 拿事实，再改 `assets\qishui_bot.py` 顶部常量：

`HOME_ENTRY_KEYWORD`、`CLAIM_BUTTON`、`CLAIM_BADGE`、`CONTINUE_WATCH`、`LIVE_PROMPT`、`QUOTA_KEYWORDS`、`FORBIDDEN`、`CAP_DAYS`。

分辨率一般不用改：模板按屏宽缩放，OCR 定位全用相对比例。

## 常见问题

| 症状 | 处理 |
|---|---|
| 能截图、点不动 | OPPO/真我/一加没开「USB 调试（安全设置）」 |
| 一直待机不进广告 | 不在首页播放页，或入口文案变了 → 跑 `calibrate.py` |
| 卡在短剧弹窗 | 「继续观看」优先于「取消」，别改顺序 |
| 广告还有声音 | 跑 `calibrate.py` 看「广告喇叭」两行定位 |
| 频繁重启 App | 空闲阈值必须按秒算，不能按轮数 |
| 掉进直播间出不来 | 返回键被广告容器吞掉，脚本已内置 `am force-stop` 重进 |
| `finished=cap` / `quota` | 今日已领满，收工即可，不要重启 |

## 调试模式

```powershell
assets\.venv\Scripts\python.exe assets\qishui_bot.py --once        # 截一屏并打印 OCR
assets\.venv\Scripts\python.exe assets\qishui_bot.py --dry-run     # 只决策不点击
assets\.venv\Scripts\python.exe assets\qishui_bot.py --max-claims 3  # 领 3 次就停
```
