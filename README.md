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

原版源码及许可证位于 [vendor/ainovel](vendor/ainovel)。上游提交、集成改动见 [来源记录](vendor/ainovel.UPSTREAM.md)。当前 Mac 已编译好 `bin/ainovel-cli`。换机器时从项目根目录运行：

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
