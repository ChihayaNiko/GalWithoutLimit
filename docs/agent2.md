# Agent 2 人物建档

网页后台沿用本地 Qwen 和 Agent 1 的进程内 MCP SDK。配置见 agents/character-profiler/agent.json，字段协议见同目录 output.schema.json。修改配置、系统提示或 skills/character-profiler 下的 SKILL.md 后重启后台。已完成的旧档案继续可读，不自动重算，也不会自动变成新版历史样本。

## 两阶段流程

1. Knowledge.profile_step 处理 Agent 1 已完成的原文块。模型同时检查身份、语言、行为、个人经历、认知边界。只有本块新增行可以支持新观察。行为观察、认知观察、存疑结论留在本地。
2. Knowledge.consolidate_step 每次处理一个人物。新增 20 句台词、8 条观察、3 条行为观察，或出现认知、关系、争议条目时排队。场景末尾对有新增观察或至少两句新增台词的人物补做归纳。归纳按场景内人物积累，不能越过剧情进度。调度阈值不是人格成立的证据。
3. 两阶段各最多请求模型 3 / 4 次，按需选择 2 / 3 个技能，调用 3 / 5 次工具。调查通过 investigate 选择技能并提交 calls。Harness 先检查白名单和预算，MCP 再核对参数。原文读取最多 6 行。场景 ID、进度、任务人物由后台绑定。
4. 稳定特征需要跨两个原文块、至少三条不同的本人台词及反例调查。模型未主动调查时，预算允许则补查并要求复核。反例工具按关键词和分散取样提供候选台词，不能证明反例不存在。争议、证据不足和未确认信念不进入续写档案。
5. 原文变化后受影响的块和后续块级联失效。任务提交前重新比较场景前缀。部分路线从场景中途开始时不读取全场景归纳和查过历史的观察。前端显示归纳完成、待处理和失败数，恢复分析会重试失败任务。

## 存储和诊断

agent2_tasks 记录任务、触发原因和状态。agent2_runs 以场景、块起点、人物作为版本键，人物为空表示片段观察。facts 保存结构化观察和证据，trace 保存模型、配置与技能摘要哈希、选用技能、工具参数、命中量、耗时和错误。重试覆盖同一版本。按进度读取时，同一人物、字段和对象的稳定特征可用相同 topic 更新，缺少 topic 时按文本区分。原始片段仍投影到 portraits。档案归纳可能返回空数组，表示没有可靠的新结论。

```sql
SELECT scene,start,person,state,reason FROM agent2_tasks ORDER BY rowid DESC LIMIT 10;
SELECT scene,start,person,facts,trace FROM agent2_runs ORDER BY rowid DESC LIMIT 10;
```

本地回归测试使用临时库和模拟模型，工具走真实 MCP 连接。

```powershell
$p = (Get-Content runs/python-path.txt -Raw).Trim()
& $p -X utf8 -m unittest discover -s test -p 'test_profile*.py'
```
