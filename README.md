# voice-chat — 中文语音对话输入(按住说话, 松开发送)

Windows 本地语音输入管道:**按住 F8 说话 → 松开自动转写 → 发送到 Claude Code / 任意聚焦输入框**。
全程本地、免费、无网络依赖。

- 🎙 **转写引擎**:faster-whisper-medium(GPU)/ SEACO Paraformer Large / SenseVoiceSmall 可切换
- 🔒 **零隐私泄露**:录音、转写全部本地完成,不经过任何云服务
- ⚡ **常驻服务**:模型只加载一次,转写秒级完成

## 功能

| 特性 | 说明 |
|---|---|
| 按住说话 | 按住 F8 开始录音,松开立即停止并转写 |
| 多语言识别 | faster-whisper-medium(GPU 优先):中英混说/英文效果最好 |
| 中文热词 | SEACO 引擎支持热词表,优先识别你的常用词 |
| 引擎可切换 | `VOICE_ENGINE=whisper`(默认)/ `seaco` / `sensevoice` |
| 常驻服务 | 模型只加载一次,后续转写秒级完成 |

## 任务完成提示音 (Clawd on Desk 桌宠)

把「任务完成」提示音安装到 Clawd on Desk 桌宠,每次任务完成时播放:

```bash
# 1. 生成提示音 (普通中文男声, edge-tts)
python -c "import voice_tts; voice_tts.speak('任务完成', play=False)"  # 输出到 %TEMP%
# 复制生成的 mp3 到 assets/complete.mp3 (或放自定义音频)

# 2. 安装到 Clawd (复制音频 + 写入主题配置)
python install_complete_sound.py          # 默认音色
python install_complete_sound.py --custom # 自定义音频 assets/complete_custom.mp3

# 3. 重启 Clawd on Desk 生效
```

安装脚本会复制音频到 `{用户数据}/sound-overrides/clawd/complete.mp3` 并更新主题配置,
不修改 Clawd 安装目录。

## 快速开始

### 1. 安装依赖

```bash
# ffmpeg(Windows: choco install ffmpeg / scoop install ffmpeg / 官网下载)
ffmpeg -version

# Python 3.10+
# 建议用 venv:
python -m venv .venv
.venv\Scripts\activate

pip install funasr torch torchaudio soundfile modelscope
```

### 2. 配置

```bash
# (可选)VideoNote-MCP 依赖目录, 默认 ~/apps/VideoNote-MCP
set VIDEONOTE_DIR=C:\path\to\VideoNote-MCP
# (可选)切换引擎
set VOICE_ENGINE=whisper   # whisper(默认, 多语言+GPU) | seaco(纯中文+热词) | sensevoice(多语言)
```

### 3. 启动语音监听

```bash
python voice_command.py
```

```
==================================================
🎙 语音指令模式已启动 (Ctrl+C 退出)
   按住 F8 说话, 松开结束并发送
   Esc 取消本次录音
==================================================
```

按住 **F8** 说话 → 松开 → 识别结果自动粘贴到当前聚焦窗口并回车发送。

### 4. 单独转写(无监听)

```bash
python voice_transcribe.py audio.wav
python voice_transcribe.py audio.wav result.json
```

### 5. 常驻转写服务(HTTP)

```bash
python funasr_server.py --port 8765
# GET  http://127.0.0.1:8765/health
# POST http://127.0.0.1:8765/transcribe  {"audio": "path.wav"}
```

## 架构

```
voice-chat/
├── voice_command.py      # 主入口: 常驻 F8 监听, 按住说话→转写→粘贴发送
├── voice_mcp_server.py   # 备用入口: MCP 工具 voice_push_talk(Claude Code 调用式)
├── voice_input.py        # 共享核心: GetAsyncKeyState 按键轮询 + ffmpeg dshow 录音
├── funasr_server.py      # FunASR 常驻转写服务(HTTP :8765, 模型只加载一次)
├── voice_transcribe.py   # 转写 CLI(SenseVoice/SEACO 优先, 失败回退 faster-whisper)
├── record.py             # 旧版交互式录音(仅自测用)
├── hotwords_gbk.txt      # SEACO 热词表(必须 GBK 编码, 见下)
└── hotwords.txt          # 热词表(UTF-8 编辑版, 改完需转 GBK)
```

## 踩坑记录(重要!)

- **MCP 子进程 stdin 问题**:旧版用 `input()` 控制录音,但 MCP 子进程 stdin 是管道立即 EOF → 录音 0 秒。改用 `GetAsyncKeyState` 轮询。
- **按键检测**:用 `GetAsyncKeyState` 轮询而不是全局钩子——MCP 子进程环境里全局钩子收不到按键。
- **SEACO 热词 GBK 编码**:SEACO 的 `generate_hotwords_list` 用 `codecs.open(r)` 按系统默认编码读热词文件。Windows 中文系统是 GBK,UTF-8 热词文件会 `UnicodeDecodeError`。**热词文件必须保存为 GBK**。
- **FFmpeg 音频解码**:FunASR 内部用 ffmpeg 子进程解码 mp3,在中文 Windows 下会触发 GBK 解码 bug。本项目的 `funasr_server.py` 在转写前统一用 ffmpeg 转成 16kHz wav 绕过。
- **录音只录到按键瞬间**:录音循环里检测"松开"前有 0.4s settle 时间,避免 ffmpeg 启动瞬间误判。

## 常见问题

**Q: 按 F8 没反应?**
A: 确认监听进程在跑(看到启动横幅);确认 F8 没被其他软件占用(如录屏热键)。

**Q: 识别结果不准?**
A: 英文/中英混说用默认 whisper;纯中文场景切 SEACO(`set VOICE_ENGINE=seaco`),并在 `hotwords.txt` 加你的常用词后转 GBK。

**Q: 模型下载很慢?**
A: modelscope 首次下载约 900MB,之后走本地缓存,秒级启动。

## License

MIT
