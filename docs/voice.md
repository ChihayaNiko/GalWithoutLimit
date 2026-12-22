# 本地角色配音

按已确认的四模型方案实施。先验证已读范围、台词和角色绑定，再接入本地模型及缓存，最后验证网页切句、无模型回退和 GWL 隔离。只处理有权使用的语音。

## 安装与运行

建议用单独的 Python 3.12 虚拟环境，在仓库根目录执行以下命令。

```sh
python -m pip install -r requirements-voice.txt
python -m src.voice_setup
python -m src.voice_setup --check
```

安装完成后用同一个环境运行 `python server.py`。普通阅读环境无需变动。语音环境单独指定兼容 Gradio 的 Pillow 版本。Windows 可用 `py -3.12 -m venv runs/voice-venv` 创建环境，随后使用 `runs/voice-venv/Scripts/python.exe` 代替上述命令中的 python。macOS 和 Linux 可使用 `python3.12 -m venv runs/voice-venv` 以及 `runs/voice-venv/bin/python`。

Silero VAD 的 ONNX 权重随 Python 包安装。安装器从 GitHub 下载 sherpa-onnx SenseVoiceSmall INT8，从 ModelScope 下载 SpeechBrain ECAPA-TDNN 与 Qwen3-TTS-12Hz-0.6B-Base。默认写入 `runs/voice-models`，可用 `GWL_VOICE_DIR` 指定本地目录。权重下载约 2.8 GB，另需 Python 依赖、缓存空间。下载失败可重跑，支持 SHA-256 校验和断点续传。用 `--only sense`、`--only ecapa` 或 `--only qwen` 单独安装。实际推理不联网，默认使用 CUDA 或 CPU。Apple 芯片走 CPU，合成可能较慢。

## 配音与验证

1. 在素材管理中扫描游戏。需要可解析的语音调用和角色绑定。推荐单人、无配乐、有效长度 3 到 15 秒的 WAV、OGG 或 FLAC。
2. 在即时插曲或结局续写中打开 **本地演出素材 → 本地角色配音**，按新台词的语言选择中文或日语。每次退出关闭，不翻译文本。只读故事和旁白不合成。
3. 同角色同文本优先播放已读范围内的原录音，可能与汉化字幕的语言不同。新台词最多检查 40 个样本，保留前 5 个合格片段，按表情和语言优先选择，最多尝试两个。使用录音实际转写作为参考。当前支持脚本绑定的角色，无法自动拆分多人混音。
4. 合成后复查语言、台词、削波和声纹。文本相似度初值 0.70，声纹余弦相似度初值 0.35，可用 `GWL_VOICE_SIMILARITY` 调整声纹阈值。这是待校准的工程初值。失败时显示提示并继续文字游玩。
5. 可用 `python -m src.voice_setup --sample sample.wav` 针对获授权的录音执行完整自检。它会检测人声、转写、提取声纹、合成同语种测试句并打印校验结果。

每个游戏目录的 `voice-cache.sqlite3` 保存转写、声纹、通过校验的 WAV 和报告。TTS 提示只保存在进程内存，最多 12 条。缓存不随 GWL 或存档备份导出。关闭服务后可删除该库清理敏感数据。只使用可信模型，分发时请分别核对各权重和原声的许可。
