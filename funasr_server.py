# funasr_server.py — FunASR 常驻转写服务(本地 HTTP)
#
# 解决每次调 voice_transcribe.py 都要重新加载模型(40-50s)的问题:
# 模型只加载一次常驻内存,之后每次转写秒级完成。
#
# 用法:
#   python funasr_server.py [--port 8765]    # 启动服务
#
# 接口: POST /transcribe, JSON {"audio": "<文件路径>"} → {"text": "...", ...}
#       GET  /health → {"status": "ok"}
#
# voice_chat 通过 funasr_client 函数调用,服务未启动时自动拉起并等待就绪。

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
# VideoNote-MCP 目录可配置: 环境变量 VIDEONOTE_DIR 优先, 默认 ~/apps/VideoNote-MCP
VN = os.environ.get("VIDEONOTE_DIR", os.path.expanduser("~/apps/VideoNote-MCP"))
sys.path.insert(0, VN)
os.environ.setdefault(
    "VIDEONOTE_CONFIG_DIR",
    os.path.normpath(os.path.join(VN, "data", "config")),
)

_model = None  # 全局单例: FunASR pipeline (VAD + ASR + 标点)

# ── 引擎选择 ───────────────────────────────────────────
# whisper:  faster-whisper-medium (GPU优先, 多语言, 中英混说/英文最强)  ← 默认
# seaco:    SEACO Paraformer Large (纯中文最强 + 热词)
# sensevoice: SenseVoiceSmall (多语言, 需先下载 ~900MB)
# 用环境变量 VOICE_ENGINE 切换:  VOICE_ENGINE=seaco python funasr_server.py
ENGINE = os.environ.get("VOICE_ENGINE", "whisper")

# SEACO 热词文件: 每行一个词(可带权重)。
# 注意: SEACO 的 generate_hotwords_list 用 codecs.open(r) 按系统默认编码(GBK)
# 读取热词文件, 因此文件必须保存为 GBK, 否则 UnicodeDecodeError。
SEACO_MODEL = "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
SENSEVOICE_MODEL = "iic/SenseVoiceSmall"
HOTWORD_FILE = os.path.join(HERE, "hotwords_gbk.txt")


def get_model():
    """按 ENGINE 加载模型(首次加载慢, 之后常驻)。"""
    global _model
    if _model is not None:
        return _model
    t0 = time.time()
    if ENGINE == "whisper":
        # faster-whisper: GPU 优先, medium 本地模型(多语言, 英文最强)
        from faster_whisper import WhisperModel
        import ctranslate2
        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        compute = "float16" if device == "cuda" else "int8"
        # 本地缓存目录: VIDEONOTE_DIR/models/whisper/... (默认)
        wh_dir = os.path.join(VN, "models", "whisper")
        snap = None
        if os.path.isdir(wh_dir):
            import glob
            for cand in glob.glob(os.path.join(wh_dir, "models--Systran--faster-whisper-*", "snapshots", "*")):
                if os.path.exists(os.path.join(cand, "model.bin")):
                    snap = cand
                    break
        if not snap:
            raise RuntimeError("whisper 本地模型未找到, 请先下载到 " + wh_dir)
        _model = WhisperModel(snap, device=device, compute_type=compute)
        print(f"[funasr_server] whisper-medium({device}) 加载完成 ({time.time()-t0:.1f}s)", flush=True)
        return _model
    from funasr import AutoModel
    if ENGINE == "seaco":
        kwargs = dict(
            model=SEACO_MODEL,
            vad_model="fsmn-vad",
            punc_model="ct-punc",
            device="cpu",
            disable_update=True,
            batch_size_s=300,
        )
        if os.path.exists(HOTWORD_FILE):
            kwargs["hotword"] = HOTWORD_FILE  # 热词文件: 每行一个词(可带权重)
        _model = AutoModel(**kwargs)
        print(f"[funasr_server] SEACO 模型加载完成 ({time.time()-t0:.1f}s)", flush=True)
    else:
        # SenseVoiceSmall: 多语言, 自带 VAD/标点, 无需额外 punc 模型
        _model = AutoModel(
            model=SENSEVOICE_MODEL,
            device="cpu",
            disable_update=True,
        )
        print(f"[funasr_server] SenseVoice 模型加载完成 ({time.time()-t0:.1f}s)", flush=True)
    return _model


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 静默访问日志

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send(200, {"status": "ok", "model_loaded": _model is not None})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/transcribe"):
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            audio = req.get("audio", "")
            if not audio or not os.path.exists(audio):
                self._send(400, {"error": f"音频文件不存在: {audio}"})
                return
            t0 = time.time()
            # 先统一转成 16kHz mono wav, 避免 FunASR 内部 ffmpeg 解码的
            # GBK 编码 bug(Windows 中文环境, mp3/flac 等非 wav 会崩)
            audio = _to_16k_wav(audio)
            engine = ENGINE
            if ENGINE == "whisper":
                model = get_model()
                segments, info = model.transcribe(audio, language=None, vad_filter=True)
                text = "".join(s.text.strip() + (" " if s.text.strip() else "") for s in segments).strip()
                lang = info.language
            elif ENGINE == "seaco":
                results = get_model().generate(input=audio, batch_size_s=300)
                text = (results[0].get("text") or "").strip() if results else ""
                lang = "zh"
            else:
                # SenseVoice: 语言自动识别, 去掉特殊 token (<|zh|> 等)
                results = get_model().generate(
                    input=audio, language="auto", use_itn=True,
                    remove_special_token=True, batch_size_s=300,
                )
                text = (results[0].get("text") or "").strip() if results else ""
                lang = "zh"
            elapsed = time.time() - t0
            self._send(200, {
                "engine": engine,
                "language": lang,
                "text": text,
                "segments": 0,
                "transcribe_s": round(elapsed, 2),
            })
        except Exception as e:
            self._send(500, {"error": str(e)})


