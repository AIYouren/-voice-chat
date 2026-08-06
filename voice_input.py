# voice_input.py — 共享按键检测与录音模块
#
# 供 voice_mcp_server.py / voice_command.py 复用:
#   - 按键检测: GetAsyncKeyState 轮询(不依赖全局钩子, 在 UIPI/钩子被禁的环境也可靠)
#   - 录音: 进程内直接拉起 ffmpeg dshow, 支持
#       a) 轮询按键控制开始/停止
#       b) 定时录音(录满 duration_s 自动停)
#     (旧 record.py 靠 stdin 回车控制, 在 MCP 子进程下 stdin 是管道立即 EOF, 不可用)

import os
import subprocess
import sys
import time

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
VK_ESC = 0x1B
VK_F8 = 0x77
VK_ENTER = 0x0D


def key_pressed(vk: int) -> bool:
    """GetAsyncKeyState 是否处于按下态(高位)。"""
    try:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


class KeyWatcher:
    """轮询按键检测: 返回 (vk, event, elapsed)。

    双击判定: 一次 down→up→down 的完整序列(间隔 < 0.6s)记为 'double'。
    事件流: ('down', vk) → ('up', vk) → ('double', vk)(第二次 down 即触发)
    """

    def __init__(self, watch_keys=(VK_F8, VK_ESC), poll=0.01):
        self.watch_keys = set(watch_keys)
        self.poll = poll
        self._down = {vk: False for vk in watch_keys}
        self._prev_down_time = {vk: 0.0 for vk in watch_keys}
        self._last_event = (None, None)

    def wait(self, timeout_s):
        """等待事件。返回 (vk, event) 或 (None, 'timeout')。"""
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            now = time.time()
            for vk in self.watch_keys:
                d = key_pressed(vk)
                if d and not self._down[vk]:
                    # down 事件
                    if now - self._prev_down_time[vk] < 0.6:
                        self._prev_down_time[vk] = 0.0
                        self._down[vk] = True
                        self._last_event = (vk, "double")
                        return self._last_event
                    self._prev_down_time[vk] = now
                    self._down[vk] = True
                    self._last_event = (vk, "down")
                    return self._last_event
                if not d and self._down[vk]:
                    self._down[vk] = False
                    self._last_event = (vk, "up")
                    return self._last_event
            time.sleep(self.poll)
        return (None, "timeout")


def find_mic():
    """用 ffmpeg -list_devices 枚举 dshow 设备, 挑一个音频输入设备。"""
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        lines = (r.stderr or "").splitlines()
        mics = []
        for line in lines:
            line = line.strip()
            if "(audio)" not in line:
                continue
            start = line.find('"')
            end = line.rfind('"')
            if start != -1 and end > start:
                mics.append(line[start + 1:end])
        return mics[0] if mics else None
    except Exception:
        return None


def _valid_wav_header(path, nbytes):
    """ffmpeg 异常退出时补写合法 wav 头, 保证转写可用。"""
    try:
        import struct
        with open(path, "r+b") as f:
            f.seek(0)
            data = f.read(44)
        # 已有 RIFF/WAVE 魔数则不动
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            return
        with open(path, "r+b") as f:
            f.write(b"RIFF")
            f.write(struct.pack("<I", 36 + nbytes))
            f.write(b"WAVEfmt ")
            f.write(struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16))
            f.write(b"data")
            f.write(struct.pack("<I", nbytes))
    except Exception:
        pass


