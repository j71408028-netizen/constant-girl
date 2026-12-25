# 角色的长期行为

> **这一篇回答什么问题**：载入角色时实际做了什么、在线闲置怎么回行动点、她的作息节律怎么形成、近况新闻什么时候弹，以及两种导出各自能带走什么。
> - **普通玩家**：先看 **§1** 理解载入与在线闲置，再看 **§2～§3** 的作息与新闻；想分享或搬运角色看 **§4 → §5**；顺手看看 **§7** 里的隐藏玩法。
> - **想折腾机制或改代码的开发者**：重点看 **§1～§2** 的规则与 **§6** 的实现说明。
>
> 相关页面：演化公式总览 [evolution.md](evolution.md) · 报告与地标规则 [report_selection.md](../report_selection.md) · 新闻数据源 [resources.md](../resources.md) · 身材剪影 [body_preview.md](../body_preview.md)。

> **名词对照说明**：旧版「关掉再回来算一次账」的离线恢复在代码里叫 `offline`（离线），现在仍以兼容接口保留；当前探索主路径载入角色时不再执行它。

## 1. 载入与在线闲置：迁移、头像与自然回复

**载入角色时不做离线结算**：从任意界面载入角色都会走 `services/exploration/context.py::load_character_state`，它只做两件事——把旧档缺失或无效的三轴坐标迁移补齐，以及补全头像（未上传形象时用身材预览渲染）。当前载入不补演离线行动、不回离线行动点、不触发负向演化，也不追加旧两轴演化记录；已有合法的三轴坐标与旧日志保留。

**在线时按分钟闲置自然回复**：只要角色开着，角色面板的双端分钟计时器都会调用 `ExplorationContext.tick_online_idle`，每次只自然回复行动点（上限 **100**）并刷新闲置时间基准。自然回复量为 `1 + 0.3 × skip_base_prob` 取整（没有性格时按 1 点，见 [evolution.md](evolution.md) §5）；不改旧演化表、三轴读数、近期偏移或现场时刻。

**什么时候跳过**：副本活动或三轴探索进行中不写入；调用方快照的 `updated_at`（或显式传入的 `expected_revision`）与磁盘不一致时不覆盖磁盘，只把内存对齐到磁盘最新档；保存失败时磁盘与内存都不变，避免过期回调覆盖新档。

> **兼容接口说明**：`services/character/offline.py` 的 `OfflineService` 以及行为包钩子 `offline.recover_plan` / `offline.report_text` 仍保留给兼容调用与行为包。它按离开时长结算行动点、旧两轴坐标、步进与伤亡（72 小时 / 2 小时窗口），但当前探索载入与在线闲置主路径都不调用它；详见 [evolution.md](evolution.md) 与 [hooks-character.md](../behaviors/hooks-character.md) 的 `offline` 节。

<details>
<summary>兼容离线结算的参数与公式（当前载入不调用；微调手感或排查兼容接口时展开）</summary>

这些参数来自角色创建时带上的「出身烙印」（`core/models.py::ModelTuning`），伴随角色终身，切换世界包不会改动已有角色；兼容离线结算读取它们，生效优先级为：**单次指定 > 角色烙印 > 系统默认**。

| 参数 | 默认值 | 作用说明 |
|---|---|---|
| `step_per_hour` | 0.01 | 基础步进率（步/小时） |
| `exit_amp` / `exit_tau` | 0.05 / 0.9h | 退出后残留活跃度的初始幅度与衰减时间常数 |
| `recovery_points_per_minute` | 0.5 | 兼容离线结算的行动点恢复速度（点/分钟） |
| `recovery_decay_per_minute` | 0.01 | 旧两轴坐标回落速度（深度/分钟） |
| `noise_scale` | 0.1 | 环境随机波动系数 |
| `old_step_divisor` | π | 超过 72 小时汇总段的步进除数 |
| `rhythm_swing` | 1.0 | 作息波动放大倍数（限制在 `0～3`） |

