# -*- coding: utf-8 -*-
"""
汽水音乐 · 自动看广告领免费听（OPPO PHJ110 / Android 13 / 720x1612 实测适配）

实测出来的真实链路（和网上 1080x2400 那套完全不同）：
  首页播放页右侧「免费听N天」胶囊  →  点进激励视频（com.ss.android.excitingvideo.ExcitingVideoActivity）
  →  顶部「N秒后可领取奖励」
  →  中途弹「N秒后进入直播间 [取消]」   ← 必须点「取消」，否则被动进直播间
  →  倒计时走完，顶部出现「领取成功 ×」  ← 点右边的 ×
  →  中心弹「领取奖励」               ← 点它，立刻开下一条广告
  →  闭环

必须避开的陷阱：
  · 「坚持退出」           点了就白看
  · 「再看1个视频提前得」   会多绕一条广告
  · 「立即使用 / 马上抢」   商品落地页按钮，点了会跳电商
  · 「N秒后进入直播间」     不处理就会进直播间

用法：
  python qishui_bot.py --once        截一屏打印 OCR（调试）
  python qishui_bot.py --dry-run     只决策不点击
  python qishui_bot.py               正式挂机
"""
from __future__ import annotations

import argparse
import atexit
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import json

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

# ========================= 配置 =========================
BASE_DIR = Path(__file__).resolve().parent
def _find_adb() -> str:
    """优先用随包 adb，其次系统 PATH 里的 adb——换个电脑也不用改路径"""
    local = BASE_DIR / "platform-tools" / "adb.exe"
    if local.is_file():
        return str(local)
    for name in ("adb.exe", "adb"):
        found = shutil.which(name)
        if found:
            return found
    return str(local)


ADB = _find_adb()
DEVICE_SERIAL: Optional[str] = None
LOG_DIR = BASE_DIR / "runtime" / "logs"
STATUS_FILE = BASE_DIR / "runtime" / "status.json"
SHOT_DIR = BASE_DIR / "runtime" / "shots"

APP_PACKAGE = "com.luna.music"
OCR_SCORE = 0.55
OCR_MAX_WIDTH = 720          # 这台机正好 720 宽，1:1 不缩放

# 首页入口胶囊
HOME_ENTRY_KEYWORD = "免费听"
# 领奖弹窗按钮
CLAIM_BUTTON = "领取奖励"
# 领奖完成角标
CLAIM_BADGE = "领取成功"
# 短剧广告挽留弹窗：必须点「继续观看」，点了「坚持退出」就白看
CONTINUE_WATCH = "继续观看"
# 进直播间挽留
LIVE_PROMPT = "进入直播间"
CANCEL_BUTTON = "取消"
# 直播间特征（说明已经掉进去了，要逃）
LIVE_ROOM_HINTS = ("更多直播", "本场点赞", "人气榜", "马上抢", "直播中")
# 当日额度用尽
CAP_DAYS = 30             # 单日封顶天数：首页胶囊到 30 天就停，不再空转
QUOTA_KEYWORDS = ("今日已领完", "今日次数已用完", "今日已达上限", "明日再来", "明天再来", "次数已用完")
# 绝对不点
FORBIDDEN = ("坚持退出", "再看1个视频", "立即使用", "马上抢", "立即购买", "去逛逛", "查看详情")

POLL = 0.2
CLICK_GAP = 0.9
JITTER = 5
MAX_RUNTIME_MIN = 240
# =======================================================


@dataclass
class Box:
    text: str
    score: float
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2


_log: Optional[Path] = None
_LAST_MSG = {"text": "启动"}
_STATUS_T = {"t": 0.0}
_last: dict[str, float] = {}


def log(msg: str) -> None:
    _LAST_MSG["text"] = msg
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    if _log:
        try:
            with open(_log, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass


def write_status(force: bool = False, **kw) -> None:
    """给上层 AI 轮询的机器状态：天数、已领次数、当前动作、是否结束"""
    now = time.time()
    if not force and now - _STATUS_T["t"] < 1.0:
        return
    _STATUS_T["t"] = now
    data = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "pid": os.getpid(),
            "last": _LAST_MSG["text"]}
    data.update(kw)
    try:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def adb(args: list[str], timeout: int = 25) -> subprocess.CompletedProcess:
    cmd = [ADB] + (["-s", DEVICE_SERIAL] if DEVICE_SERIAL else []) + args
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
    return subprocess.run(cmd, capture_output=True, timeout=timeout, **flags)


