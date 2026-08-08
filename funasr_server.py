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
# 默认 seaco: 纯中文最强 + 热词硬解码; 英文场景显式设 VOICE_ENGINE=whisper
ENGINE = os.environ.get("VOICE_ENGINE", "seaco")


def _t2s(text: str) -> str:
    """繁体转简体(LCMapStringW, 零依赖, 失败时原样返回)。"""
    if not text:
        return text
    try:
        import ctypes
        n = ctypes.windll.kernel32.LCMapStringW(
            0x0804, 0x02000000, text, -1, None, 0)
        if not n:
            return text
        buf = ctypes.create_unicode_buffer(n)
        ctypes.windll.kernel32.LCMapStringW(
            0x0804, 0x02000000, text, -1, buf, n)
        return buf.value
    except Exception:
        return text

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
        # whisper 热词: hotwords 参数会转成 initial_prompt 提示词引导解码
        # (文件为 UTF-8, 每行 "词 权重", 只需词部分)
        _hotwords = []
        if os.path.exists(HOTWORD_FILE):
            try:
                for line in open(HOTWORD_FILE, encoding="gbk"):
                    word = line.strip().split()[0] if line.strip() else ""
                    if word:
                        _hotwords.append(word)
            except Exception:
                pass
        if _hotwords:
            _model.hotwords = _hotwords
            print(f"[funasr_server] whisper 热词已加载: {len(_hotwords)} 个", flush=True)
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
            # 返回引擎信息, 便于客户端校验引擎是否匹配
            self._send(200, {
                "status": "ok",
                "engine": ENGINE,
                "model_loaded": _model is not None,
            })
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
                # hotwords: 引导解码, 提升中文口语/生僻词识别 (faster-whisper 需字符串)
                hotwords = getattr(model, "hotwords", None)
                hw_str = ", ".join(hotwords) if hotwords else None
                segments, info = model.transcribe(
                    audio, language=None, vad_filter=True,
                    hotwords=hw_str, initial_prompt=hw_str,
                )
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
                "text": _t2s(text),  # 繁体→简体(whisper 中文输出可能为繁体)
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
    引擎由环境变量 VOICE_ENGINE 决定;子进程继承它,保证各入口统一引擎。
    """
    # 引擎校验: 已在跑的实例引擎不匹配时, 杀掉由新实例接管
    if server_alive(port):
        try:
            req = urllib.request.urlopen(
                f"http://127.0.0.1:{port}/health", timeout=1.5)
            running_engine = (json.loads(req.read() or b"{}") or {}).get("engine")
        except Exception:
            running_engine = None
        if running_engine == os.environ.get("VOICE_ENGINE", "seaco"):
            # 防止双开: 确认端口只有一个监听者, 否则清理后重启
            if _count_listeners(port) <= 1:
                return True, "already running"
            _kill_stale(port)
        else:
            # 引擎不匹配(如想用 seaco 却在跑 whisper): 杀掉重启
            print(f"[ensure_server] 引擎不匹配: 在跑 {running_engine}, 需要 {os.environ.get('VOICE_ENGINE', 'whisper')}, 重启", flush=True)
            _kill_stale(port)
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


def _count_listeners(port: int) -> int:
    """统计指定端口上的 LISTENING 进程数。"""
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            timeout=10, errors="replace",
        ).stdout
        return sum(1 for ln in out.splitlines()
                   if "LISTENING" in ln and f":{port}" in ln)
    except Exception:
        return 1


def _kill_stale(port: int):
    """杀掉占用端口的残留进程(双开清理)。"""
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            timeout=10, errors="replace",
        ).stdout
        pids = {ln.split()[-1] for ln in out.splitlines()
                if "LISTENING" in ln and f":{port}" in ln and ln.split()[-1].isdigit()}
        for pid in pids:
            pid_self = os.getpid()
            if pid == str(pid_self):
                continue
            try:
                subprocess.run(["taskkill", "/F", "/PID", pid],
                               capture_output=True, timeout=10)
            except Exception:
                pass
    except Exception:
        pass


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
