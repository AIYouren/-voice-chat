# record.py — 用 ffmpeg 的 dshow 设备录制麦克风(Windows 原生,零 Python 依赖)
# 用法: python record.py <输出.wav>
# 按 Enter 开始录音,再按 Enter 结束;录音中 Ctrl+C 也可结束(会丢弃不满意的录音)
# 可选: STATUS_FILE 环境变量指向状态文件,录音期间写入 "recording" 供悬浮窗显示

import os
import subprocess
import sys
import time

OUT = sys.argv[1] if len(sys.argv) > 1 else "rec.wav"

STATUS = os.environ.get("STATUS_FILE", "")  # 状态文件路径,空=不用状态文件


def set_status(s: str):
    if STATUS:
        try:
            with open(STATUS, "w", encoding="utf-8") as f:
                f.write(s)
        except OSError:
            pass

def find_mic():
    """用 ffmpeg -list_devices 枚举 dshow 设备,挑一个音频输入设备。"""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        # 设备列表在 stderr
        lines = (r.stderr or "").splitlines()
        mics = []
        for line in lines:
            line = line.strip()
            # 格式如: [dshow @ ...]  "阵列麦克风 (AMD Audio Device)" (audio)
            if '(audio)' not in line:
                continue
            start = line.find('"')
            end = line.rfind('"')
            if start != -1 and end > start:
                mics.append(line[start + 1:end])
        return mics[0] if mics else None
    except Exception:
        return None


def main():
    mic = find_mic()
    if not mic:
        print("[ERROR] 没有找到麦克风设备。请确认麦克风已连接/启用。")
        sys.exit(1)

    print(f"== 麦克风: {mic}")
    input("== 按 Enter 开始录音(再按 Enter 停止)...")
    print("== 录音中...")
    set_status("recording")
    t0 = time.time()
    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error",
         "-f", "dshow", "-i", f"audio={mic}",
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", OUT],
        stdin=subprocess.PIPE,
    )
    try:
        input()  # 等第二次 Enter
        # 发送 'q' 让 ffmpeg 优雅收尾并写入完整的 wav 头
        proc.communicate(input=b"q", timeout=10)
    except (KeyboardInterrupt, subprocess.TimeoutExpired):
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    dur = time.time() - t0
    set_status("ready")
    if os.path.exists(OUT) and os.path.getsize(OUT) > 1000:
        print(f"== 录音完成: {OUT} ({dur:.1f}s, {os.path.getsize(OUT)//1024} KB)")
    else:
        print("[ERROR] 录音太短或失败,文件未生成。")
        sys.exit(1)


if __name__ == "__main__":
    main()
