# 本地游戏素材库

在项目根目录使用网页服务的 Python 环境。首次安装或升级后先更新依赖。

```sh
python -m pip install -r requirements-play.txt
python -m src.media "/游戏所在目录" --mode cache
```

命令登记游戏并返回游戏 ID、素材数 count、关联数 linked、未解决的脚本引用数 unresolved、跳过数 skipped 和保护标记数 protected。可传 EXE 路径，仅扫描所在目录，不执行游戏。只处理有权使用的资源。无需千问、GPU、付费接口或网络推理。运行中的网页服务需要重启才能发现命令行新登记的游戏。

## 扫描与存储

每个游戏使用自己的 assets.sqlite3，位于 runs/games 下对应游戏 ID 的目录。assets 保存来源、包内路径、稳定 ID、SHA-256、属性和标签。links 记录场景、对白行、说话人、演出类型和素材 ID。bindings 按 ID 和文件内容保留人工标注。settings 保存扫描状态。原作目录只读。

| mode | 行为 |
|---|---|
| index | 扫描时仍逐个读取或解压并计算哈希，只保存索引 |
| cache | 默认值。首次取用时将原始字节按 SHA-256 写入 assets/original，重复内容共享缓存 |
| full | 扫描时缓存全部可用素材，需要额外磁盘空间 |

普通复扫比较路径、大小和时间戳。完全未变时跳过资源解析，有变化时重建关联并复用内容未变的属性。full 总是重读。切换模式或删除源文件不会删除旧缓存。缓存依赖原作，来源变更后须重新扫描。数据库与缓存不进入 GWL。

支持目录及标准无保护 XP3 中的 PNG、JPEG、BMP、WebP、WAV、OGG、FLAC、MP3、M4A。单个普通文件最多 64 MiB，XP3 单成员沿用 16,000,000 字节上限。跳过符号链接、受保护成员和无法解析的内容。图片读取分辨率、格式、透明通道，音频读取时长、采样率、声道等。16 位 PCM WAV 还计算开头最多五秒、最多一百万帧的归一化 RMS。其他格式取决于本地解码库。基础扫描不执行动态脚本。差分立绘及语义分析见下文。

KS 与 Ren’Py 的常见静态指令关联到下一句对白，场景名、行号沿用剧本读取器。仅记录切换事件，不推断完整画面状态。文件名和脚本别名有歧义时不猜测。仅凭立绘旁边的发言人无法确定画中人物，编号素材可手动标注。

## 本地接口

向 /api/reading 发送 JSON，每次携带已登记的 game。扫描按需显式发起。查询示例：

```json
{"game":"替换为游戏ID","action":"asset-match","kind":"background","query":{"location":"school","time":"sunset"},"thresholds":[0.85,0.65]}
```

| action | 其他参数与结果 |
|---|---|
| asset-scan | mode 可省略，返回扫描统计 |
| asset-list | 可选 kind、offset、limit，单页最多 500 条 |
| asset-links | scene、line，返回该行触发的演出指令关联 |
| asset-label | id、kind、labels，补充或校正标签，更改类别后需重扫关联 |
| asset-cache | id，校验和读取素材，按当前模式缓存，返回字节数 |
| asset-match | kind、query、可选 thresholds、scene、line、speaker，返回 decision、score、item |

可用类别为 sprite、background、cg、bgm、se、voice。未分类的 image 和 audio 需要先标注。标签支持 character、expression、pose、outfit、location、time、weather、season、mood、effect、tags。评分是已请求字段的加权命中比例，只反映标签和文件名匹配程度。人物须命中身份，已标注的地点和服装冲突时排除。CG 须唯一对应指定场景与行号，语音另须匹配说话人。仅在回放对应原句时使用此语音查询，不能拿原剧情位置代替新对白的文本核对。调用方负责确认已解锁的剧情范围。

默认直接复用和降级阈值分别为立绘 0.92/0.75、背景 0.85/0.65、BGM 0.80/0.60、音效 0.85/0.65。CG 与语音只接受唯一精确关联。reuse 表示可复用，fallback 表示降级候选，generate 表示缺少合适的素材，不调用生成模型。阈值尚未用真实游戏校准。[GWL v2 素材映射](gwl.md)可用于跨设备复用。

