# -*- coding: utf-8 -*-
"""适配自检：截一屏，打印屏幕参数、所有识别文字（绝对 + 相对坐标）、关键控件定位。
换机型或 App 改版后先跑这个，确认「免费听」入口和广告徽标都能认出来。
"""
import pathlib
import sys

ASSETS = pathlib.Path(__file__).resolve().parent.parent / "assets"
sys.path.insert(0, str(ASSETS))

import qishui_bot as q  # noqa: E402


def main() -> None:
    lines = [l for l in q.adb_text(["devices"]).splitlines()[1:] if l.strip().endswith("device")]
    if not lines:
        print("没有设备：先开 USB 调试并允许授权")
        sys.exit(2)
    q.DEVICE_SERIAL = lines[0].split()[0]

    model = q.adb_text(["shell", "getprop", "ro.product.model"])
    ver = q.adb_text(["shell", "getprop", "ro.build.version.release"])
    sz = q.adb_text(["shell", "wm", "size"]).replace("Physical size:", "").strip()
    de = q.adb_text(["shell", "wm", "density"]).replace("Physical density:", "").strip()
    print(f"设备 {model} / Android {ver} / {sz} / {de} / {q.DEVICE_SERIAL}\n")

    sh = q.screenshot()
    if sh is None:
        print("截图失败")
        sys.exit(3)
    h, w = sh.shape[:2]
    out_dir = ASSETS / "runtime" / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "calibrate.png"
    import cv2
    cv2.imwrite(str(path), sh)
    print(f"屏幕 {w}x{h}，截图已存 {path}\n")

    boxes = q.read_boxes(sh)
    print(f"{'文字':<22}{'置信':>6}{'绝对坐标':>16}{'相对坐标':>18}")
    for b in boxes:
        print(f"{(q.norm(b.text) or '-')[:20]:<22}{b.score:>6.2f}"
              f"{f'({int(b.cx)},{int(b.cy)})':>16}"
              f"{f'({b.cx / w:.3f},{b.cy / h:.3f})':>18}")

    print("\n关键控件：")
    entry = q.hits(boxes, q.HOME_ENTRY_KEYWORD)
    print(f"  首页入口「免费听」：{len(entry)} 个" +
          (f" → ({int(entry[0].cx)},{int(entry[0].cy)}) 相对({entry[0].cx / w:.3f},{entry[0].cy / h:.3f})" if entry else "（没识别到，请手动进入首页播放页再跑一次）"))
    spk = q.find_ad_speaker(sh)
    print(f"  广告喇叭（模板）：{'无（当前不在广告页）' if not spk else f'状态 {spk[0]} 分 {spk[3]:.2f} 相对({spk[1] / w:.4f},{spk[2] / h:.4f})'}")
    badge = q.speaker_from_badge(boxes)
    print(f"  广告喇叭（徽标推算）：{'无' if not badge else f'相对({badge[0] / w:.4f},{badge[1] / h:.4f}) 字高 {badge[2]:.0f}px'}")


if __name__ == "__main__":
    main()
