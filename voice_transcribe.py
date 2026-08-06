# voice_transcribe.py — 语音转写(阿里 FunASR Paraformer-zh 优先, 失败回退 faster-whisper)
# 用法: python voice_transcribe.py <音频文件> [输出JSON]
# 输出: {"engine": "...", "language": "...", "text": "...", ...}
#
# 引擎选择:
#   1. funasr(Paraformer-zh): 阿里达摩院中文模型, 本地免费, 中文识别远强于 whisper
#      (带 VAD + 自动标点)。需 funasr + torch。
#   2. faster-whisper: GPU 优先(有 CUDA), small 模型。fallback 方案。

import sys
import json
import time
import os

VN = os.environ.get("VIDEONOTE_DIR", os.path.expanduser("~/apps/VideoNote-MCP"))
sys.path.insert(0, VN)
# 真实绝对路径(expanduser 后再 join, 避免 ~ 残留导致配置读不到)
os.environ.setdefault(
    "VIDEONOTE_CONFIG_DIR",
    os.path.normpath(os.path.join(VN, "data", "config")),
)


def transcribe_funasr(audio: str):
    """阿里 FunASR SenseVoiceSmall: 多语言(中/英/粤/日/韩), 中文+英文混说效果最好。"""
    from funasr import AutoModel

    model = AutoModel(
        model="iic/SenseVoiceSmall",
        device="cpu",
        disable_update=True,
    )
    results = model.generate(
        input=audio, language="auto", use_itn=True,
        remove_special_token=True, batch_size_s=300,
    )
    text = (results[0].get("text") or "").strip() if results else ""
    return {
        "engine": "sensevoice-funasr",
        "language": "zh",
        "text": text,
        "device": "cpu",
    }


def transcribe_seaco(audio: str):
    """阿里 FunASR SEACO Paraformer Large: 纯中文最强 + 热词。"""
    from funasr import AutoModel

    HERE = os.path.dirname(os.path.abspath(__file__))
    model = AutoModel(
        model="iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
        vad_model="fsmn-vad",
        punc_model="ct-punc",
        device="cpu",
        disable_update=True,
        hotword=os.path.join(HERE, "hotwords_gbk.txt"),  # SEACO 用 GBK 读热词文件
    )
    results = model.generate(input=audio, batch_size_s=300)
    text = (results[0].get("text") or "").strip() if results else ""
    return {
        "engine": "seaco-funasr",
        "language": "zh",
        "text": text,
        "device": "cpu",
    }


def transcribe_whisper(audio: str):
    """faster-whisper: GPU 优先(CUDA), medium 模型(多语言, 中英混说/英文最强)。"""
    from app.transcriber.whisper_models import resolve_whisper_model
    from faster_whisper import WhisperModel

    import ctranslate2
    use_cuda = ctranslate2.get_cuda_device_count() > 0
    device = "cuda" if use_cuda else "cpu"
    compute = "float16" if use_cuda else "int8"
    # medium 本地缓存(英文/多语言效果最好); 无缓存时回退 small
    target = resolve_whisper_model("medium-local")
    model = WhisperModel(target, device=device, compute_type=compute)

    segments, info = model.transcribe(audio, language=None, vad_filter=True)
    text = "".join(s.text.strip() + (" " if s.text.strip() else "") for s in segments).strip()
    return {
        "engine": f"faster-whisper-medium({device})",
        "language": info.language,
        "text": text,
        "device": device,
    }


def main():
    audio = sys.argv[1] if len(sys.argv) > 1 else "rec.wav"
    out_json = sys.argv[2] if len(sys.argv) > 2 else None

    engine = os.environ.get("VOICE_ENGINE", "sensevoice")  # sensevoice | seaco | whisper

    t0 = time.time()
    if engine in ("funasr", "sensevoice"):
        try:
            result = transcribe_funasr(audio)
        except ImportError as e:
            # funasr 未安装 → 自动回退 whisper 并提示
            print(f"[提示] FunASR 不可用({e}), 回退 faster-whisper", file=sys.stderr)
            result = transcribe_whisper(audio)
        except Exception as e:
            print(f"[提示] FunASR 失败({e}), 回退 faster-whisper", file=sys.stderr)
            result = transcribe_whisper(audio)
    elif engine == "seaco":
        try:
            result = transcribe_seaco(audio)
        except Exception as e:
            print(f"[提示] SEACO 失败({e}), 回退 faster-whisper", file=sys.stderr)
            result = transcribe_whisper(audio)
    else:
        result = transcribe_whisper(audio)

    elapsed = time.time() - t0
    result["total_s"] = round(elapsed, 2)

    if out_json:
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