运行 `python -m unittest test.test_media` 验证模拟素材库。

## Agent 10 · 本地素材管理

通过本机网页服务向 `/api/reading` 发送 `asset-plan`。先登记游戏并扫描素材。旧版素材库第一次使用前需再运行一次 `asset-scan`，补齐剧本来源和对白摘要。Agent 10 不修改素材库、世界线或 GWL，不启动生成任务，不需要模型或密钥。

```json
{
  "action": "asset-plan",
  "game": "替换为游戏ID",
  "scene": "data.xp3!/chapter.ks",
  "lower": 1,
  "line": 12,
  "requests": [
    {"kind":"background","query":{"location":"school","time":"sunset"}},
    {"kind":"sprite","query":{"character":"林","expression":"微笑"}},
    {"kind":"bgm","query":{"mood":"calm"}},
    {"kind":"se","query":{"effect":"door"}},
    {"kind":"voice"}
  ]
}
```

每批 1 至 16 项。结果与请求同序，每项返回 kind、decision、score 和 asset_id。reuse 可直接复用，fallback 是降级候选，generate 表示素材缺口且 asset_id 为空。响应附带配置版本 revision 与本次使用的技能列表 skills。status 为 unindexed 时需先建库，rescan 表示索引缺少来源信息或检测到变更，建议重新扫描游戏和素材后重试。先处理状态，再判断素材缺口。

本地调用者指定单一场景的已读区间，lower 默认 1，line 是包含在内的截止行。仅检索该区间有脚本记录的资产。没有关联的素材仍可从管理接口查看。这个接口不验证玩家实际进度，未来接入世界线时应由宿主从可信存档计算区间，禁止让模型自行设置。原句回放才使用 `{"kind":"voice","original":true,"speaker":"林","text":"你好"}`。必须与当前行的说话人及文本完全相符。事件画面同样要求 original 为真且当前行关联唯一。新对白和新事件默认不复用这两类素材。

### 进程内 MCP

宿主用 `asset_agent.scope(game, scene, line, lower)` 建立只读快照，再用 `asset_agent.server_for(view, allowed)` 从固定工具集合中选择本次允许的操作。工具不能更改当前游戏、场景和行号。搜索和列表每次最多返回六条。技能文件参与版本计算与工具分组，具体规则由本地代码执行。

| 技能 | 工具 |
|---|---|
| asset-retrieval | asset.search、asset.inspect、asset.get_scene_assets |
| reuse-decision | asset.evaluate_match |
| sprite-analysis | asset.get_sprite、asset.get_variants |
| background-analysis | asset.get_background、asset.get_cg |
| audio-analysis | asset.get_bgm、asset.get_sfx |
| voice-alignment | asset.get_voice |

运行 `python -m unittest test.test_asset_agent test.test_media` 测试本地素材库与 MCP 协议。播放器使用同一套本地匹配规则。

## 网页播放器

1. 在游戏库选择已登记的本地游戏，进入「素材管理」，选择缓存方式，点击「扫描本地素材」。扫描只在本机运行，首次扫描可能耗时较长。
2. 返回游戏详情，进入即时插曲或结局后日谈。Agent 8 为已审对白提供地点、氛围、表情和停顿，还可逐句给出可选音效标签。播放器按当前回合请求匹配，无需额外模型调用。
3. 展开播放器的「本地演出素材」，查看已匹配的素材数量、近似匹配数量或重扫提示。可关闭自动匹配，或选入手动文件覆盖。手动音效文件以 se- 加标签命名，例如 se-door.wav。浏览器阻止音乐自动播放时可用音频控件手动播放。

服务端按插曲会话或后日谈版本查找已提交的回合，使用实际访问过的场景及行号区间建立 Agent 10 的只读候选集。按地点匹配背景、按人物及表情匹配立绘、按氛围匹配音乐、按动作标签匹配音效。没有可靠候选时保留文字和默认画面。生成对白不会复用原句语音或原作事件 CG。没有索引、来源变更、格式不支持等情况不影响剧情提交。

