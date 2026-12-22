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

支持目录及标准无保护 XP3 中的 PNG、JPEG、BMP、WebP、WAV、OGG、FLAC、MP3、M4A。单个普通文件最多 64 MiB，XP3 单成员沿用 16,000,000 字节上限。跳过符号链接、受保护成员和无法解析的内容。图片读取分辨率、格式、透明通道，音频读取时长、采样率、声道等。16 位 PCM WAV 还计算开头最多五秒、最多一百万帧的归一化 RMS。其他格式取决于本地解码库。未支持专有格式、分层立绘、动态脚本执行或视觉和声音语义推理。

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

默认直接复用和降级阈值分别为立绘 0.92/0.75、背景 0.85/0.65、BGM 0.80/0.60、音效 0.85/0.65。CG 与语音只接受唯一精确关联。reuse 表示可复用，fallback 表示降级候选，generate 表示缺少合适的素材，不调用生成模型。阈值尚未用真实游戏校准。Agent 8、播放器及 GWL 集成属于后续阶段。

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

运行 `python -m unittest test.test_asset_agent test.test_media` 测试本地素材库与 MCP 协议。当前不自动驱动播放器。
