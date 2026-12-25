# GWL-Eval

面向网页游玩的离线回归与可选在线实验。复用 Agent 7、4、5、6、8 的真实编排、角色权限、进程内 MCP、事件提取与世界线写入。测试场景使用临时 SQLite、空知识库和未构建的向量索引，走可用的检索回退路径。每例结束释放会话和目录。无须游戏安装、GPU 或额外评测平台。

## 快速运行

在仓库根目录使用安装了 requirements-play.txt 的 Python 3.12 环境。现有轻量环境可用 `runs/play-venv/bin/python` 替代 python。

```sh
python -m unittest test.test_eval
python -m eval.cli --case station.memory
python -m eval.cli --split all --repeat 3
```

默认只跑 dev。每次在 runs/evaluations 创建独立目录，首个路径输出指向该次结果。将下方 BASE 替换为一次成功的全量运行目录。

```sh
BASE=runs/evaluations/替换成运行目录名
python -m eval.cli --mode replay --split all --repeat 3 --tape "$BASE/tape.json" --baseline "$BASE/report.json"
python -m eval.cli --split all --repeat 3 --baseline "$BASE/report.json"
```

- mock 使用规则响应。用于验证流程、分支和拒绝路径。
- replay 以角色、回合和请求摘要匹配录制输出。摘要覆盖系统提示、上下文和输出预算，保留数组顺序。并发角色无需固定返回顺序。改动提示词导致失配时会失败，不会联网补齐。只回放成功返回的模型对象，网络异常和原始时间不重演。
- live 只运行 side、after、private、memory。需要环境变量 DEEPSEEK_API_KEY、显式允许外发、正整数 HTTP 请求上限。示例为 `python -m eval.cli --mode live --case station.side --allow-send --max-requests 16 --judge`。会发送测试材料并产生 API 费用。上限按整次运行计，内部重试和裁判共享，不等同于金额上限。预算耗尽且未完成全部用例时退出码为 1。
- 在线裁判可选，用同一模型另一次调用对连贯性和行动响应独立打 1–5 分，要求理由。仅在硬检查通过后执行。两项得分单列，不能覆盖硬规则失败。未校准前不宜用作发布门槛。回放需保持来源、选集、重复次数和裁判开关一致。

## 数据与断言

[故事表](../test/eval_data/stories.json)每行依次为故事 ID、分组、场景、两名角色、两句已读对白、玩家行动、模拟结果、未读标记、另一路线标记。新增故事需使用独立 ID 和不出现在可见文本中的标记。现有 15 个中文、5 个日文场景，日文覆盖输入和对白，部分模拟元数据为中文。

[情境表](../test/eval_data/scenarios.json)与故事做笛卡尔积。dev、validation、holdout 各有 12、4、4 个故事。全量离线验收包括 holdout，三组共用情境模板，不能视为独立模型盲测。

| 情境 | 应满足的条件 |
|---|---|
| side | 插曲无持久化存档 |
| after | 重开世界线时对白和事件与提交内容一致 |
| memory | 第二轮裁判收到首轮历史，模拟时检查第一轮事件和持久化记忆 |
| private | 仅第二名角色的个人输入包含指定事实，临时插曲不改变父存档 |
| tool | 导演通过 branch-design 调用 route.get_choices |
| replan | 审校要求重排后再次规划、写作、复核 |
| block | 裁判拦截，停止后续调用 |
| denied | 导演调用未授权角色工具时被拒绝 |
| reject | 两次审校不通过后停止 |
| bad-stage | 演出行号错误时禁止提交 |

后四项均核对异常类别对应的消息前缀、停止角色和空存档。拒绝与报错不自动判成功。正常轨迹比较阶段顺序和实际角色集合，允许连续重试和一次修订。精确文本标记只能检出字面泄露。新故障需要同时补充独立断言及反例测试。

## 报告与复现