本地接口 play-media 接收会话或世界线引用及 back（0 为最近回合）。play-asset 还需提供匹配到的 asset 编号，服务端重新核对当前回合后返回二进制内容。浏览器在回合切换或关闭时释放临时 URL。后日谈读档后根据本机当前索引重新匹配，素材或标注更新后画面可能变化。

本机存档保留可选音效指令。GWL v2 私人存档携带自动匹配指纹及音效提示，播放器在已读范围内优先验证并恢复对应素材。GWL v1 继续使用冻结的结构，导出时省略新增音效标签及本地素材编号。导入私人存档并续玩时使用本机索引。只读分享、原文试玩和救援回放没有可核验的完整游玩引用，使用手动素材或默认演出。

## 视觉索引与角色档案

打开「游戏详情 → 素材管理」，先扫描本地素材，再选择基础索引。这个步骤使用已有的 Pillow，按源文件 SHA-256 去重，在每款游戏的 visual.sqlite3 缓存缩略图、透明主体范围、色彩布局特征、语义标签、区域向量、图层和人工绑定。不会改动原游戏。相同内容共用特征，人工绑定还要求素材 ID 与哈希同时一致。索引只在本机保存，不进入 GWL。

- **基础索引** 可浏览当前已读范围内的脚本关联立绘及背景，查看人物档案、纠正标签、按图检索。无语义向量时比较 8×8 色彩布局，不代表人物身份。缩略图本身属于本地素材，索引模式也会写入。切换游戏或重新定位会清空画廊。
- **语义标注** 由 Qwen3-VL-2B-Instruct 分析表情、姿势、服装、发色、眼睛、地点、时间、天气、光线及单人面部框。模型无权绑定角色。人工纠错优先，点「恢复自动标注」可撤销视觉面板的覆盖。未绑定、未读或其他路线的图片不会因此进入演出。
- **向量索引** 用 SigLIP 2 Base 对整图、透明边界内的主体和已有面部框分别编码。推荐先语义标注再向量化，也可单独执行。后补面部框后重跑向量索引即可。按版本和区域跳过已完成的内容。文本检索要求加载 SigLIP 2，以图搜图可离线使用已存向量。取前 20 个余弦相似结果。装有 sqlite-vec 时使用本地扩展，否则用归一化向量点积。这里的分数不是概率。
- **差分组合** 支持例如 甲_body.png 和 甲_face_微笑.png 的同画布素体与透明表情层。其他命名可在画廊手工指定角色、图层和相同组合组名。需要唯一素体、相同角色和尺寸、无服装或姿势冲突。未适配偏移坐标、专有分层格式和任意层数。演出按需合成为 PNG，再请求时重新核对可见范围和源哈希。
- **演出** Agent 8 可提供时间、天气、季节、光照、服装、姿势。Agent 10 在已读候选中检查身份及地点、服装冲突，再融合标签和语义得分。同分优先完整图片、上一句同一立绘和当前行关联。向量加权和阈值仍需真实作品校准。返回 generate 仅表示缺少素材，不启动绘图。私人 GWL v3 可以携带视觉提示，向量和图像仅保留在本机。

### 可选视觉环境

使用单独的 Python 3.12 环境，在项目根目录执行以下命令。只用基础功能无需安装。

```sh
python -m pip install -r requirements-visual.txt
python server.py
```

在「设置 → 模型管理中心」按需下载、校验、加载或卸载模型。SigLIP 2 约 1.54 GB，Qwen3-VL 约 4.27 GB。文件来自 ModelScope，SHA-256 清单保存在 src/visual_weights.json。推理只使用本地文件。有 CUDA 时优先使用，其他设备走 CPU，运行内存可能显著超过下载大小。建议低配置设备分开运行两个模型。后台按图提交，服务重启后可重新执行以续建索引。正在处理图片时请等待其完成再卸载模型。

## 网页光影与本地绘图

在播放器的「本地演出素材」中可切换光影与天气。晨光、黄昏、夜色、回忆滤镜、雨雪和雾由浏览器处理，跟随系统的减少动态效果设置，无需下载模型。手动选取的文件优先显示。

