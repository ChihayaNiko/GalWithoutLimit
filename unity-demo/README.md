# Unity 播放 Demo

1. 用 Unity 6000.0 LTS 打开本目录，等待 Package Manager 导入 Newtonsoft.Json。
2. 打开或新建一个空场景，进入 Play Mode，然后切到 Game 视图。播放器会自动启动。
3. 在网页审稿台点击「下载网页试玩包」，解压 ZIP。把解压后 `story.json` 的绝对路径粘贴到播放器，点击「加载」。保留同级的 `assets/` 目录。
4. 用「下一句」推进，遇到选项时点击选项。两条路线可分别通过「重新开始」复验。再次「加载」可以切换到另一份导出。

也可以将 `story.json` 和对应的 `assets/` 一起放入 `Assets/StreamingAssets/`，进入 Play Mode 时会自动加载。此目录用于存放本地导出样片。

播放器直接读取网页的 `schemaVersion: 1`。节点从 `scene.start` 开始，有选项时读取 `label` 和 `target`，其余节点沿四元组的第四项前进。末端显示「故事结束」。JPEG 和 PNG 背景按 `assets` 映射切换，缺失或无法解码时使用纯色。已有 WebP 背景可在网页审稿台绑定为 PNG 或 JPEG 后重新导出。
