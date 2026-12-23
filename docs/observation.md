# Windows 窗口采集与文本理解

在游戏窗口打开且未最小化时，在项目根目录用 PowerShell 运行。以下以《千恋＊万花》的进程名为例，其他游戏请替换进程名。需要 Windows PowerShell 5.1 和对应语言的 Windows OCR。

```powershell
$game = Get-Process -Name SenrenBanka
python gal.py observe $game.Id --seconds 30
```

采集期间正常游玩。每次运行会在 `runs/observe-*` 中保存窗口截图、带时间和截图名的 `frames.jsonl` 及整理后的 `transcript.txt`。OCR 文字或画面大幅变化时保存新帧。截图含界面和人物，OCR 可能误读或漏行。

配置 `DEEPSEEK_API_KEY` 后，追加 `--analyze` 可在采集完成后启动文本理解 Agent。也可运行 `python gal.py read-observation runs/采集目录名` 重新分析。该步骤将 OCR 文字、时间戳、帧文件名和上一批摘要发送给 DeepSeek，图片保存在本地。`reading.json` 包含摘要、事件及来源帧。菜单、未知内容和剧情分别标注，使用前可对照原图核实。

已登录 Codex CLI 的用户可以在 PowerShell 中执行 `python gal.py observe $game.Id --seconds 30 --analyze --reader codex`。已有采集可用 `python gal.py read-observation runs/采集目录名 --reader codex` 重放。该选项会把 OCR 文本、帧标识、时间、画面变化标记和上一批摘要发送至 Codex，截图仅保存在本地。它仅用于文本理解，联网续写仍需配置 DeepSeek。

《千恋＊万花》额外识别窗口下方的对白区。采集后打开同目录的 `review.html`，点击截图或来源文件名检查原图。`timeline.json` 保存本地去重结果。未启用模型时，`memory.md` 包含候选摘录，姓名牌缺字及菜单留在回看页。

使用其他文本 Agent 时，将 `frames.jsonl` 和 `skills/gal-reader/SKILL.md` 交给它，将返回的 JSON 对象或分批对象数组保存为 `agent-response.json`。执行 `python gal.py read-observation runs/采集目录名 --response runs/采集目录名/agent-response.json` 校验来源并更新回看页与剧情记忆。