要启用绘图，请在运行服务的 Python 3.12 环境中安装依赖，再从模型中心按需下载单个模型并加载自检。下载前请核对各模型许可及本地素材的使用授权。

```sh
python -m pip install -r requirements-render.txt
python server.py
```

| 操作 | 模型 | 权重约占空间 | 使用条件 |
| --- | --- | --- | --- |
| 默认生成背景 | [SD-Turbo](https://huggingface.co/stabilityai/sd-turbo) FP16 | 2.58 GB | 已提交的剧情回合 |
| 默认调整背景、表情 | [InstructPix2Pix](https://huggingface.co/timbrooks/instruct-pix2pix) FP16 | 2.74 GB | 已读范围内匹配的背景或同一发言人的立绘 |
| 选装生成背景 | [Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) | 32.85 GB | 已提交的剧情回合 |
| 选装调整背景、表情 | [Qwen-Image-Edit-2509](https://huggingface.co/Qwen/Qwen-Image-Edit-2509) | 57.72 GB | 当前已读路线匹配的背景或对应发言人的立绘 |

轻量组合只需 5,323,892,437 字节的模型文件，另需 Python 环境和缓存空间。只生成背景时只需 SD-Turbo。模型中心分开下载并校验各组件，包括编辑模型的安全检查器。无须下载原版。每次打开播放器默认选择轻量组合，切换到选装组合会关闭自动绘图。两套结果分开缓存，切换模型时只保留一条绘图管线。

SD-Turbo 使用 640 × 360 横版画布，运行两步。编辑将参考图等比缩放至长边 512，运行 15 步，恢复原画布和透明通道。常见中日文地点、天气、时段和表情通过本地词表转换为英文。未覆盖的地点可能识别不准，未知中文表情会保留原图。轻量模型无法保证角色特征或画风一致。

手动调整背景时，如果没有完全符合目标时段和天气的图片，还会尝试已读路线中地点完全匹配的背景作为编辑参考。自动复用仍遵循原有阈值。

生成默认关闭。勾选「本次游玩缺少背景时自动生成」后，未建索引或没有匹配背景时才会尝试补图，近似匹配仍优先复用。来源失效时请先重新扫描。退出会清除本次选择。只读回放不会启动绘图。切换台词或恢复原画不会取消已在后台执行的推理。服务一次只接受一项绘图任务，忙时可稍后手动重试。

推理从本地加载，CUDA 下启用 CPU 卸载。轻量模型在支持 MPS 的 Mac 上使用 Metal 加速。为避免半精度溢出，Mac 和 CPU 使用 FP32 计算，磁盘上仍只保留 FP16 权重。权重体积不等于内存需求，低内存机器可能无法运行。建议按需加载并及时卸载。绘图失败不影响对白游玩。

服务按模型版本、操作、演出提示和参考内容指纹缓存。输出要通过尺寸、明暗、对比度和透明度检查，编辑还检查构图比例和像素变化，保留原始透明通道。已加载 SigLIP 时额外检查参考相似度。这些规则不能保证人物身份或画风一致。质量未通过时换种子重试一次。重启后再次点击同一操作可重新开始中断的任务，已完成且校验通过的图片直接复用。

生成的 PNG 与任务记录位于每款游戏的 `assets/generated/art/`，随全量备份保存。即使临时插曲结束，缓存仍保留在本机。恢复原画只切换显示。GWL 不携带生成图片、模型、向量或绘图任务。

### 轻量模型离线验收

在模型中心下载两个默认模型后，可在运行服务的环境执行 `python -m test.render_smoke`。该测试只使用临时游戏目录和模拟剧情，实际调用两套绘图权重，验证背景生成、参考编辑、质量检查、缓存和单模型驻留。缺少权重时直接报错，不发起下载。常规单元测试无需安装绘图模型。

在 macOS 或 Linux 新建独立绘图环境时可执行以下命令。

```sh
python3.12 -m venv runs/render-venv
runs/render-venv/bin/python -m pip install -r requirements-render.txt
runs/render-venv/bin/python server.py
```
