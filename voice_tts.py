"""voice_tts.py — 文字转语音朗读模块 (edge-tts)

给 Claude Code 加上"开口说话"能力: 把回复文本合成为中文语音并播放。
用法:
    python voice_tts.py "你好"                  # 合成并播放
    python voice_tts.py "你好" --voice zh-CN-YunxiNeural
    python voice_tts.py "你好" --rate +10% --volume +0%

依赖: edge-tts (pip install edge-tts), 需联网(微软 TTS 服务)。
"""
import argparse
import asyncio
import os
import subprocess
import sys
import tempfile

# 默认音色: 男声 阳光活泼, 适合对话助手
DEFAULT_VOICE = "zh-CN-YunxiNeural"
# 语速/音量微调
DEFAULT_RATE = "+0%"
DEFAULT_VOLUME = "+0%"


def speak(text: str, voice: str = DEFAULT_VOICE,
          rate: str = DEFAULT_RATE, volume: str = DEFAULT_VOLUME,
          play: bool = True) -> str:
    """合成 text 为中文语音并播放。返回音频文件路径。

    text: 要朗读的文本
    voice: edge-tts 音色名 (见 README 或 --list-voices)
    rate: 语速, 如 "+10%" 加快, "-10%" 减慢
    volume: 音量, 如 "+0%" 默认
    play: 是否播放 (False 只合成不播放, 供测试)
    """
    # 去掉 markdown 符号, 只保留可朗读内容
    clean = _strip_markdown(text)
    if not clean:
        return ""
    tmp = os.path.join(tempfile.gettempdir(), f"claude_tts_{os.getpid()}.mp3")
    try:
        asyncio.run(_synthesize(clean, voice, rate, volume, tmp))
        if play:
            _play(tmp)
        return tmp
    except Exception as e:
        print(f"[voice_tts] 合成失败: {e}", file=sys.stderr)
        return ""


async def _synthesize(text: str, voice: str, rate: str, volume: str, out: str):
    import edge_tts
    communicate = edge_tts.Communicate(text, voice, rate=rate, volume=volume)
    await communicate.save(out)


def _play(path: str):
    """跨平台播放音频。"""
    if sys.platform == "win32":
        # Windows: 用系统播放器 (winsound 只支持 wav, mp3 用 powershell 播)
        subprocess.Popen(
            ["powershell", "-c",
             f"(New-Object Media.SoundPlayer).Stop(); "
             f"Add-Type -AssemblyName presentationCore; "
             f"$p = New-Object System.Windows.Media.MediaPlayer; "
             f"$p.Open('{path}'); $p.Play(); Start-Sleep -Seconds 1"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        subprocess.Popen(["afplay" if sys.platform == "darwin" else "aplay", path])


def _strip_markdown(text: str) -> str:
    """去掉 markdown 标记, 保留可读文本。"""
    import re
    # 代码块
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    # 行内代码
    text = re.sub(r"`([^`]*)`", r"\1", text)
    # 链接 [文字](url) → 文字
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    # 标题符号
    text = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
    # 加粗/斜体
    text = re.sub(r"\*\*([^*]*)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]*)\*", r"\1", text)
    # 列表符号
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    # 表格分隔线
    text = re.sub(r"^\s*\|[-:\s|]+\|\s*$", "", text, flags=re.MULTILINE)
    # 竖线
    text = text.replace("|", "，")
    # 空行合并
    text = re.sub(r"\n{2,}", "\n", text).strip()
    return text


def main():
    ap = argparse.ArgumentParser(description="edge-tts 中文语音朗读")
    ap.add_argument("text", help="要朗读的文本")
    ap.add_argument("--voice", default=DEFAULT_VOICE, help=f"音色 (默认 {DEFAULT_VOICE})")
    ap.add_argument("--rate", default=DEFAULT_RATE, help="语速, 如 +10% / -10%")
    ap.add_argument("--volume", default=DEFAULT_VOLUME, help="音量, 如 +10% / -10%")
    ap.add_argument("--no-play", action="store_true", help="只合成不播放 (输出文件路径)")
    ap.add_argument("--list-voices", action="store_true", help="列出可用中文音色")
    args = ap.parse_args()

    if args.list_voices:
        asyncio.run(_list_voices())
        return
    path = speak(args.text, args.voice, args.rate, args.volume, play=not args.no_play)
    if args.no_play:
        print(path)


async def _list_voices():
    import edge_tts
    voices = await edge_tts.list_voices()
    for v in voices:
        if v["Locale"].startswith("zh"):
            print(f'{v["ShortName"]:40s} {v["Gender"]:8s} {v["FriendlyName"]}')


if __name__ == "__main__":
    main()