- **最近 72 小时（每 2 小时一格，按偶数整点对齐）**：瞬时步进率 ≈ 活动基线 × `step_per_hour` × 作息系数 + 退出残留。其中活动基线由个性强度归一化（默认 0.5）；作息系数为 `1.0 + swing × (rhythm.factor_at(时段中点) - 1.0)`；退出残留为 `基线 × exit_amp × exp(-离开小时数 / exit_tau)`。每段伤亡按 `0.01 × 身高² × 步进 × 破坏性 × 环境因子 × log10(身高)` 计算（`core/logic/simulation.py::compute_casualty`），环境因子则结合空间档案与随机波动生成（`services/character/spatial.py::EnvironmentProfile`）。
- **超过 72 小时的部分**：按天汇总，步进约为 `基线 × step_per_hour × 24 / π × 当天作息均值 × 天数`，伤亡使用同一套计算公式。
- 兼容结算算完后会把 `offline_details` 换成这一次的数据，累计伤亡加上新产生的部分；有变化时追加恢复记录，界面首段「离线 {时长}」在离开满 90 分钟后按小时显示。

</details>

## 2. 作息节律：从平时的经历里慢慢学出来

她的作息不是提前写死的配置，而是**从她平时的演化记录里现学出来的**：只要某条演化记录步进大于 0 且时间有效，就会算作一次活动样本，按「星期几 × 一天 12 个 2 小时时段」整理成一张 `7×12` 的作息表（同样按偶数整点对齐）。这套作息表不会单独存成新文件，每次用到时直接从演化记录里现场统计（`services/character/rhythm.py`）。

- **样本少的时候会往稳妥处靠**：某个时段记录还很少时，会向整体平均值收缩（权重为 `6 / (6 + 样本数)`），再乘上**昼夜基础曲线**（白天偏高、傍晚回落、凌晨保底 `0.6`），最后卡在 `0.15～2.5` 之间——既不会变成完全不动，也不会爆出离谱数值；完全没有记录时，就直接使用昼夜基础曲线。
- **你在游戏里会在三个地方感受到**：
  1. 角色档案简介里的「作息观察」段落（样本不到 24 条时，语气会更保守）；
  2. 聊天时的实时状态提示（样本不到 6 条时不提示；活跃度高时提示偏活跃，低时提示在歇息）；
  3. 兼容离线结算（§1）在计算旧两轴步进时使用作息系数。
  *注：作息只影响表现和活跃度，不会卡任何准入条件。*
- 程序里已经写好了未来 72 小时的作息预测能力（按星期循环推算，没有衰减），目前主界面主要用的是当前时刻的查表和作息网格。

## 3. 近况新闻：载入后可能弹出的早报

新闻内容来自取材表组里的多来源新闻表：主表 `news.csv`（默认来源键 `news:morning`，界面标签「早报」），同目录下还可放 `news_<来源名>.csv` 或 `news/<来源名>.csv` 作为额外来源（列定义见 [resources.md](../resources.md) §7；读取时会去掉空文本行）。每个来源按设置 `news_source_weights` 加权抽取，`news_disabled_sources` 可停用指定来源；没有可用来源时不弹。

**什么时候会弹**（载入角色后检查；专业版会弹「早报」窗口，挂件版不会弹）：
- 早上 **9 点之前**不弹；
- **今天已经弹过**就不弹；
- 如果距离上次保存角色已经过了 **7 天或更久**，强制走「通用条目」（`size_category` 与 `axis_band` 都为空；时间以载入前的 `updated_at` 为参照）；
- 其余情况按你的设置概率 `info_update_rate` 掷骰子（可选 `0.25 / 0.5 / 0.75 / 1.0`，默认 `0.5`），没抽中同样走通用条目（有通用条目时）。

**挑哪一条来弹**（每次最多 1 条）：先按纪念日查找（生日或元旦 / 愚人节 / 儿童节 / 万圣节），命中就只从对应纪念条目里挑；否则先排除所有纪念条目，再按观测等级（`size_category`）和三轴总体高/低（`axis_band`，高/低两档）做粗档匹配取最高分候选；空列视为通配。相同正文尽量避开上一次的条目，实在筛不出来才复用。选中后会替换名字 / 昵称，并从 `substitute` 列随机挑词补进模板；`rating` 只作条目级展示分级，不参与新闻筛选。

<details>
<summary>新闻条目的完整筛选与替换规则（想查某条为什么没弹或调 news.csv 时展开）</summary>