def adb_text(args: list[str], timeout: int = 25) -> str:
    return (adb(args, timeout).stdout or b"").decode("utf-8", "replace").strip()


def screenshot() -> Optional[np.ndarray]:
    r = adb(["exec-out", "screencap", "-p"], 30)
    if r.returncode != 0 or not r.stdout:
        return None
    return cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)


# ---------- 零拷贝抓帧：原始通道比 PNG 快 0.2s ----------
def grab_raw() -> Optional[np.ndarray]:
    """screencap 原始数据：16 字节头(w,h,fmt,colorspace) + RGBA"""
    r = adb(["exec-out", "screencap"], 12)
    if r.returncode != 0 or not r.stdout:
        return None
    buf = np.frombuffer(r.stdout, np.uint8)
    if buf.size < 16:
        return None
    w, h = int(buf[:8].view(np.uint32)[0]), int(buf[:8].view(np.uint32)[1])
    off = buf.size - w * h * 4
    if w <= 0 or h <= 0 or off not in (0, 16):
        return None
    return cv2.cvtColor(buf[off:].reshape(h, w, 4), cv2.COLOR_RGBA2BGR)


_FRAME = {"q": queue.Queue(maxsize=1), "stop": False}


def _grab_loop() -> None:
    """后台常抓：抓帧(0.6s) 和 OCR(0.6s) 并行，主循环永远拿到最新画面"""
    while not _FRAME["stop"]:
        try:
            img = grab_raw()
        except Exception:            # adb 偶尔超时，线程不能死，否则整个挂机卡住
            time.sleep(0.3)
            continue
        if img is None:
            time.sleep(0.15)
            continue
        try:
            _FRAME["q"].put_nowait(img)
        except queue.Full:
            try:
                _FRAME["q"].get_nowait()
            except queue.Empty:
                pass
            try:
                _FRAME["q"].put_nowait(img)
            except queue.Full:
                pass


def start_grabber() -> None:
    _FRAME["stop"] = False
    while not _FRAME["q"].empty():
        _FRAME["q"].get_nowait()
    threading.Thread(target=_grab_loop, daemon=True).start()


def stop_grabber() -> None:
    _FRAME["stop"] = True


def take_frame(timeout: float = 0.9) -> Optional[np.ndarray]:
    """取一帧最新画面；抓帧线程没起来或超时就走同步截图兜底"""
    try:
        return _FRAME["q"].get(timeout=timeout)
    except queue.Empty:
        pass
    img = screenshot()
    return img if img is not None else grab_raw()


def frame_changed(prev: Optional[np.ndarray], cur: np.ndarray, thresh: float = 3.0) -> bool:
    """缩小成 36x80 灰度比差异，几个毫秒：界面有没有明显变化（弹窗/角标出现）"""
    if prev is None:
        return True
    a = cv2.resize(prev, (80, 36), interpolation=cv2.INTER_AREA)
    b = cv2.resize(cur, (80, 36), interpolation=cv2.INTER_AREA)
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) > thresh


_SCREEN = {"w": 720, "h": 1612}


def drain_frames() -> None:
    """点完丢掉旧帧，否则下一次决策看到的是点击前的画面"""
    while True:
        try:
            _FRAME["q"].get_nowait()
        except queue.Empty:
            return


def tap(x: float, y: float) -> None:
    # 钳位：任何点击都必须落在屏幕内，否则 adb 会静默丢弃
    x = max(6, min(float(x), _SCREEN["w"] - 6))
    y = max(6, min(float(y), _SCREEN["h"] - 6))
    time.sleep(random.uniform(0.05, 0.2))
    jx = random.randint(-JITTER, JITTER)
    jy = random.randint(-JITTER, JITTER)
    x = max(6, min(x + jx, _SCREEN["w"] - 6))
    y = max(6, min(y + jy, _SCREEN["h"] - 6))
    adb(["shell", "input", "tap", str(int(x)), str(int(y))])
    time.sleep(0.12)
    drain_frames()