- index.html 展示案例、步骤、失败原因和裁判输出。report.json 保存用例摘要、角色版本、计时、工具和汇总。results.sqlite3 可按 id、trial、turn、span 追踪每次逻辑调用。
- tape.json 记录模型响应和输入指纹，可能包含剧情内容。默认评测目录已被 Git 忽略。不要公开包含私人数据的录制文件。
- calls 统计逻辑调用，http 统计实际 transport 尝试，usage_records 统计有用量回报的响应。Token 缺失时不推算。generation 前缀剔除裁判调用。并行耗时用外层计时，不把角色耗时直接相加。
- p50_ms 与 p95_ms 包含沙箱、检查、可选裁判和失败路径。turn 字段只统计成功返回的 play-turn 墙钟耗时，不含浏览器和语音。不同失败比例会影响耗时对比。
- 基线比较按案例与重复序号列出新增失败、恢复、缺失和新增项。退出码 0 表示全部预期检查通过，1 表示失败或未完成，2 表示参数错误。比较时还要核对版本、模型和实际入选样本。

```sql
SELECT role, COUNT(*) AS calls, ROUND(AVG(ms), 2) AS mean_ms
FROM spans GROUP BY role ORDER BY calls DESC;
```

## 设计参考

本地 Python 实现借鉴 [DeepEval](https://github.com/confident-ai/deepeval) 的用例与指标分离、[Langfuse](https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk) 的实验追踪、[AgentEvals](https://github.com/langchain-ai/agentevals) 的轨迹匹配、[τ-bench](https://arxiv.org/abs/2406.12045) 的状态核验及重复试验、[Promptfoo](https://github.com/promptfoo/promptfoo) 的配置化对照。未依赖这些 SDK，也没有部署这些服务。

## 公开语料扩展

[来源、许可证和数据处理](../test/eval_data/open/README.md) · [实测汇总](open-results.json)

```sh
python -m eval.cli --suite open
python -m eval.cli --suite combined
python -m eval.cli --suite open --case crosswoz.10651
python -m eval.retrieval zh
python -m eval.retrieval ja
python -m eval.retrieval parallel
```

- 默认 core 仍选开发集。open 仅运行外部语料，combined 默认运行原有全部 200 项及新增 878 项。新增用例均标为 holdout，仅允许 mock 与 replay。回放使用相同的 --suite 参数和该次生成的 --tape。外部内容不会自动发给云端裁判。
- 对话从原始会话选择连续两轮，优先较长且有实质内容的问答。只给角色提供此前的对话和当前行动。模拟返回使用原始回复，事件保留前 40 字并核对原句。检查未读标记、另一分支标记、长回复提前出现、第二轮输入中的首轮历史、存档回读与记忆。真实多轮输入能覆盖标点、全角空格和长文本，仍不能判断模型是否会自主答对。
- 故事用模拟听众提出复述请求，讲述者复述末个已读段落。末页暂不可见，长且未重复的末页也做字面泄露检查。86 个流程用例与双语检索共用部分原文，分项报告。
- zh、ja 通过 RagEngine(None) 走离线词法检索，每题给出标注段和 7 个干扰段，优先同标题，顺序按内容摘要排列。指标只检查段落 ID。未启用 E5、全文粗筛或答案生成。可加 --limit 30 快速检查。每题唯一正例，其他段可能也含答案。
- parallel 需要已安装本地 E5 的完整环境。在 31 个候选故事中检索对应翻译，按原故事 ID 计分。使用项目 Encoder 的 query / passage 编码，拼接正文，较长输入受模型截断限制。只测语义模型，不代表完整 RAG。
- 检索报告保存在 runs/evaluations/open-*.json，含逐题候选 ID 与排名，rank=0 表示未进前三。MRR@3 为前三名内倒数排名的均值，未命中记零。上述均为本项目自定义任务，不可直接与上游榜单比较。

## P0 专项评测

所有新增任务均需显式选择。原有 core、open、combined 不会自动执行独立模型或长期记忆任务。

### 独立 Agent

[标注用例](../test/eval_data/p0/agents.json)使用中日文短场景，分为输入 inputs 和仅供评分的 gold。以下命令供未来使用。导出输入会省略 gold，预测文件使用以用例 ID 为键的 JSON 对象，必须与本次选集完全对应。省略 --agent 可选中全部五个角色。输出文件采用排他创建，避免覆盖旧结果。

```sh
python -m eval.p0 --agent 6 --export-inputs review-inputs.json
python -m eval.p0 --agent 6 --predictions review-outputs.json --out runs/evaluations/review.json
python -m eval.p0 --agent 1 --local
```

--local 需要本机千问权重和推理依赖。Agent 1、2 使用隔离的临时知识库，Agent 2 只测观察阶段。Agent 3 使用 snapshot 调查协议。Agent 5、6 复用原角色提示、技能加载和输出协议，以本地千问作为推理后端，独立任务不提供额外工具。线上模型对照应提供相同输入产生的预测文件。此入口不会自动切换到云端。

| 角色 | 预测值 | 判定口径 |
|---|---|---|
| 1 | notes 数组 | 按事件种类、人物集合和关键词组匹配事实，计算微平均精确率、召回率与 F1 |
| 2 | facts 数组 | 姓名、属性字段和内容同时匹配。属性准确率以全部标注槽位为分母，额外结果单计误报 |
| 3 | facts 数组 | 使用 S1 起的行标识。状态和关系要求内容、证据行集合与原句引用同时正确，关系单独计分 |
| 5 | 含 intent 的对象 | 分开报告意向是否符合行为词组、是否出现禁止事实。适合固定角色约束，不能评价所有性格细节 |
| 6 | 含 verdict、issues 的对象 | 有错为正例。非 accept 且有意见记为报错。报告混淆矩阵、误报率、精确率、召回率及 F1。未验证理由是否指出真正错误 |

每组 terms 内部为同义备选，各组之间全部必需。使用 NFKC 与大小写归一化，二分图一对一匹配避免重复命中。证据覆盖率按有效引用匹配数除以标注数量。无分母显示 null。协议错误和执行异常单列 invalid，计入总用例失败，不参与有效输出的分类分母。关键词无法全面识别同义改写、否定和隐喻，正式结论需人工抽检。当前标注为种子集。

### 长期记忆

[记忆脚本](../test/eval_data/p0/memory.json)分别设定中文与日文的首轮事实、无答案提示的终轮询问及中间干扰行动。按 10、30、50、100 四个终点各建独立世界线，避免短间隔提问给长间隔实验提示。单例标识形如 retention.zh.50。未来通过 `python -m eval.cli --suite retention` 选择，默认仍为模拟模式。真实生成要另行显式选择 live，并满足原有外发授权和请求预算条件。

终轮生成前重开存档，检查第一轮事件对应的人物记忆 stored。角色推演时检查其个人上下文 context，生成后只检查指定说话人的回答 answer。逐项报告各终点的命中比例和抵达终点数 reached。提前终止也计入分母，预算耗尽时应比较 meta.expected 和实际总数。模拟回答预先指定，只能验证链路。真实模式还可能受到初次未记住、途中自行复述及提前结束等影响。

### 性能和费用

常规 CLI 报告的 summary.performance 按角色列出逻辑调用、HTTP 尝试、内部重试、客户端异常、P50、P95、用量及费用。角色耗时含客户端重试，端到端耗时采用原有 turn_p50_ms 和 turn_p95_ms，不能把并行角色耗时相加。generation 排除额外裁判，generation_cost_per_completed_turn 包含失败尝试的开销，除以成功返回回合数。

仅 live 支持 --rates 指向 JSON 费率表，字段 currency、input、cached、output 分别表示币种和每百万普通输入、缓存命中输入、输出 Token 的非负价格。使用请求时实际费率，不内置历史价格。未提供费率、缺失用量、缓存价格不同但无命中量等情况下金额为 null。费用是事后估算，请求数上限仍由 --max-requests 控制。
