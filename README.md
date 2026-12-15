# GalWithoutLimit

读取 Galgame 文件夹中的剧本和素材目录，提取可追溯的续写设定，再用项目内的 ainovel-cli 写小说。导入侧使用 Python 和 DeepSeek V4.1 Flash。写作侧由原版 Go 引擎执行 Architect 规划、Writer 写作和 Editor 评审，通过它自己的检查点续跑。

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

联网试玩页可勾选「允许生成短分支」。遇到合适的抉择，CoT 会为玩家提供 2–3 个选项。各选项播放自己的台词和动作，再汇回原主线。可返回抉择点改选，也可用 `python3 gal.py script runs/my-novel --branches` 为已写完的章节单独生成带分支的版本。分支版保存为 `gal/01.branches.json`，沿用四元组，并以顶层 `choices` 保存选项文字和跳转目标。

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

## 浏览器试玩

```sh
python3 server.py
```

打开 http://127.0.0.1:4173。没有密钥时可以体验《雨夜末班车》的三个离线分支。配置密钥后，页面把测试故事和本次玩家指令写入该轮的 `brief.md`，用本地 ainovel-cli 生成。页面展示首个已提交的章节及可用的评审记录，完整稿件在该轮的 `runs/play-…/output/novel` 里。页面继续使用测试故事的两张插画。导入自定义游戏后，先通过上面的命令行读取新生成的 Markdown。

<details>
<summary>测试插画与 ImageGen 提示词</summary>

两张测试插画由内置 ImageGen 生成。

- [候车室](public/assets/waiting-room.jpg) — Use case: illustration-story. Original wide cinematic 16:9 anime visual novel background plate, empty old coastal railway station waiting room at night during heavy rain, muted deep blue-teal shadows and warm amber lamps, large foggy windows on right with rail tracks outside, ticket counter and a large analog clock at left, wooden benches and a cream envelope resting on one bench. Fine hand-painted textures, beautiful melancholic lighting, subdued editorial color grade. No people, no logos, no interface or lettering. Background illustration for an original visual novel.
- [站台](public/assets/platform.jpg) — Use case: illustration-story. Original wide cinematic anime visual novel background, empty covered platform of a small coastal railway station at night in pouring rain, viewed from near the platform edge. The tracks run into the fog, a row of warm analog platform lamps, puddles reflecting amber, a low concrete sea wall beyond the tracks. Atmospheric hand-painted film still, dark muted teal blue and amber palette, quiet melancholic realism. No people, logos, lettering or interface. Full-bleed landscape 16:9.

</details>

## 验证

```sh
python3 -m unittest discover -s test
(cd vendor/ainovel && go test ./...)
```

Python 测试覆盖离线预览、来源校验、本地文件导入与真实 ainovel-cli 进程读取 Markdown 后发起请求。模型响应测试使用本地模拟 API。

## 创作者工作台

启动本地网页后，可以离线试玩「同一个愿望，两种结局」的两份原创预制样片。加载样片会把对应结局快照和剧本填入工作台。自己的作品可以填写「结局快照」，也可从命令行导入后的 Markdown 里截取本路线片段，通过文本文件按钮载入。请在开始生成前填写已发生事件、人物知情范围和未解线索。仅当前快照内容会随玩家指令送给写作引擎。启用快照后，自定义作品可以在审稿台绑定 JPEG、PNG 或 WebP 背景，未绑定的场景使用纯色，原有内置故事仍使用两张演示插画。

生成完成后可以逐句编辑、锁定台词，或选择最多八句做局部重写。联网的「核对原作依据」会列出模型发现的疑点及可在快照和现稿中找到的引文，供编剧复核。快照、编辑到的稿件和任务编号保存在当前浏览器。网页生成失败后，可通过「继续上次任务」恢复有检查点的写作，已有终稿时直接重试剧本转换。服务器保留每次任务的快照与日志，生成结束显示耗时，以及写作引擎和文本接口实际报告的 token 用量。

「下载网页试玩包」导出当前稿件和用到的背景。解压后双击 `index.html`，也可以将目录部署到静态网站。试玩包不需要 Python 服务或模型密钥。未匹配背景的场景用纯色显示，并在导出说明中列出。

### 给 Unity 等播放器的数据接口

试玩包内的 `story.json` 使用 UTF-8，根对象有 `schemaVersion: 1`、`scene` 和 `assets`。播放器从 `scene.start` 开始，按 ID 读取 `scene.nodes` 中的四元组。普通节点跳到第四项，`null` 表示结束。有 `scene.choices[nodeId]` 时显示其中的 `label` 并跳到选项的 `target`。 `assets` 将节点的场景字段映射为相对试玩包根目录的背景路径。路径缺失时可显示默认背景。这个协议供后续 Unity Demo 复用。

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

使用其他文本 Agent 时，将 `frames.jsonl` 和 `skills/gal-reader/SKILL.md` 交给它，将返回的 JSON 对象或分批对象数组保存为 `agent-response.json`。执行 `python gal.py read-observation runs/采集目录名 --response runs/采集目录名/agent-response.json` 校验来源并更新回看页与剧情记忆。可在网页「结局快照」中用「载入当前路线的文本摘录」打开核对过的 `memory.md`。

## 换电脑继续开发

在另一台电脑的 Codex 中打开克隆后的 `GalWithoutLimit` 目录，把下面这段交给 Codex。也可以直接说「请按 README 的换电脑继续开发一节接手」。

> 接手 GalWithoutLimit。先确认当前目录是 `ChihayaNiko/GalWithoutLimit` 的 Git 克隆，核对本地改动和远端分支，再阅读 README。项目目标是为有原创或授权作品的独立 Galgame 团队制作「通关后互动番外」。输入指定路线的结局、人设和玩家愿望，生成一篇编剧可审、可改、可交付的短篇。借鉴了 NovelForge 的分阶段生产和局部选项汇回主线的设计，本项目的重点是结局一致性和创作者审稿。
>
> 现有架构是 Python 本地服务和命令行、内置 Go 写作引擎 `ainovel-cli`、原生 JavaScript 网页。已有结局快照、双结局原创样片、逐句编辑和锁定、局部重写、引用核查、生成失败恢复、短分支以及带背景图片的静态网页 ZIP 导出。先运行 `python3 -m unittest discover -s test`，再启动 `python3 server.py`，打开它打印的本地地址。选「同一个愿望，两种结局」验证试玩、改稿和导出。离线样片无需密钥。联网生成需要本机配置 `.env` 并编译 Go 写作引擎，安装步骤见上文。
>
> 下一步做一个最小 Unity 播放 Demo。先检查这台电脑是否已装 Unity，再用网页导出的 ZIP 作为真实输入。以包内 UTF-8 的 `story.json`（`schemaVersion: 1`）作为跨引擎协议，读取 `scene.start`、`scene.nodes`、可选的 `scene.choices` 和 `assets`。实现显示说话人和台词、背景切换、下一句、选项跳转和结束状态。用一个带短分支的剧本验收两条路径都能播放并正确汇合。双结局样片可以用来验证加载两个不同作品数据。在 Unity Demo 中沿用网页生成和导出的结果，保持 JSON 协议兼容。若本机缺少 Unity，可以先验证解析和跳转逻辑，并明确编辑器内试玩尚未验证。
>
> 本机的 `.env`、编译产物、`runs/` 和浏览器草稿各自独立。只提交项目代码、合规示例素材和必要的测试。用于公开演示的内容采用原创或明确授权的素材。此前已通过自动测试和 Chrome 离线试玩，真实 DeepSeek 生成质量仍需用授权作品验证。