def record_to_file(out_path, duration_s=None, watcher=None, status_cb=None,
                   start_key=None, wait_timeout=None, hold_to_stop=False):
    """进程内录制麦克风到 out_path (16kHz mono wav)。

    - duration_s 给定: 录满自动停; 若同时给 watcher, F8/Enter 可提前停止
    - watcher 给定(无 duration_s): 轮询按键, F8/Enter 停止, Esc 取消
    - start_key 给定: 先等待按下 start_key 才开始录音(按住说话模式);
      按下后等用户松手才开始录(避免把按下的瞬间当成"已松开"立刻停止),
      之后再次按下 start_key 即停止(Esc 取消)
    - hold_to_stop: 与 start_key 同用, 按下即录、**松开即停**(Push-to-Talk);
      用户已按住 start_key 时才有效(按着等录音循环检测松手)
    - wait_timeout: 等待 start_key 的超时(秒), 默认 120
    返回: (ok, path, msg)
    """
    mic = find_mic()
    if not mic:
        return False, None, "没有找到麦克风设备"
    if start_key is not None:
        if status_cb:
            status_cb("waiting")
        # 按住说话模式:
        #  - hold_to_stop: 若 start_key 已处于按下态(调用方刚检测到按下),
        #    跳过等待直接开始录(避免"等新按下事件"卡死 120 秒)
        #  - 否则等待新的 down 事件
        if not (hold_to_stop and key_pressed(start_key)):
            while True:
                vk, ev = watcher.wait(timeout_s=wait_timeout or 120)
                if ev == "timeout":
                    return False, None, "等待按键超时"
                if ev == "down" and vk == start_key:
                    break
                if vk == VK_ESC:
                    return False, None, "已取消"
        # 按下即开始录音(不再等松开——松手即停止, 见录音循环)
    if status_cb:
        status_cb("recording")
    # ffmpeg dshow: -t 定时上限(到点自停), stdin=PIPE 用于提前发 q 优雅收尾
    ffmpeg_args = ["ffmpeg", "-hide_banner", "-loglevel", "error",
                   "-f", "dshow", "-i", f"audio={mic}",
                   "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]
    if duration_s is not None:
        ffmpeg_args += ["-t", f"{duration_s:.1f}"]
    ffmpeg_args.append(out_path)
    proc = subprocess.Popen(
        ffmpeg_args,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    t0 = time.time()
    if start_key is not None and duration_s is not None:
        deadline = t0 + duration_s  # 仅作安全上限(按住模式下 duration_s 传给调用方时已是上限)
    else:
        deadline = (t0 + duration_s) if duration_s is not None else (t0 + 120)
    settle = 0.4  # 忽略启动后瞬间的按键残余(用户按下 F8 启动的余波)
    cancelled = False
    try:
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            if start_key is not None:
                # 按住说话: 按住期间录音, 松开即停; Esc 取消
                # (启动 settle 内不判松手——按下 F8 刚拉起 ffmpeg,
                #  立刻检测会误判"已松开"导致录到 0 秒)
                time.sleep(0.05)
                if time.time() - t0 < settle:
                    continue
                if hold_to_stop:
                    # Push-to-Talk: 松开即停
                    if not key_pressed(start_key):
                        break
                    if key_pressed(VK_ESC):
                        cancelled = True
                        break
                elif not key_pressed(start_key):
                    break
                if key_pressed(VK_ESC):
                    cancelled = True
                    break
            elif watcher is not None and time.time() - t0 > settle:
                step = max(0.05, min(0.2, deadline - time.time()))
                vk, ev = watcher.wait(timeout_s=step)
                if ev != "timeout":
                    if vk == VK_ESC:
                        cancelled = True
                        break
                    if vk in (VK_F8, VK_ENTER):
                        break  # F8/Enter: 提前停止
            else:
                time.sleep(0.05)
        if proc.poll() is None:
            try:
                proc.communicate(input=b"q", timeout=8)
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    if status_cb:
        status_cb("ready")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 44:
        n = os.path.getsize(out_path)
        _valid_wav_header(out_path, n - 44)
        if cancelled:
            return False, None, "已取消"
        return True, out_path, f"{n / 1024:.0f}KB {time.time() - t0:.1f}s"
    return False, None, "录音太短或失败"


if __name__ == "__main__":
    # 自测: python voice_input.py [秒数]
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
    out = os.path.join(os.environ.get("TEMP", "/tmp"), "vi_test.wav")
    ok, path, info = record_to_file(out, duration_s=dur)
    print(f"record: ok={ok} {info} -> {path}")
