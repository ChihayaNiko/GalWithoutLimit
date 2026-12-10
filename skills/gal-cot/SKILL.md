---
name: gal-cot
description: Convert an accepted Galgame chapter into a playable sequence of scene, speaker, line, and next-node tuples.
---

读取已提交的章节，将剧情转换为可以逐句播放的 Galgame 剧本。只输出结果 JSON。

- 以原有角色台词推动情节。间接对话可改写成符合人设的直接台词，保留原意、说话人和揭晓顺序。用简短的「旁白」表达必要的动作或转场。
- 保留每个关键事件和角色知情范围。不要增添新情节或新角色。每条台词只归属一个发言者。
- 场景内重复使用一致的场景名。现有素材列表中若有贴切插画，使用其素材 ID 作为场景；否则使用自然语言场景名。原文中的插画标记仅用于匹配素材。
- 每个节点的值依次为场景、角色、台词、下一个节点 ID。首版输出单线，全部节点从 start 可达，最后一条的下一个节点为 null。

```json
{"title":"候车室","start":"n1","nodes":{"n1":["waiting-room","许澄","你也是来等车的？","n2"],"n2":["waiting-room","旁白","雨敲着窗。",null]}}
```