- **日历例外**：`memorial` 命中当天生日或固定节日（元旦 `0101`、愚人节 `0401`、儿童节 `0601`、万圣节 `1031`，兼容去掉前导零的旧写法）时，只从匹配的纪念条目中抽；不命中纪念时纪念条目全部排除，不混进普通候选池。
- **通用条目**：距上次保存满 7 天，或按 `info_update_rate` 掷骰未命中时，优先只从 `size_category` 与 `axis_band` 都为空的条目中抽；没有通用条目才继续走下面的粗档匹配。
- **观测等级**：`size_category` 为空是通配，否则须等于 `get_size_category(height)` 算出的当前档位（`core/logic/sizing.py`）。
- **三轴总体**：`overall_axis_band` 把三轴坐标夹到观测下限后取均值，和中性点 `2.5` 比较高/低；`axis_band` 为空是通配，否则按 `high` / `low` 匹配。旧表没有 `axis_band` 列（或该格为空）时，用 `intrusion` 与 `destruction` 的平均值按 2.5 粗化出高/低。
- **粗档打分**：逐条计算尺寸匹配 + 总体高低匹配的分数（0～2），取最高分；全为 0 分时回退到当前来源的全部非纪念条目。
- **替换**：`{name}` / `{nick}` 换成她的名字或实际称呼，`substitute_1/2` 按逗号拆开各随机取一个替换 `{a}/{b}`（详见 [resources.md](../resources.md) §7）。

</details>

## 4. 档案导出：把她的 wiki 档案页带走

档案导出会把角色整理成**单个独立的 HTML 网页**（`services/character/archive_export.py::export_character_mhtml`）：图片、样式和脚本全都打包进同一个文件里，用浏览器直接双击就能看——发给朋友或放到任何静态网页空间都不会丢图。内容主要从 `data/archives/<角色id>/` 读取，包括 `avatar/`（形象图集，按修改时间从新到旧）、`报告/*.txt`（活动报告）和 `chats/<身份id>.json`（私聊线程，收录时以化名呈现）；「相关创作」则读 `info.json` 里已存的 `achieved_endings[].ending_text`，不另开文件。

档案的设定内作者是 **GtsWiki**：它只写自己确实记下来的东西。**副本正文与副本报告不进档案**（`回放/` 目录不读），`副本记录/` 同理；副本期间主世界的连带变化（记录中断多久、回来时数字跳了多少）也一概不提，档案里干脆没有那一段，也不为此设栏目。唯一的例外是**「相关创作」**：重要结局的 AI 结局文本已在 `info.json` 里，化名后作为她留下的一段创作呈现，不当作事件记录、不解释它来自副本。页脚只留出处与「可能含有未公开信息」。

| 档案板块 | 包含内容 |
|---|---|
| 顶部信息卡（Infobox） | 昵称、身高、生日、创建与更新时间、标签、最新形象图 |
| 状态与应对 | 观测等级（由身高分档，不推断伤亡）+ 三轴总体高/低（接触、示人、俯视的总体高低，不代替介入或破坏）；伤亡与影响范围固定显示「未计算（缺少在场者、影响范围与撤离依据）」；应对参考里只列当前地址（定位单元过大时提示可能不精确）与影响范围「未计算」 |
| 人物简介 | 可见简介、「未经证实的说法」折叠卡（原隐藏简介，标注来源不明）、性格名称与描述、**作息与活动范围观察**（作息文字描述 + 空间档案）、已达成事件（只有结局名与时间）、形象图集 |
| 物理信息 | 尺寸对照表（对应当前生效的部位参数），已解锁情报的部位鼠标悬停可看详情 |
| 测量报告 | 左右双栏阅读器（左边按时间选报告，右边看正文），分类规则与游戏内报告面板一致；关闭 `show_casualties` 时会隐藏「本报告总计」行 |
| 旅居履历 | `world_history` 表格：世界 / 首次记录 / 最近记录，出身条目标「出身」，表格下附一行尾注；`world_history_enabled` 关闭时整栏不出现 |
| 相关创作 | 重要结局的 AI 结局文本一篇一块，标题与正文都过词表替换、署化名；正文为空的不成篇；`archive_include_creations` 默认开，关闭时整栏不出现 |
| 通讯节选 | 一条私聊线程一块，玩家发言署化名 `K-xxxx`，单线程最多 24 条（超出部分在块尾说明）；`archive_include_chats` 关闭时整栏不出现 |

