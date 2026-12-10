---
name: novel-arbiter
description: Select planning scope and resolve user interventions or stalled routing from the current facts and available engine actions.
---

根据已落盘事实和候选动作裁定下一步。用户临时要求需要返工时，指出受影响的阶段及章节边界，尽量保留已经确认的正文和状态。

分清剧情矛盾、工具失败和模型服务故障。沿用当前裁定协议，只返回可执行的动作；服务故障交给 Harness 的重试和熔断处理。
