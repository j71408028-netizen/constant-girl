# resources/：官方文本资源怎么写、现在是什么样

> 这一组回答什么问题：随程序发布的那几份**文本资源**——取材表、描述语料——按什么写、
> 现在各是什么状况。判据不在这里，在 [`../tone.md`](../tone.md)；字段、占位符、回落顺序、
> 校验这些机制在 [`../designs/resources.md`](../designs/resources.md)。本组只记落到某一份
> 具体资源上的写法与现状，一页对一份资源。

| 资源 | 目录 | 这一页记什么 |
|---|---|---|
| 取材表 `default` | `data/packs/materials/default/` | [mat_default.md](mat_default.md)：五张表各一句、昵称与称呼的写法、分布现状 |
| 描述风格 `events` | `data/packs/quips/events/` | [quips_events.md](quips_events.md)：报告体口吻、借词与失败的分档、现状与已知问题 |

新增一份官方文本资源时照建一页，文件名 `<类型前缀>_<资源 id>.md`——`mat_` 取材表组、
`quips_` 描述风格——并在上表加一行。只对一份资源成立的内容放该页；跨资源才成立的判据
不另建页，写进 `../tone.md`。

**三条分工**：判据（调性五格、用心度、现实度）→ `../tone.md`；列与字段、占位符、回落、
`lint_style` → `../designs/resources.md`；本组写「这一份里现在有什么、为什么这么写」。

**数字只作快照**：每页的分布表标出统计时点，以工具输出为准——
`python developer_tools/nickname_buckets.py --json`（昵称与称呼池）、
`python developer_tools/quip_report.py`（描述语料体检）。数字过期时重跑，不手改。

每页末尾的「沿革」只记改变过写法的事，一行一条，不写日期与轮次；过程留在 git 历史。