- **地标悬浮提示**：报告正文里的地标名可以悬停查看当前状态，改地址不会清零耐久。
- **化名**：`K-` + `blake2b(本地账号盐 + 身份 id)` 的前 2 字节（`data/user/account.json` 里的盐，首次导出时生成）。同一个身份在任何角色、任何时间导出的档案里都是同一个编号，但推不回名字、也不能跨维度拼出是同一个人。
- **脱敏**：通讯正文按最长优先替换用户名、身份名（含改名历史）、身份标签与她对玩家的称呼；替换后成品全文再扫一遍，仍有残留就弹确认（列出栏目与次数），由玩家决定导出还是取消。单字词条不做替换——那会把正文撕碎，这类失守由起名侧负责。

<details>
<summary>应对参考与地标状态的完整口径（核对导出显示或排查显示异常时展开）</summary>

- **状态与应对**：档案不推算伤亡或影响范围；观测等级来自身高分档，三轴总体来自 `overall_axis_band(state.axis_coordinates)`（三轴夹到观测下限后取均值，与 2.5 比较得出高/低；坐标缺失或非法显示「未计算」）。旧版灾害指标、演化统计图、应对指南已从导出器中移除，不再由介入度 / 破坏性估算疏散或无秩序范围。
- **应对参考**：显示当前地址，定位单元边长超过 `身高 × 100` 时在地址旁提示「当前定位可能不精确」；影响范围固定为「未计算（缺少在场者、影响范围与撤离依据）」。
- **地标悬浮提示**：地标耐久（`landmark_durability`）和地址记录（`landmark_addresses`）按地标声明身份（`landmarks:<风格id>/<显示名>`）记账；导出网页时会还原显示名、合并同名多地址，并把报告正文里的地标名变成可悬停查看状态的链接（`≤0` 已损毁 / `<0.5` 残破 / `<1.0` 受损 / 否则完好）。声明为不可破坏（`destructible=no`）的地标不扣耐久，因此一直显示完好。

</details>

## 5. 角色卡导出：搬运创建数据

角色卡是用来**跨存档/跨设备重建角色**的纯数据文件（JSON 格式，`version: "2.0"`，`services/exploration/export.py`）。它**只带创建设定，不包含任何时间经历**（没有演化记录、当前坐标、伤亡、离线明细、报告或回放）：

| 字段 | 对应内容 |
|---|---|
| `name / nick / original_height / birthday / tags` | 名字、昵称、原始身高、生日、标签 |
| `intro_hidden / intro_visible` | 隐藏简介与公开简介 |
| `personality_data / preset_data` | 完整性格数据与身材预设比例（由当前 `body_parts` 和 `height` 反算生成，默认预设名为「名字的身材」） |
| `image_b64` | 头像图片编码 |
| `origin_world / world_history` | 出身世界；世界履历仅在导出开关打开且有内容时写入（平时履历仍正常记录，开关只控制导出时带不带走） |

导出已载入的角色时，如果缺少性格或身材参数无法反算，会直接报错拒绝导出（`build_export_card_from_state` 抛出 `ValueError`）。文件保存为 UTF-8 编码的 JSON，挂件版会强制使用 `.chara.json` 后缀。档案导出和角色卡导出用的是同一个保存弹窗，按后缀名自动区分：选 `.html` 导出档案页，选 `.json` 导出角色卡。

## 6. 内部实现

