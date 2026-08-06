# voice_command.py — 全局语音指令注入器
#
# 目标: 在当前 Claude Code 对话窗口里直接语音下指令。
#
# 用法: 按 F8 开始说话(悬浮窗红点), 再按 F8(或 Enter) 停止;
#       FunASR 识别 → 剪贴板 → 模拟 Ctrl+V 粘贴到当前聚焦的
#       Claude Code 输入框 → 自动回车发送。
#
# 可选按 Esc 取消本次录音。
#
# v2 (2026-08-06): 复用 voice_input 的轮询按键 + 进程内 ffmpeg 录音,
# 不再依赖 record.py 的 stdin 控制(pynput 钩子在部分环境收不到按键,
# 改用 GetAsyncKeyState 轮询, 录音中的 Esc 取消由录音线程处理)。

import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Windows 控制台 GBK → 强制 UTF-8 输出(emoji 会炸 GBK)
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import pyperclip
from pynput import keyboard

import funasr_server
import voice_input
from voice_input import KeyWatcher, VK_ESC, VK_F8

REC_DIR = os.path.join(tempfile.gettempdir(), "voice_cmd")  # 每次录音独立子目录
STATE_FILE = os.path.join(HERE, ".status")  # 复用悬浮窗状态文件

_kbd = keyboard.Controller()  # 仅用于键盘注入(发送文本), 不用于按键检测
_recording_active = False     # 保护: 同一时刻只有一段录音


def set_status(s: str):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            f.write(s)
    except OSError:
        pass


def send_to_claude_code(text: str):
    """把识别文本粘贴到当前聚焦的 Claude Code 输入框并回车发送。"""
    old = pyperclip.paste()
    pyperclip.copy(text)
    time.sleep(0.15)
    with _kbd.pressed(keyboard.Key.ctrl):
        _kbd.press("v")
        _kbd.release("v")
    time.sleep(0.1)
    _kbd.press(keyboard.Key.enter)
    _kbd.release(keyboard.Key.enter)
    time.sleep(0.2)
    pyperclip.copy(old)


def handle_f8():
    """按住 F8 说话、松开结束(Push-to-Talk)。

    v3 修复(2026-08-06): 旧版 watcher 模式会新建 KeyWatcher, 把"仍按着的
    F8"误判为第二次按下 → 没松手就停止录音。改用 record_to_file 的
    start_key 模式: 按下即录、松手即停(Esc 取消)。
    """
    global _recording_active
    if _recording_active:
        return
    _recording_active = True
    os.makedirs(REC_DIR, exist_ok=True)
    rec = os.path.join(REC_DIR, f"rec_{int(time.time() * 1000)}.wav")
    try:
        print("[语音指令] 按住 F8 说话,松开结束 (Esc 取消)", flush=True)
        set_status("recording")
        ok, audio, info = voice_input.record_to_file(
            rec, duration_s=120, start_key=VK_F8,
            wait_timeout=120, hold_to_stop=True)
        if not ok:
            print(f"[语音指令] 录音失败: {info}", flush=True)
            return
        set_status("processing")
        try:
            ok2, msg = funasr_server.ensure_server()
            if not ok2:
                print(f"[语音指令] 转写服务不可用: {msg}", flush=True)
                return
            r = funasr_server.transcribe(audio)
            text = (r.get("text") or "").strip()
            if not text:
                print("[语音指令] 没识别到内容", flush=True)
                return
            print(f"[语音指令] 识别: {text}", flush=True)
            send_to_claude_code(text)
            print("[语音指令] 已发送 ✓", flush=True)
        except Exception as e:
            print(f"[语音指令] 出错: {e}", flush=True)
        finally:
            try:
                os.remove(audio)
            except OSError:
                pass
    finally:
        _recording_active = False
        set_status("ready")


def main():
    print("=" * 50)
    print("🎙 语音指令模式已启动 (Ctrl+C 退出)")
    print("   按住 F8 说话, 松开结束并发送")
    print("   Esc 取消本次录音")
    print("=" * 50, flush=True)
    set_status("ready")
    # 按键检测主循环: GetAsyncKeyState 轮询(不依赖全局钩子, 更可靠)
    watcher = KeyWatcher(watch_keys=(VK_F8, VK_ESC))
    while True:
        vk, ev = watcher.wait(timeout_s=30)
        if ev == "down" and vk == VK_F8:
            threading.Thread(target=handle_f8, daemon=True).start()
            time.sleep(0.8)  # 防连击重复触发


if __name__ == "__main__":
    main()
