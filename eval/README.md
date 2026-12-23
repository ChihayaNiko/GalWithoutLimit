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
