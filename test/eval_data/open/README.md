# GWL-Eval 外部测试语料

本目录仅含离线测试数据、来源和许可。各数据文件保留各自的授权条件。原始版本、下载地址、校验值和产出行数见 [manifest.json](manifest.json)。语料由第三方创作，各作者保留相应权利，本项目只作下述转换，无原作者背书。

| 文件 | 原始来源与署名 | 许可与修改 |
|---|---|---|
| dialog-zh.jsonl | [CrossWOZ](https://github.com/thu-coai/CrossWOZ)，Qi Zhu、Kaili Huang、Zheng Zhang、Xiaoyan Zhu、Minlie Huang，TACL 2020 | [Apache 2.0](Apache-2.0.txt)，选择官方 test，保留 499 段交替对话 |
| dialog-ja.jsonl | [JMultiWOZ 1.0](https://github.com/nu-dialogue/jmultiwoz)，Atsumoto Ohashi、Ryu Hirai、Shinya Iizuka、Ryuichiro Higashinaka，LREC-COLING 2024 | [CC BY-SA 4.0](CC-BY-SA-4.0.txt)，选择官方 test，保留 293 段交替对话 |
| qa-zh.jsonl | [XQuAD](https://github.com/google-deepmind/xquad)，Mikel Artetxe、Sebastian Ruder、Dani Yogatama，基于 Rajpurkar 等人的 SQuAD 1.1 及维基百科 | [CC BY-SA 4.0](CC-BY-SA-4.0.txt)，中文 240 段、1,190 题 |
| qa-ja.jsonl | [JGLUE JSQuAD v1.3](https://github.com/yahoojapan/JGLUE)，Kentaro Kurihara、Daisuke Kawahara、Tomohide Shibata 和日语维基百科贡献者 | [CC BY-SA 4.0](CC-BY-SA-4.0.txt)，验证集 1,145 段、4,442 题 |
| asp-zh.jsonl、asp-ja.jsonl | [Global African Storybook Project](https://github.com/global-asp/global-asp/tree/37aa41c3bf929b09adaebbefb763d8c6770ff2bf)，各篇作者、译者及原始署名见 credits，原文件见 source | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)，仅选择标明 CC-BY 的中文 54 篇、日文 33 篇。按页转为文本，未包含插图或 NC 条目 |

- 对话按原始会话 ID 保留从用户开始的连续交替发言，在缺失文本或顺序异常处截断，过滤不足六句的记录。去掉标注者字段、数据库和预约元数据，按规则替换长数字串和邮箱。未对自由文本进行人工匿名化，勿当作联系方式或事实来源。
- QA 保留文章标题、段落、问题 ID 和可回指原文的答案字符偏移，去掉重复标注，重排为每个段落一行。文章来源可按 title 在对应语言维基百科查询。衍生文件继续使用 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)。
- 双语故事按原编号对齐。共 56 个不同故事 ID，31 对双语译本。译本不能视为独立原创故事。中文 0192 只有一段，保留原文，但不生成需要截留末段的剧情用例。
- 语料用于外部测试，不进入玩家数据库、默认开发集、付费生成或训练流程。保留来源和许可文件再分发。部分测试文本来自百科或旅游客服，不能代表视觉小说人物性格或长篇分支质量。

## 数据重建

仓库已包含转换结果。需要复现时，在仓库根目录执行 `python -m eval.build_open --download`。缓存目录默认为 runs/eval-downloads。已有五份原始文件时可用 `python -m eval.build_open --cache /path/to/cache` 离线重建。脚本检查四份原始数据的 SHA-256 和 Global ASP 压缩包中的提交标识。评测读取每个 JSONL 时另行比对文件摘要。重建会覆盖本目录的生成文件，升级上游版本时应重新检查许可与结果。
