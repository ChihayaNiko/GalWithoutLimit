# GalWithoutLimit

从读到的那句对白开始，试一条不同的剧情。GalWithoutLimit 在本机浏览器中运行，可以从剧本或 `.gwl` 资料包建立游戏库，根据已读剧情、人物记忆和玩家行动生成可逐句播放的场景。原游戏的剧本和存档保持不变。

| 想做什么 | 从哪里开始 | 进度如何保存 |
| --- | --- | --- |
| 试一次不同的选择 | 定位到已读场景，选 1–3 名已出场人物，点「从此处开场」 | 即时插曲暂存在服务内存中，退出后结束 |
| 从一个结局继续 | 点「选择结局」，核对路线、终幕和前情，再点「准备后日谈」 | 新建独立世界线，可继续游玩或从历史节点分支 |
| 换设备继续或回看 | 打开 [GWL 资料包、存档或回放](docs/gwl.md) | 按文件类型恢复资料、继续存档或只读播放 |

## 快速启动

推荐 Python 3.12。在仓库根目录创建虚拟环境。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell 改用以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

激活后安装轻量游玩依赖并启动服务。

```sh
python -m pip install -r requirements-play.txt
python server.py
```

打开 [本地首页](http://127.0.0.1:4173/)。已有 `.gwl` 文件可直接打开。导入资料包、查看资料和只读回放无需 API 密钥。没有资料包时，按[本地导入指南](LOCAL_READING.md)添加游戏目录，检查扫描结果并确认已读进度。支持读取标准 XP3 中的可读剧本，具体兼容性取决于游戏版本。

**生成新剧情**需要 DeepSeek。可在本机设置页填写会话密钥，或将 `.env.example` 复制为 `.env` 并填写 `DEEPSEEK_API_KEY`，重启服务后生效。端口可通过 `GAL_PORT` 修改。

**本地模型**按需安装。轻量环境不包含 Qwen、E5、图像和语音模型。需要从原作提取知识时，请先查看[安装条件与模型分工](LOCAL_READING.md)。向量索引尚未就绪时可用关键词检索。

## 一次行动如何生成剧情

假设两条路线都经过同一座车站，只有一条路线里玩家把车票交给了同伴。再次到达车站时，系统需要先查明这份存档走过哪条路线，再判断当前角色是否知道交票这件事。

1. **整理原作。** [知识提取](docs/agent1.md)将事件和变化关联到原文行号。[人物建档](docs/agent2.md)先记录局部观察，再结合多段证据与反例归纳人物特征。[世界快照](docs/agent3.md)按存档整理事实和关系。
2. **检索可见证据。** 根据[世界线](docs/worldlines.md)和阅读进度划定可见区间。长剧本先按页筛选，再融合 BM25 和多语言 E5 的排名，重排并去重。角色回忆还要检查个人权限。
3. **生成与审校。** 裁判判断玩家行动，导演规划事件，各角色并行推演，写作步骤合成对白和选项。审校可要求一次修订或重排。演出导演安排表情、停顿和场景，校验通过后才提交本轮。详见[网页游玩与 Agent 4–8](docs/agent4-8.md)。

网页通过 `POST /api/reading` 调用 [请求分发](src/reading.py)。[回合编排](src/play.py)、[工具权限](src/story_access.py)、[检索引擎](src/rag.py)和[存档管理](src/worldlines.py)分别处理上述步骤。

## 数据与费用

- 本地后台索引和 Qwen 知识提取不调用 DeepSeek。联网分析和生成会发送相关原文片段、人物资料、历史、玩家输入或草稿，一轮可能产生多次计费请求。
- 本地数据涉及 `runs/` 和浏览器存储。迁移前请[备份资料与存档](docs/persistence.md)。`.gwl` 不打包原游戏素材，换机后可重新[关联背景、立绘和音频](docs/media.md)。
- 可选功能见[语音配置](docs/voice.md)和 [Windows 窗口采集与 OCR](docs/observation.md)。

## 测试与评测

在仓库根目录运行下列命令。前端测试需要 Node.js，部分 Python 测试会根据本地模型与依赖跳过。

```sh
python -m unittest discover -s test
node --test test/*.test.mjs
python -m eval.cli --split all
```

[GWL-Eval](eval/README.md) 默认用模拟响应运行真实编排。全量集包含 15 个中文故事、5 个日文故事和 10 种情境，共 200 例，检查分支记忆、私有信息、越权工具调用和失败时的存档行为。报告与回放记录写入 `runs/evaluations/`。离线通过率衡量流程行为，生成质量需另做真实模型评测。

[检索基准](docs/rag-performance.md)记录了 Apple M2 上的成对对照。十万行合成剧本中，分层检索将搜索 P50 从 1,594.49 ms 降到 86.84 ms。该组仅有 6 个正例和 1 个负例，计时不含建库、模型生成或演出。详见[原始数据](docs/rag-benchmark.json)。

## 命令行工具

```sh
python gal.py scan "/path/to/game"
python gal.py import "/path/to/game" story.md
python gal.py --help
```

`scan` 在本地列出可读文本、图片路径及跳过的文件。`import` 会将可读文本片段发送给 DeepSeek，输出带来源的 Markdown 设定，已有文件不会被覆盖。两者均可用 `--encoding` 指定文本编码。网页游戏库可独立使用，无需先执行这些命令。