def back() -> None:
    adb(["shell", "input", "keyevent", "4"])


# ---------- 广告静音 ----------
# 用户要求：关的是「广告自己的声音」，不是手机静音。
# 做法：每条广告左上角都有「广告 | 🔊」徽标，点喇叭图标即可把该条广告静音（点完会变成斜杠态）。
MUTE_MEDIA = False          # 不动系统音量（用户明确不要手机静音）
AD_MUTE = True              # 点广告自带喇叭
_SPK_ON = cv2.imread(str(BASE_DIR / "tpl_spk_on.png"), cv2.IMREAD_GRAYSCALE)
_SPK_OFF = cv2.imread(str(BASE_DIR / "tpl_spk_off.png"), cv2.IMREAD_GRAYSCALE)
_SPK_LAST = {"t": 0.0, "tries": 0}
_IDLE_LOG = {"t": 0.0}
_ENTRY = {"t": 0.0, "fails": 0}
TPL_BASE_W = 720          # 模板截取时的屏幕宽度，运行时按比例缩放
_ORIG_VOL = {"idx": None}


def find_ad_speaker(screen: np.ndarray) -> Optional[tuple[str, float, float, float]]:
    """模板匹配：模板截于 720 宽屏，运行时按 实际宽/720 自动缩放，换机型不用改"""
    if _SPK_ON is None or _SPK_OFF is None:
        return None
    w, h = screen.shape[1], screen.shape[0]
    ratio = w / TPL_BASE_W
    top = cv2.cvtColor(screen[:int(h * 0.15), :int(w * 0.6)], cv2.COLOR_BGR2GRAY)
    best: Optional[tuple[str, float, float, float]] = None
    for k in (1.0, 0.88, 1.15):
        for tpl, state in ((_SPK_ON, "on"), (_SPK_OFF, "off")):
            t = cv2.resize(tpl, None, fx=ratio * k, fy=ratio * k, interpolation=cv2.INTER_AREA)
            if t.shape[0] >= top.shape[0] or t.shape[1] >= top.shape[1]:
                continue
            res = cv2.matchTemplate(top, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, ml = cv2.minMaxLoc(res)
            cand = (state, ml[0] + t.shape[1] / 2, ml[1] + t.shape[0] / 2, mx)
            if best is None or mx > best[3]:
                best = cand
    return best


def speaker_from_badge(boxes: list["Box"]) -> Optional[tuple[float, float, float]]:
    """
    OCR 找到「广告」徽标框后按比例推算喇叭位置——完全不依赖像素尺寸，换任何分辨率都成立。
    实测：整段「广告 | 🔊」会被读成一个框（"广告|)"），宽高比约 3.6，喇叭就在框右端。
      合并框：喇叭中心 = x2 - 0.55*字高
      只有「广告」两字：喇叭中心 = x2 + 1.5*字高
    返回 (x, y, 字高)
    """
    for b in boxes:
        t = norm(b.text)
        if not t.startswith("广告"):
            continue
        h = b.y2 - b.y1
        if h < 8:
            continue
        w = b.x2 - b.x1
        merged = (w / h) >= 2.8
        x = b.x2 - 0.55 * h if merged else b.x2 + 1.5 * h
        return x, b.cy, h
    return None


def white_ratio(screen: np.ndarray, cx: float, cy: float, size: float) -> float:
    """候选点周围一块区域里白像素占比：用来确认那里真是白色图标而不是背景"""
    h, w = screen.shape[:2]
    half = max(4, int(size * 0.7))
    x1, x2 = max(0, int(cx - half)), min(w, int(cx + half))
    y1, y2 = max(0, int(cy - half)), min(h, int(cy + half))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    g = cv2.cvtColor(screen[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    return float((g > 200).mean())


def ad_sound_off(screen: np.ndarray, boxes: list["Box"], dry: bool, on_score: float = 0.86) -> bool:
    """
    关掉这条广告自己的音轨（不是手机静音）。两条路定位，都不写死坐标：
      1) 模板匹配（按屏宽缩放）——同态 1.00 / 异态 0.73，阈值 0.86
      2) OCR 徽标回退（按字高比例推算）——模板匹配不上时用，附带白像素校验防误点
    点完立刻复查：变斜杠态即成功；仍是喇叭态就再试一次，最多 2 次，避免疯狂点在错误位置。
    """
    if not AD_MUTE:
        return False
    if time.time() - _SPK_LAST["t"] < 2.5:
        return False
    if _SPK_LAST["tries"] >= 2:
        return False

    hit = find_ad_speaker(screen)
    if hit and hit[0] == "off" and hit[3] >= 0.80:
        _SPK_LAST["tries"] = 0        # 这条已经是静音态
        return False

    cx = cy = 0.0
    how = ""
    if hit and hit[0] == "on" and hit[3] >= on_score:
        cx, cy, how = hit[1], hit[2], f"模板 {hit[3]:.2f}"
    else:
        b = speaker_from_badge(boxes)
        if not b:
            return False
        cx, cy, hh = b
        ratio = white_ratio(screen, cx, cy, hh)
        if not (0.02 <= ratio <= 0.6):
            return False              # 那里没有白色图标，宁可不点
        how = f"徽标推算 白像素{ratio:.2f}"

    _SPK_LAST["t"] = time.time()
    _SPK_LAST["tries"] += 1
    log(f"广告声音：点喇叭 @({int(cx)},{int(cy)}) {how}" + ("  [dry]" if dry else ""))
    if dry:
        return False
    tap(cx, cy)
    time.sleep(0.45)
    fr = take_frame(0.6)
    after = find_ad_speaker(fr) if fr is not None else None
    if after and after[0] == "off" and after[3] >= 0.80:
        log("广告声音：已切到静音态")
        _SPK_LAST["tries"] = 0
    return True


def _parse_vol(txt: str) -> Optional[int]:
    m = re.search(r"volume is (\d+) in range", txt or "")
    return int(m.group(1)) if m else None


def mute_media() -> None:
    """把媒体音量拉到 0，广告就没声音了；跑完自动还原"""
    if not MUTE_MEDIA:
        return
    try:
        cur = _parse_vol(adb_text(["shell", "cmd", "media_session", "volume", "--stream", "3", "--get"]))
        if cur is None:
            log("读不到当前音量，跳过静音")
            return
        _ORIG_VOL["idx"] = cur
        adb(["shell", "cmd", "media_session", "volume", "--stream", "3", "--set", "0"])
        log(f"已静音（原音量 {cur}/16，结束后恢复）")
    except Exception as e:  # noqa: BLE001
        log(f"静音失败：{e}")


def restore_media() -> None:
    if not MUTE_MEDIA or _ORIG_VOL["idx"] is None:
        return
    try:
        adb(["shell", "cmd", "media_session", "volume", "--stream", "3", "--set", str(_ORIG_VOL["idx"])])
        log(f"已恢复音量 {_ORIG_VOL['idx']}/16")
    except Exception:
        pass


def current_activity() -> str:
    txt = adb_text(["shell", "dumpsys", "activity", "activities"])
    for line in txt.splitlines():
        if "topResumedActivity" in line or "mResumedActivity" in line:
            return line.strip()
    return ""


_ocr: Optional[RapidOCR] = None


def ocr_engine() -> RapidOCR:
    global _ocr
    if _ocr is None:
        log("加载 OCR 模型…")
        _ocr = RapidOCR()
    return _ocr


def norm(text: str) -> str:
    s = (text or "").strip().replace(" ", "")
    s = re.sub(r"[×xX✕✖·•|丨]+$", "", s)
    s = re.sub(r"^[×xX✕✖·•|丨]+", "", s)
    return s


def read_boxes(screen: np.ndarray, y_from: float = 0.0, y_to: float = 1.0, upscale: float = 1.0) -> list[Box]:
    """y_from/y_to 是相对高度的裁剪区间；红底白字这类低对比区域用 upscale 放大再识别"""
    h, w = screen.shape[:2]
    y0, y1 = int(h * y_from), int(h * y_to)
    roi = screen[y0:y1, :]
    scale = 1.0
    img = roi
    if w > OCR_MAX_WIDTH:
        scale = OCR_MAX_WIDTH / w
        img = cv2.resize(roi, (OCR_MAX_WIDTH, int(roi.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    if upscale > 1.0:
        img = cv2.resize(img, None, fx=upscale, fy=upscale, interpolation=cv2.INTER_CUBIC)
        # scale 是「图片像素 / 原始像素」的比值：放大后要相乘，不能相除
        scale = scale * upscale
    result, _ = ocr_engine()(img)
    out: list[Box] = []
    if not result:
        return out
    for item in result:
        pts, text, score = item[0], str(item[1]), float(item[2])
        if score < OCR_SCORE:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        out.append(Box(
            text, score,
            min(xs) / scale, (min(ys) / scale) + y0,
            max(xs) / scale, (max(ys) / scale) + y0,
        ))
    return out


def hits(boxes: list[Box], keyword: str) -> list[Box]:
    res = []
    for b in boxes:
        t = norm(b.text)
        if keyword in t and not any(f in t for f in FORBIDDEN):
            res.append(b)
    return res


_REPEAT = {"label": "", "n": 0}
_NEED_RESET = {"flag": False}


def click_box(b: Box, label: str, dry: bool, dx: float = 0, dy: float = 0) -> None:
    x, y = b.cx + dx, b.cy + dy
    key = f"{label}:{int(x)}_{int(y)}"
    now = time.time()

    # 同一个动作连点超过 3 次说明界面没响应（多半是被模态层盖住），触发重置逃生
    if label == _REPEAT["label"]:
        _REPEAT["n"] += 1
    else:
        _REPEAT["label"] = label
        _REPEAT["n"] = 1
    if _REPEAT["n"] > 3:
        log(f"「{label}」连点 {_REPEAT['n']} 次无响应，判定被遮挡，触发重置")
        _NEED_RESET["flag"] = True
        _REPEAT["n"] = 0
        return

    if key in _last and now - _last[key] < 1.8:
        return
    _last[key] = now
    log(f"→ {label} @({int(x)},{int(y)}) 「{norm(b.text)}」" + ("  [dry]" if dry else ""))
    if not dry:
        tap(x, y)


def find_row_cancel(boxes: list[Box]) -> Optional[Box]:
    """
    找「N秒后进入直播间」旁边的「取消」。
    两种情况都要处理：
      a) 取消是独立文字框 → 取右侧同行那个
      b) OCR 把「进去后进入直播间 取消」合并成一个框 → 直接点该框最右端
    """
    for p in hits(boxes, LIVE_PROMPT):
        if CANCEL_BUTTON in norm(p.text):
            # 合并框：取消在最右侧，往右端偏移，避开中间的正文
            return Box(p.text, p.score, p.x2 - 34, p.y1, p.x2, p.y2)
        for c in boxes:
            if norm(c.text) != CANCEL_BUTTON:
                continue
            if abs(c.cy - p.cy) <= max(40, (p.y2 - p.y1) * 1.6) and c.cx > p.cx:
                return c
    return None


def real_claim_button(boxes: list[Box], screen_h: int) -> Optional[Box]:
    """
    只认真正的领奖弹窗按钮。
    必须排除顶部那条「N秒后可领取奖励」倒计时横幅——它包含「领取奖励」四个字，
    早期版本就是被它骗着点了两次，刷出假领取。
    判据：不含「秒」、不含「可领取」，且落在屏幕中段。
    """
    cand = []
    for b in hits(boxes, CLAIM_BUTTON):
        t = norm(b.text)
        if "秒" in t or "可领取" in t or "奖励时长" in t:
            continue
        if not (screen_h * 0.30 <= b.cy <= screen_h * 0.80):
            continue
        cand.append(b)
    if not cand:
        return None
    return sorted(cand, key=lambda b: (-b.score, abs(b.cy - screen_h * 0.55)))[0]


def dismiss_popup(boxes: list[Box]) -> Optional[Box]:
    """关掉直播间券弹窗等遮挡层"""
    for kw in ("开心收下", "我知道了", "以后再说"):
        cand = hits(boxes, kw)
        if cand:
            return sorted(cand, key=lambda b: -b.score)[0]
    return None


def find_skip(boxes: list[Box], screen_h: int) -> Optional[Box]:
    """开屏广告右上角的「跳过 5」——不点就白等十几秒"""
    for b in boxes:
        t = norm(b.text).replace(" ", "")
        if re.fullmatch(r"跳过\d*", t) and b.cy < screen_h * 0.30:
            return b
    return None


def announcement_dialog(boxes: list[Box], screen_h: int) -> bool:
    """「恭喜获得 第N日畅听」这类权益弹窗：它会挡住首页入口，按返回即可关掉"""
    for b in boxes:
        t = norm(b.text)
        if ("恭喜" in t and "获得" in t) or ("畅听" in t and b.cy > screen_h * 0.55):
            return True
    return False


def countdown_secs(boxes: list[Box]) -> Optional[int]:
    best = None
    for b in boxes:
        t = norm(b.text)
        m = re.search(r"(\d{1,3})秒后", t) or re.search(r"再看(\d{1,3})秒", t)
        if m and 0 <= int(m.group(1)) <= 120:
            n = int(m.group(1))
            best = n if best is None else min(best, n)
    return best


def capsule_days(boxes: list[Box]) -> Optional[int]:
    """从首页胶囊「免费听N天」里抠出天数，用来判定是否已封顶"""
    for b in boxes:
        m = re.search(r"免费听\s*(\d+)\s*天", norm(b.text))
        if m:
            return int(m.group(1))
    return None


def quota_left(boxes: list[Box]) -> bool:
    return any(k in norm(b.text) for b in boxes for k in QUOTA_KEYWORDS)


def in_live_room(boxes: list[Box]) -> bool:
    return sum(1 for b in boxes if any(k in norm(b.text) for k in LIVE_ROOM_HINTS)) >= 3


def is_ad_page(boxes: list[Box]) -> bool:
    for b in boxes:
        t = norm(b.text)
        if t.startswith("广告") and len(t) <= 4:
            return True
    return False


def main() -> None:
    global DEVICE_SERIAL, _log
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-claims", type=int, default=0)
    ap.add_argument("--serial", default=None)
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    _log = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}.log"

    if args.serial:
        DEVICE_SERIAL = args.serial
    if not Path(ADB).is_file():
        log(f"找不到 adb：{ADB}")
        sys.exit(1)

    lines = [l.strip() for l in adb_text(["devices"]).splitlines()[1:] if l.strip()]
    ready = [l.split()[0] for l in lines if l.endswith("device")]
    if not ready:
        log("没有已授权设备，检查 USB 调试 / 是否点了允许")
        for l in lines:
            log("  " + l)
        sys.exit(2)
    if not DEVICE_SERIAL:
        DEVICE_SERIAL = ready[0]

    model = adb_text(["shell", "getprop", "ro.product.model"])
    ver = adb_text(["shell", "getprop", "ro.build.version.release"])
    log(f"设备 {model} / Android {ver} / {DEVICE_SERIAL}")

    if args.once:
        sh = screenshot()
        if sh is None:
            log("截图失败")
            sys.exit(3)
        cv2.imwrite(str(SHOT_DIR / "once.png"), sh)
        act = current_activity()
        log("当前页面 " + (act.split("com.")[-1][:60] if act else "?"))
        for b in read_boxes(sh):
            print(f"  {b.score:.2f}\t{b.text}\t({int(b.cx)},{int(b.cy)})")
        return

    if MUTE_MEDIA:
        mute_media()
    atexit.register(restore_media)
    atexit.register(stop_grabber)
    log("开始挂机。手机保持亮屏、留在汽水音乐。Ctrl+C 停止。")
    ocr_engine()
    start_grabber()
    claims = 0
    last = time.time()
    live_back = 0
    t0 = time.time()

    while True:
        try:
            if (time.time() - t0) / 60 > MAX_RUNTIME_MIN:
                log(f"达到 {MAX_RUNTIME_MIN} 分钟上限，收工。累计领取 {claims}")
                break

            if _NEED_RESET["flag"]:
                log("重置：回桌面并重进 App")
                adb(["shell", "input", "keyevent", "3"])
                time.sleep(2)
                adb(["shell", "monkey", "-p", APP_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1"])
                time.sleep(3)
                _NEED_RESET["flag"] = False
                _REPEAT["label"] = ""
                _REPEAT["n"] = 0
                continue

            sh = take_frame()
            if sh is None:
                log("截图失败，重试")
                time.sleep(1.0)
                continue
            boxes = read_boxes(sh)
            _SCREEN['w'] = sh.shape[1]
            _SCREEN['h'] = sh.shape[0]
            write_status(days=capsule_days(boxes), claims=claims, ad=is_ad_page(boxes))

            # 入口点了却没进广告 → 多半是今日已领满（汽水音乐单日封顶 30 天）
            if _ENTRY["t"] and time.time() - _ENTRY["t"] > 5:
                if is_ad_page(boxes) or not hits(boxes, HOME_ENTRY_KEYWORD):
                    _ENTRY["fails"] = 0
                else:
                    _ENTRY["fails"] += 1
                    log(f"入口点不动 {_ENTRY['fails']}/3，疑似今日已领满")
                    if _ENTRY["fails"] >= 3:
                        log(f"连续 3 次点入口进不去广告，判定今日已领满，收工。累计领取 {claims}")
                        write_status(force=True, claims=claims, finished="quota")
                        break
                _ENTRY["t"] = 0.0

            # 0) 广告自带声音：看到有声态喇叭就点静音（不影响手机其他声音）
            if ad_sound_off(sh, boxes, args.dry_run):
                last = time.time()
                time.sleep(0.6)
                continue

            if quota_left(boxes):
                log(f"提示今日已领满，收工。累计领取 {claims}")
                write_status(force=True, claims=claims, finished="quota")
                break

            # 0.1) 首页胶囊封顶判定：免费听N天 ≥ 上限就直接结束，不再空转
            days = capsule_days(boxes)
            if days is not None and days >= CAP_DAYS:
                log(f"首页显示「免费听{days}天」，已达单日上限 {CAP_DAYS} 天，任务结束。今日累计领取 {claims} 次")
                write_status(force=True, days=days, claims=claims, finished="cap")
                break

            # 1.5) 开屏广告「跳过N」：不点就要白等十几秒
            skip = find_skip(boxes, sh.shape[0])
            if skip:
                click_box(skip, "跳过开屏", args.dry_run)
                last = time.time()
                time.sleep(0.5)
                continue

            # 1.6) 「恭喜获得 第N日畅听」权益弹窗：挡住首页入口，按返回关掉
            if announcement_dialog(boxes, sh.shape[0]):
                all_text = " ".join(norm(b.text) for b in boxes)
                log("权益弹窗（恭喜获得/畅听），按返回关闭")
                back()
                last = time.time()
                time.sleep(0.8)
                if f"第{CAP_DAYS}日" in all_text:
                    log(f"已领取到第 {CAP_DAYS} 日，任务结束。今日累计领取 {claims} 次")
                    write_status(force=True, claims=claims, finished="cap")
                    break
                continue

            # 1) 领奖弹窗（最高优先级）
            claim = real_claim_button(boxes, sh.shape[0])
            if claim:
                click_box(claim, "领取奖励", args.dry_run)
                last = time.time()
                claims += 1
                _SPK_LAST["tries"] = 0
                log(f"累计领取 {claims} 次")
                if args.max_claims and claims >= args.max_claims:
                    log(f"达到目标 {args.max_claims}，收工")
                    return
                time.sleep(CLICK_GAP)
                continue

            # 2) 券弹窗等遮挡层 → 先关掉，否则下面的按钮点不到
            pop = dismiss_popup(boxes)
            if pop:
                click_box(pop, "关闭弹窗", args.dry_run)
                last = time.time()
                time.sleep(0.4)
                continue

            # 3) 短剧挽留弹窗 → 点「继续观看」（它在模态层，压住下面的取消按钮）
            cw = hits(boxes, CONTINUE_WATCH)
            if cw:
                click_box(sorted(cw, key=lambda b: -b.score)[0], "继续观看", args.dry_run)
                last = time.time()
                time.sleep(0.5)
                continue

            # 4) 进直播间挽留 → 点取消
            cancel = find_row_cancel(boxes)
            if cancel:
                click_box(cancel, "取消进直播间", args.dry_run)
                last = time.time()
                time.sleep(0.4)
                continue

            # 5) 领奖角标 → 点它右边的 ×
            badge = hits(boxes, CLAIM_BADGE)
            if badge:
                b = sorted(badge, key=lambda x: -x.score)[0]
                click_box(b, "领取成功角标", args.dry_run, dx=14)
                last = time.time()
                time.sleep(0.9)
                continue

            # 6) 广告倒计时 → 只等待，绝不打断
            #    直播形式的激励广告也有倒计时，先认倒计时再判直播间，
            #    否则会把正常的直播广告当异常杀掉，白耗时长
            cd = countdown_secs(boxes)
            if cd is not None and cd >= 1:
                wait = max(0.3, min(cd - 0.3, 1.0))
                if cd >= 8 or cd <= 3:
                    log(f"倒计时 {cd}s，每 {wait:.1f}s 复查")
                time.sleep(wait)
                continue

            # 6.5) 广告页但整屏没读到倒计时/角标 → 顶部条放大重认，再不行按固定位置关
            #      红底白字的「领取成功 ×」在整屏 OCR 里会被读成乱七八糟的字
            if is_ad_page(boxes):
                top = read_boxes(sh, 0.0, 0.10, upscale=2.0)
                tb = hits(top, CLAIM_BADGE)
                if tb:
                    b = sorted(tb, key=lambda x: -x.score)[0]
                    click_box(b, "领取成功角标(重认)", args.dry_run, dx=14)
                    time.sleep(0.9)
                    last = time.time()
                    continue
                tcd = countdown_secs(top)
                if tcd is not None and tcd >= 1:
                    log(f"倒计时(重认) {tcd}s")
                    last = time.time()
                    time.sleep(max(0.3, min(tcd - 0.3, 1.0)))
                    continue
                if time.time() - last > 6:
                    log("广告页连续 6s 无进展，按固定位置点关闭 ×")
                    tap(sh.shape[1] * 0.903, sh.shape[0] * 0.0745)
                    last = time.time()
                    time.sleep(2)
                    continue

            # 7) 没有倒计时却出现直播间特征 → 确实掉进去了，逃
            if in_live_room(boxes):
                live_back += 1
                log(f"直播间界面（第 {live_back} 次），按返回")
                back()
                time.sleep(1.5)
                if live_back >= 2:
                    log("返回无效，回桌面重进 App")
                    adb(["shell", "input", "keyevent", "3"])
                    time.sleep(2)
                    adb(["shell", "monkey", "-p", APP_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1"])
                    time.sleep(3)
                    live_back = 0
                last = time.time()
                continue
            live_back = 0

            # 8) 首页入口胶囊「免费听N天」
            entry = hits(boxes, HOME_ENTRY_KEYWORD)
            if entry:
                b = sorted(entry, key=lambda x: (-x.score, x.cy))[0]
                click_box(b, "进入广告", args.dry_run)
                _ENTRY["t"] = time.time()
                last = time.time()
                time.sleep(CLICK_GAP)
                continue

            top = " | ".join(norm(b.text) for b in sorted(boxes, key=lambda x: x.cy)[:6])
            # 0.8s 一轮，日志每 3s 打一条，不然刷屏
            if time.time() - _IDLE_LOG["t"] > 3:
                _IDLE_LOG["t"] = time.time()
                log(f"待机 {time.time() - last:.1f}s {top[:100]}")
            if time.time() - last > 22:
                # 广告状态被 App 记着，光回桌面重进会原样弹回来，必须强杀
                log("超过 22s 无进展，强杀 App 重进")
                adb(["shell", "am", "force-stop", APP_PACKAGE])
                time.sleep(2)
                adb(["shell", "monkey", "-p", APP_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1"])
                time.sleep(3)
                last = time.time()
            time.sleep(POLL)

        except KeyboardInterrupt:
            log(f"已停止，累计领取 {claims} 次，运行 {(time.time() - t0) / 60:.1f} 分钟")
            return
        except subprocess.TimeoutExpired:
            log("adb 超时，重试")
            time.sleep(3)
        except Exception as e:  # noqa: BLE001
            log(f"异常 {type(e).__name__}: {e}")
            time.sleep(3)


if __name__ == "__main__":
    main()






