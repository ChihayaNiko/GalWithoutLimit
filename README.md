# GalWithoutLimit

**本地素材库**　[扫描游戏目录与标准 XP3，建立图片、音频和剧本关联](docs/media.md)。

**随身剧情**　[导出与打开无素材 .gwl 文件](docs/gwl.md)，支持游戏资料包免千问导入、私人存档跨设备续玩和剧情只读回放。参见[本地持久化架构与优化建议](docs/persistence.md)。

**网页游玩**　[配置 Agent 4–8，体验即时插曲和结局后日谈](docs/agent4-8.md)。插曲退出即结束，后日谈可从独立世界线继续。

**Galgame 续写**　运行 `python server.py`，打开 http://127.0.0.1:4173/ 。[添加本地游戏、建立知识库并续写](LOCAL_READING.md)。

本地阅读页支持[世界线存档、跨章检索与角色记忆](docs/worldlines.md)，可按实际选择推进剧情、核对结局关系并从历史记录分支。

读取 Galgame 文件夹中的剧本和素材目录，提取可追溯的续写设定，再用项目内的 ainovel-cli 写小说。导入侧使用 Python 和 DeepSeek V4.1 Flash。写作侧由原版 Go 引擎执行 Architect 规划、Writer 写作和 Editor 评审，通过它自己的检查点续跑。

已建立世界线后，可在「世界快照 · Agent 3」整理本线事实、历史关系和人物档案，下载 Markdown 或 JSON。详见 [Agent 3 使用与边界](docs/agent3.md)。

## 导入并续写

支持 Python 3.10+。在项目目录复制 `.env.example` 为 `.env`，填入 `DEEPSEEK_API_KEY`。导入和写作都使用模型 ID `deepseek-flash`。[DeepSeek API 文档](https://api-docs.deepseek.com/)

```sh
python3 gal.py scan "/路径/游戏/game"
python3 gal.py import "/路径/游戏/game" story.md
python3 gal.py write story.md runs/my-novel
```

- `scan` 列出可读文本、插画文件名和被跳过的打包文件，无需密钥。
- `import` 读取 Ren’Py 的 `.rpy`、KiriKiri 的 `.ks`，以及 Markdown、纯文本、JSON 等可读文件。输出包括人物性格和知情范围、关系与变化、剧情节点与分支、写作要求、未解线索及来源行号。可用 `--requirements style.md` 补充要求，或用 `--encoding gb18030` 指定旧游戏脚本编码。
- `write` 将 Markdown 原文通过 `--headless --prompt-file` 交给 ainovel-cli。章节和评审保存在 `runs/my-novel/output/novel`。用 `python3 gal.py resume runs/my-novel` 从断点继续。

导入 Agent 会把选定文件夹中的可读文本片段发送给 DeepSeek，插画只索引相对路径，准备素材时会列出 `.rpa`、`.rpyc`、`.xp3` 等待先行导出的文件。模型将人物分析标为推断或附上原文索引，建议检查导出的设定后再交给写作引擎。

## Agent Skills 与 Harness

实际调用的六个角色分别读取项目 `skills/` 内的职责说明。导入 Agent 提取有来源的原作事实，Architect 将设定整理成路线和章节计划，Writer 负责正文与修订，Editor 负责逻辑与文字评审，Arbiter 根据当前状态裁定规划、干预和僵局。CoT 在章节提交后将正文转换为 Galgame 台词。Go 侧的 Skill 附加到上游系统提示词，原有工具协议和章节调度仍由 ainovel-cli 执行。

```sh
python3 gal.py run "/路径/游戏/game" story.md runs/my-novel
```

`run` 先把导入结果保存成 Markdown，再启动原版写作引擎。写作失败时，可用已保存的 Markdown 单独启动写作，已有运行记录则通过 `resume` 继续。

- 导入层遇到网络故障、HTTP 408、429 或 5xx 时最多尝试三次，按指数退避，并参考服务端提供的短 `Retry-After`。鉴权、余额和输出校验错误直接返回。
- ainovel-cli 内部的 DeepSeek 调用连续出现三次可重试故障后，熔断 30 秒。冷却结束后只放行一次探测，成功后恢复。该保护覆盖直接调用和流式调用，按引擎进程计数。
- Python 服务同一进程只运行一个续写任务。连续三次子进程失败、无已提交章节或超时会开启 30 秒的任务熔断。Harness 保留上游检查点，任务级失败由用户通过 `resume` 继续。网页任务最多运行 15 分钟。

## Galgame 剧本

Writer 用明确角色归属的对白推进场景，章节提交后 CoT 将其转换成四元组。生成的剧本存放在对应作品的 `gal/01.json` 等文件里。节点 ID 是映射的键，四元组依次为场景名或素材 ID、角色、台词、下一节点 ID。默认播放单一路径，`null` 表示结束。

```json
{"title":"候车室","start":"n1","nodes":{"n1":["waiting-room","许澄","你也是来等车的？","n2"],"n2":["waiting-room","旁白","雨敲着窗。",null]}}
```

`run`、`write` 和 `resume` 会为已提交的章节导出剧本。也可用 `python3 gal.py script runs/my-novel` 单独转换，章节及转换配置相同时复用原导出。网页从首章的 `start` 开始播放，按节点链接翻页，并匹配测试故事的已有插画。

使用 `python3 gal.py script runs/my-novel --branches` 为已写完的章节单独生成带分支的版本。分支版保存为 `gal/01.branches.json`，沿用四元组，并以顶层 `choices` 保存选项文字和跳转目标。

## 本地源码和编译

原版源码及许可证位于 [vendor/ainovel](vendor/ainovel)。上游提交、集成改动见 [来源记录](vendor/ainovel.UPSTREAM.md)。Windows 下在项目根目录使用 PowerShell 编译，需 Go 1.25.5 或更高版本。

```powershell
go -C vendor/ainovel build -o ../../bin/ainovel-cli.exe ./cmd/ainovel-cli
.\bin\ainovel-cli.exe --version
```

macOS 和 Linux 使用以下命令。

```sh
mkdir -p bin
(cd vendor/ainovel && go build -o ../../bin/ainovel-cli ./cmd/ainovel-cli)
bin/ainovel-cli --version
```

## 本地游戏续写

网页选择游戏 EXE 或目录后，自动扫描标准 XP3 中的可读剧本，支持 zlib 压缩和分段。《千恋万花》已适配一个特定版本的中文剧本与补丁。范围及限制见 [本地读取说明](LOCAL_READING.md)。此功能属于网页游戏库，独立于上面的小说导入命令。

先按 [部署说明](LOCAL_READING.md) 安装运行环境，启动 `python server.py`。在首页添加游戏 EXE 或剧本目录，选择场景和进度，分析人物并核对摘要，再输入你的剧情愿望。原有 /reading 链接仍可用。后台识别、向量化和知识提取不调用 DeepSeek。

## 验证

[多 Agent 离线评测与回放](eval/README.md) 使用原创中日文案例，运行 `python -m eval.cli` 可生成本地报告。

```sh
python3 -m unittest discover -s test
(cd vendor/ainovel && go test ./...)
```

Python 测试覆盖离线预览、来源校验、本地文件导入与真实 ainovel-cli 进程读取 Markdown 后发起请求。模型响应测试使用本地模拟 API。

## Windows 窗口采集与文本理解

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

## 换电脑继续开发

复制源码后按 [部署说明](LOCAL_READING.md) 配置环境。在本机重新登记游戏。模型、runs、浏览器存档和 .env 不随源码分发。
