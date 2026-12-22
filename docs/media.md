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

默认直接复用和降级阈值分别为立绘 0.92/0.75、背景 0.85/0.65、BGM 0.80/0.60、音效 0.85/0.65。CG 与语音只接受唯一精确关联。reuse 表示可复用，fallback 表示降级候选，generate 表示缺少合适的素材，不调用生成模型。阈值尚未用真实游戏校准。播放器、Agent 及 GWL 集成属于后续阶段。

运行 `python -m unittest test.test_media` 验证模拟素材库。
