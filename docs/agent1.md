# 剧情知识提取 Agent

网页后台通过 Knowledge.step 调用本地 Qwen。原有 knowledge.extract 保留给离线标注，显式传入 reader 时沿用旧接口。运行环境使用 Python 3.11、mcp 2.2.0、jsonschema 4.26.0。完整 setup-reading.ps1 已包含依赖。已有环境只需在项目根目录按需安装。

```powershell
$p = (Get-Content runs/python-path.txt -Raw).Trim()
& $p -m pip install mcp==2.2.0 jsonschema==4.26.0
& $p -X utf8 -m unittest discover -s test -p 'test_knowledge*.py'
```

## 修改行为

- agents/knowledge-extractor/agent.json 控制必选技能、可选技能与工具白名单、温度和预算。system.md 定义身份，output.schema.json 约束单条知识。
- skills/knowledge-extractor/core 和 skills/shared/evidence-binding 每轮加载。optional 的 description 用于模型选择，正文在选择后的下一轮加载。修改配置或 Skill 后重启后台生效。
- 普通任务直接 finish。调查使用 investigate，skills 为技能名数组，calls 为工具请求数组。可以先选技能再查，也可一步提交。共三轮模型调用，含纠错和降级。最多两个可选技能，三个工具请求。上下文溢出时按行减半截短后重试。
- 进程内 MCP 客户端连接单任务只读服务，无监听端口。仅可查当前游戏当前场景截至本块末尾的原文，以及此前已提交的新版确认记录。工具名、参数、行号范围分别校验。entity.resolve 和 knowledge.find_conflicts 返回待核对的候选证据，判断交给模型。
- 原文按块处理，查询可以越过本块起点回看。世界线若从场景中途开始，会保守隐藏有查询命中的块及其人物档案，防止读到未经历的前文。
- 已完成的旧块不会自动重算。历史工具不把旧 notes 当成已分类的约定或信息传播记录。修改原文会使同场景中受影响的块及其后续块重新排队。

## 查看执行结果

在对应游戏的知识库 SQLite 中只读查询。agent1_runs 每块保存最近一次提交的模型、配置和技能摘要哈希、轮次耗时、选用技能、工具参数、命中数、错误和降级标志。agent1_facts 保存通过结构校验的记录。confirmed 为 1 代表模型标为 explicit 或 observed 并通过程序检查，不代表人工核准。其他条目只作为候选。只有确认记录投影到现有 notes 给网页和 Agent 2 读取。

```sql
SELECT scene, start, trace FROM agent1_runs ORDER BY rowid DESC LIMIT 10;
SELECT scene, start, body FROM agent1_facts WHERE confirmed=0 ORDER BY id DESC LIMIT 20;
```