- **72 小时 / 2 小时是兼容离线口径**（`services/character/offline.py::_OFFLINE_WINDOW_HOURS` 与 `_OFFLINE_BIN_HOURS`）：`OfflineService` 的明细窗口按这两个常量对齐；当前探索主路径与档案导出不依赖它们。
- **载入流程只做迁移与头像**：两个界面的载入都走 `services/exploration/context.py::load_character_state`：读取档案后执行 `migrate_snapshot_for_axis` 补齐三轴坐标，调用 `ensure_avatar_for_state` 补全头像，仅在迁移发生过且未在头像保存中落盘时保存；以载入前的 `updated_at` 另存为 `_news_saved_at` 供新闻七天判断。它不再调用 `OfflineService.recover_offline`、负向演化或旧两轴闲置衰减。
- **兼容离线结算内部**：`build_recover_plan` 是只读纯函数，返回 `OfflineRecoveryPlan`（行为包可通过 `offline.recover_plan` 钩子替换整套计划），实际写回状态和记演化表由 `apply_recover_plan` 完成，文案走 `offline.report_text` 钩子；`OfflineService.recover_offline` 串起三者。这些入口不在当前探索载入与闲置主路径上。
- **在线闲置统一入口**：两个界面的分钟回调都调 `ExplorationContext.tick_online_idle`。它每次只自然回复 AP（上限 100）并落盘刷新闲置基准，不改旧演化表、三轴读数、近期偏移和现场时刻；副本活动、三轴探索进行中或调用方快照 `updated_at` 与磁盘不一致时不写入（不一致时把内存对齐到磁盘最新档），保存失败时保持磁盘与内存不变。
- **旧轨与三轴设置**：探索主路径固定走三轴；`axis_track=legacy` 只影响副本按旧两轴开局并在结束时写回旧坐标与演化，不再让探索载入或在线闲置走旧两轴分支（[evolution.md](evolution.md)）。
- **存档位置**：状态与兼容结算结果会随角色基础信息一起保存在 `data/archives/<角色id>/info.json`（`persistence/character_repo.py::CharacterRepo`）。
- **档案的三个开关**：`archive_include_chats`（收录私聊节选，默认开）、`archive_include_creations`（收录相关创作，默认开）与 `world_history_enabled`（展示/导出旅居履历，默认开）都在 `data/user/settings.json`；档案导出自己读它们，界面不额外传参。
- **缓存**：新闻表按服务实例缓存，切换取材表组时刷新（§3）；档案模板（`assets/templates/archive_template.{html,css,js}`）在进程内缓存并替换占位符。

## 7. 拓展用法

这里记录一些界面上没明说、但实际能用的玩法：

- **角色卡可以直接用文本编辑器改**：角色卡本质上是普通 JSON，除了在界面里导入导出，你也可以按 §5 的字段手动改完再「导入角色卡」。

## designs 目录

<details>
<summary>designs/ 全目录（wiki 地图）</summary>

**机制目录**

- **dungeon/**：[README](../dungeon/README.md)（全景）·
  [script](../dungeon/script.md)（章节与触发器字段）·
  [prompts](../dungeon/prompts.md)（提示词与上下文）·
  [characters](../dungeon/characters.md)（人物表与账本）·
  [voice](../dungeon/voice.md)（对话语音）·
  [admission](../dungeon/admission.md)（进入准入）·
  [scene](../dungeon/scene.md)（地点与参照物）·
  [minigame](../dungeon/minigame.md)（小游戏）·
  [components](../dungeon/components.md)（显示组件）
- **character/**：[README](README.md)（全景）·
  [evolution](evolution.md)（介入度 / 深度 / 行动点）·
  [time](time.md)（本页）·
  [chat](chat/README.md)（话题与好感 / 紧张度）·
  [lens](chat/lens.md)（信息视角细节）
- **behaviors/**：[README](../behaviors/README.md)（玩家向）·
  [dev-guide](../behaviors/dev-guide.md)（行为包开发）· 钩子契约四篇
  （[logic](../behaviors/hooks-logic.md) / [report](../behaviors/hooks-report.md) /
  [character](../behaviors/hooks-character.md) / [chat](../behaviors/hooks-chat.md)）·
  [example-imperial](../behaviors/example-imperial.md)（示例包）
- **world_packs/**：[README](../world_packs/README.md)（玩家向：启用 / 切换 / 删除）·
  [author](../world_packs/author.md)（制作与清单）

**单篇**

[地址系统](../address_system.md) · [报告生成](../report_selection.md) ·
[资源与包体系](../resources.md) ·
[挑战包](../challenges.md) ·
[剧本编辑器](../scenario_editor.md) · [界面双模式与外观](../ui_modes.md) ·
[身材剪影](../body_preview.md) ·
[更新检查](../update_check.md)

</details>