def _to_16k_wav(src: str) -> str:
    """用 ffmpeg 把任意音频转成 16kHz mono wav(返回新文件路径, 用完删除)。"""
    import tempfile
    import subprocess
    fd, dst = tempfile.mkstemp(suffix=".wav", prefix="vn_funasr_")
    os.close(fd)
    try:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", src, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", dst],
            capture_output=True, timeout=60,
        )
    except Exception:
        pass
    return dst if os.path.exists(dst) and os.path.getsize(dst) > 44 else src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    # 先绑端口, 再加载模型: 双开时后到的进程 bind 失败直接退出,
    # 避免两个进程抢同一端口、模型加载到错误进程。
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        print(f"[funasr_server] 端口 {args.port} 已被占用, 退出 (已有实例在跑)", flush=True)
        sys.exit(0)
    # 预热模型,避免首个请求等待
    get_model()
    print(f"[funasr_server] 就绪 http://127.0.0.1:{args.port}", flush=True)
    srv.serve_forever()


# ---- 客户端: 供 voice_chat.py 调用 ----

def server_alive(port=DEFAULT_PORT, timeout=1.0):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout)
        return True
    except Exception:
        return False


def ensure_server(port=DEFAULT_PORT, wait=180):
    """确保服务在跑;未启动则拉起并等待模型就绪。返回 (ok, msg)。

    funasr 装在 videonote venv 里,必须用该 venv 的 python 启动服务。
    """
    if server_alive(port):
        return True, "already running"
    vn_py = os.path.join(VN, ".venv", "Scripts", "python.exe")
    if not os.path.exists(vn_py):
        vn_py = sys.executable
    try:
        subprocess.Popen(
            [vn_py, os.path.join(HERE, "funasr_server.py"), "--port", str(port)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as e:
        return False, f"启动失败: {e}"
    # 等待就绪(首次要下载/加载模型,可能 1-3 分钟)
    t0 = time.time()
    while time.time() - t0 < wait:
        if server_alive(port):
            return True, f"started ({time.time()-t0:.0f}s)"
        time.sleep(2)
    return False, "等待超时"


def transcribe(audio: str, port=DEFAULT_PORT, timeout=120):
    """POST /transcribe。返回 dict 或抛异常。"""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/transcribe",
        data=json.dumps({"audio": audio}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


if __name__ == "__main__":
    main()
