# voice_mcp_server.py — 语音转写 MCP 服务器(接入 Claude Code 当前会话)
#
# 让 Claude 在当前对话里直接调用语音转写:
#   - 启动时拉起 funasr_server(常驻转写服务)
#   - 提供工具: voice_push_talk(按住 F8 说话→松开→FunASR 识别→返回文本)
#
# 用纯 stdlib 实现 MCP stdio 协议(JSON-RPC over stdin/stdout),
# 无需额外 SDK。
#
# v2 变更(2026-08-06):
#   - 录音不再依赖 record.py 的 stdin 回车控制(MCP 子进程 stdin 是管道,
#     立即 EOF 导致录音 0 秒), 改为 voice_input.record_to_file
#     进程内直接拉起 ffmpeg + 轮询按键控制
#   - F8 检测用 GetAsyncKeyState 轮询(不依赖全局钩子), 配合共享 KeyWatcher

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import funasr_server
import voice_input
from voice_input import KeyWatcher, VK_ESC, VK_F8

REC_DIR = os.path.join(os.environ.get("TEMP", "/tmp"), "voice_mcp")
os.makedirs(REC_DIR, exist_ok=True)

# ── MCP 工具定义 ─────────────────────────────────────────
TOOLS = [
    {
        "name": "voice_push_talk",
        "description": (
            "按住说话(Push-to-Talk)录音并转写成文字(中文, 阿里 FunASR)。"
            "调用后等待你按住 F8 开始录音, 松开 F8 立即停止并转写; 按 Esc 取消。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeout_s": {
                    "type": "number",
                    "description": "等待按键/录音完成的超时(秒), 默认 120",
                    "default": 120,
                },
            },
        },
    },
    {
        "name": "voice_speak",
        "description": (
            "文字转语音(TTS)朗读中文文本, 让 Claude 开口说话。"
            "用于语音对话场景: 识别到用户语音后, 用语音回复。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "要朗读的文本(会去掉 markdown 符号)",
                },
                "voice": {
                    "type": "string",
                    "description": "音色, 默认 zh-CN-YunxiNeural (男声阳光)",
                    "default": "zh-CN-YunxiNeural",
                },
            },
            "required": ["text"],
        },
    },
]


def log(msg: str):
    sys.stderr.write(f"[voice-mcp] {msg}\n")
    sys.stderr.flush()


def record_push_talk(timeout_s: float = 120):
    """按住 F8 说话、松开结束(Push-to-Talk)。返回 (ok, path, msg)。"""
    rec = os.path.join(REC_DIR, f"rec_{int(time.time() * 1000)}.wav")
    watcher = KeyWatcher(watch_keys=(VK_F8, VK_ESC))
    # start_key 模式下: 等待按下 F8 开始, 松手即停(Esc 取消)
    return voice_input.record_to_file(rec, duration_s=120, watcher=watcher,
                                      start_key=VK_F8, wait_timeout=timeout_s)


# ── MCP stdio 协议 ───────────────────────────────────────
def respond(req_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}) + "\n")
    sys.stdout.flush()


def respond_error(req_id, code, message):
    sys.stdout.write(json.dumps({
        "jsonrpc": "2.0", "id": req_id,
        "error": {"code": code, "message": message},
    }) + "\n")
    sys.stdout.flush()


def handle_call(tool_name, arguments):
    arguments = arguments or {}
    timeout_s = float(arguments.get("timeout_s", 120))
    try:
        # 确保 FunASR 服务在跑
        ok, msg = funasr_server.ensure_server(wait=240)
        if not ok:
            return {"isError": True, "content": [{"type": "text", "text": f"FunASR 服务不可用: {msg}"}]}

        if tool_name == "voice_push_talk":
            log("按住 F8 说话(松开结束, Esc 取消)…")
            ok, rec, info = record_push_talk(timeout_s)
        elif tool_name == "voice_speak":
            import voice_tts
            text = str(arguments.get("text", "")).strip()
            if not text:
                return {"isError": True, "content": [{"type": "text", "text": "文本为空"}]}
            voice = str(arguments.get("voice", voice_tts.DEFAULT_VOICE))
            log(f"朗读: {text[:30]}{'…' if len(text) > 30 else ''}")
            path = voice_tts.speak(text, voice=voice)
            if not path:
                return {"isError": True, "content": [{"type": "text", "text": "TTS 合成失败"}]}
            return {"content": [{"type": "text", "text": f"已朗读: {text}"}]}
        else:
            return {"isError": True, "content": [{"type": "text", "text": f"未知工具: {tool_name}"}]}

        if not ok:
            return {"isError": True, "content": [{"type": "text", "text": f"录音失败: {info}"}]}
        # 转写
        r = funasr_server.transcribe(rec)
        text = (r.get("text") or "").strip()
        try:
            os.remove(rec)
        except OSError:
            pass
        if not text:
            return {"isError": True, "content": [{"type": "text", "text": "没识别到内容"}]}
        return {"content": [{"type": "text", "text": text}]}
    except Exception as e:
        return {"isError": True, "content": [{"type": "text", "text": f"语音转写出错: {e}"}]}


def main():
    log(f"voice-mcp 启动 pid={os.getpid()}")
    # 预热 FunASR 服务(后台)
    threading.Thread(target=lambda: funasr_server.ensure_server(wait=240), daemon=True).start()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        if method == "initialize":
            respond(req_id, {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "voice-mcp", "version": "2.0.0"},
            })
        elif method == "tools/list":
            respond(req_id, {"tools": TOOLS})
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name", "")
            args = params.get("arguments", {}) or {}
            result = handle_call(name, args)
            respond(req_id, result)
        elif method == "notifications/initialized":
            continue  # 无需响应
        elif method == "ping":
            respond(req_id, {})
        else:
            respond(req_id, {})


if __name__ == "__main__":
    main()
