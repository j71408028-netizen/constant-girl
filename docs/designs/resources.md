# 资源与包体系（面向作者）

> **这一篇回答什么问题**：程序眼里的「资源」是什么、一共八类、每一类在磁盘上占几个文件、
> 怎么起名、旁边那个 `.meta.json` 有什么用、怎么被列出来；以及你自己最常写的三类素材
> （地标风格、描述语料、取材表）的字段与检查规则。
> - **只想做一份素材**：§1 弄清「一份」怎么算 → §2 挑类型 → §3 起名 → §7 取材表、
>   §8 描述语料，地标的列在 §13。
> - **只想定内文（名字、昵称、描述按什么口径写）**：判据在 `docs/tone.md`，某一组的具体
>   写法与现状在 `docs/resources/`；本页只管字段与检查规则。
> - **要把素材打成包发出去**：本页看完接着读 [world_packs/author.md](world_packs/author.md)；加密整包看
>   [challenges.md](challenges.md)。
> - **改程序、想新增一类资源**：§11 内部实现与 §15 契约。
>
> 直接相关：世界包的清单与接管 [world_packs/author.md](world_packs/author.md) · 地标与描述风格的注册地址
> [address_system.md](address_system.md) · 副本方案的字段 [dungeon/script.md](dungeon/script.md)。

## 1. 一份资源怎么算

「资源」是**成组、可替换、可打包**的内容：换一份就换掉整套素材，不用逐条改设置。程序判断
「一份」只看两件事——**容器**（在磁盘上占一个文件还是一个目录）和 **id**（容器叫什么，
也就是它的身份）。内容长什么样，由类型决定。

所以同样是「一份」，形状可以差很远：

- 地标风格是**一个 CSV 文件**：`data/packs/landmarks/chinese_mix.csv`；
- 描述风格是**一个目录**：`data/packs/quips/events/`（里面一张正文表、一份配置）；
- 取材表也是**一个目录**，里面是五张各管一件事的表：`data/packs/materials/default/`
  （姓名、昵称、身材、性格、新闻；后三张共用角色状态坐标系）。

一份资源最多由三个部件组成：主文件（必需）、配置 JSON（只有目录型容器才有，可选）、
兄弟信封 `<id>.meta.json`（可选；挑战包这种整包加密的类型必需）。三者都放在同一层——
信封永远挨着主文件，不藏进容器里。

> **id 与显示名是两层**。列表里你看到的是显示名（信封 `title`），而设置项、世界包清单、
> 索引和跨表记账用的都是 id。改名只改显示名、不动 id，所以改完不会让你以前的选择失效。

## 2. 八种资源类型

八类资源的形状、存放位置和界面上的选择方式：

| 类型（id） | 界面显示名 | 容器 | 主文件 | 打包上限 | 界面选择 | 选择态键 | 特色 |
|---|---|---|---|---|---|---|---|
| `landmarks` | 地标风格 | `csv` | `<id>.csv` | 不限 | 多选 | `selected_styles` | — |
| `quips` | 描述风格 | `csv_dir` | `<id>/quips.csv`（+`config.json`） | 不限 | 多选 | `selected_quip_styles` | realistic / fantasy / anime / scifi |
| `materials` | 取材表 | `csv_bundle` | `<id>/names.csv`（五成员之首） | 1 | 单选 | `material_table` | realistic / fantasy / anime / scifi |
| `scenarios` | 副本方案 | `json_dir` | `<id>/config.json` | 不限 | 多选 | — | longform / gameplay / multi_ending（多选） |
| `challenges` | 挑战包 | `opaque` | `<id>.chal` | 不限 | 多选 | — | — |
| `behaviors` | 行为包 | `py_package` | `<id>/*.py` | 1 | 单选 | — | — |
| `topics` | 话题表 | `json_array` | `<id>`（无后缀） | 1 | 单选 | — | — |
| `minigames` | 小游戏 | `json_dir` | `<id>/manifest.json` | 不限 | 多选 | — | — |

自由目录一览（`data/packs/`，类型 id 即子目录名）：

```
data/packs/landmarks/<id>.csv                # + 兄弟 <id>.meta.json、<id>.addr.json
data/packs/quips/<id>/{quips.csv, config.json}
data/packs/materials/<组>/{names,presets,personalities,news}.csv
data/packs/scenarios/<id>/{config.json, images/, texts/, audio/, endings/}
data/packs/challenges/<id>.chal              # + 兄弟 <id>.meta.json、<id>.png 封面（可选）
data/packs/behaviors/<id>/*.py
data/packs/topics/<id>                       # 单个 JSON 文件，主文件不带后缀
data/packs/minigames/<id>/manifest.json
```

## 3. 命名规则

四条，对全部类型生效：

- **类型 id**：`^[a-z][a-z0-9_]*$`，复数形式。它同时是自由目录名和世界包内的目录名，
  所以改类型 id 等于改磁盘布局。
- **资源 id**：`^[a-z0-9][a-z0-9._-]{0,63}$`；行为包例外，按 Python 标识符
  `^[A-Za-z_][A-Za-z0-9_]*$`——它真的会被 `import`。
- **新建时自动派生**：显示名折成 ASCII（`slugify`）后加上类型前缀，得到
  `landmark_my_style` / `quip_snow` 这样的 id，撞名追加 `_2`、`_3`。前缀只是默认习惯，
  不是合法条件：手填 `my_style` 一样成立，只要符合上面的正则。中文名派生不出可用字符时
  就只留前缀（`landmark`、`landmark_2`）——显示名照样可以是任意语言。
- **主文件后缀**：只有容器本身需要被别的程序认领时才带后缀（`.csv` 给表格软件、`.chal`
  是整包、`.py` 是 Python 包）。单个 JSON 文件的主文件**不带后缀**（`topics/<id>`），
  路径本身就是资源地址，同目录的 `.addr.json` / `.meta.json` 一眼就能区分。

改名有两条路，别混：界面上的「重命名」只写信封 `title`（id 不变）；id 级改名才会搬目录，
并连带 `.addr.json` 和信封一起改名。后者只有地标风格、描述风格两类有，且不在界面上。

## 4. 信封：资源旁边那张名片

信封是**兄弟文件** `<id>.meta.json`，记的是「这份资源是谁的、什么版本、什么状态」——
载荷里不掺这些。字段全部可选，读的时候缺什么补什么；**补出来的默认值不会写回磁盘**，
你手写的文件不会被程序偷偷改厚。

<details>
<summary>手写信封或核对字段时展开（12 个字段的取值）</summary>

| 字段 | 说明 |
|---|---|
| `schema` | `gg.<类型 id>/1`，缺省按类型补齐 |
| `id` | 资源 id；只做冗余校验，以容器名为准 |
| `title` | 显示名（界面用）；空 = 界面回落成 id |
| `author` / `namespace` / `version` | 署名与版本；`version` 缺省 `0.0.0` |
| `content_hash` | 内容摘要（§5），判断「改没改过」的唯一依据 |
| `updated_at` | 最近一次刷新的时间 |
| `source` | `{kind, origin, rev}`，kind ∈ `local` / `import` / `server` |
| `status` | `draft` / `preview` / `stable` / `deprecated`，别名 `published` 归一为 `stable` |
| `tags` | 自由标签，字符串数组 |
| `traits` | 特色，取值来自统一词表（物理写实 / 奇幻 / 二次元 / 科幻 / 长线剧情 / 游戏为主 / 多结局） |
| `language` | 主语言，字符串 |

</details>

三条硬规则：未知字段**原样保留**（读写一轮不丢你写的东西）；不可读容器（挑战包）**必须**
外加信封，否则元数据无处可放；`content_hash` 只反映载荷，改显示名不算内容改过。

## 5. 索引：`catalog.json` 是缓存，不是账本

`data/user/catalog.json` 把每份资源的元信息汇总成一张表，供列表、筛选和服务端比对使用。
它随时可以从磁盘重建，所以**删掉没有损失**：

```json
{"schema": "gg.catalog/1", "rev": "", "origin": "",
 "entries": {"<类型 id>": [{"id", "title", "author", "namespace", "version",
                            "content_hash", "status", "tags", "traits",
                            "language", "schema"}]}}
```

资源中心面板每次构建时重建一次（内容没变就不写盘，免得天天改文件时间戳）；缓存缺失、
损坏或 schema 不符时直接重建。列表本身目前还是直接扫目录，索引先在后台把形状和刷新跑通。
`rev` / `origin` 在本地恒为空串，预留给将来接服务端时的远端游标——本地不会凭空造版本号。

`content_hash` 的口径按容器分：JSON 容器按**规范化 JSON** 算（排序键、紧凑分隔符，所以
重新缩进或换行不算改动）；`csv` 与 `.chal` 取文件字节；目录型容器（含取材表这种多成员组）
按「相对路径 + 文件哈希」排序串接，跳过 `__pycache__`、`.meta.json` 与 `.bak`——改哪个
成员都算改动，加一个成员文件也算。

## 6. 同步状态：两份索引碰面时的六种结论

同步现在只做**判定**，不联网、不传文件。拿本地索引、远端索引、上次同步的基线快照三者
一比，每条资源落进六种状态之一：

| 条件 | 状态 | 含义 |
|---|---|---|
| 两侧都缺 | `in_sync` | 没有这条 |
| 只有本地有 | `local_only` | 还没发布 |
| 只有远端有 | `remote_new` | 还没下载 |
| 两侧哈希相同 | `in_sync` | 一致 |
| 有基线，本地等于基线 | `remote_changed` | 远端改过 |
| 有基线，远端等于基线 | `local_changed` | 本地改过 |
| 没有基线且两侧不同 | `both_changed` | 冲突：宁可多问一次，也不替用户决定覆盖方向 |

没有远端索引时，全部按 `local_only` 处理——这正是「还没接服务端」的正常状态，不算错误。
`both_changed` 不给自动解法：两边都可能是对的，交给使用者裁决。

> 现状：同步面板还没有，六态判定目前只有自检在用；资源中心顶部的「在线资源 / 社区」
> 两个页签也是占位。

## 7. 取材表：五张表，三张共用一套坐标系

一个目录五张 CSV，顺序即界面展示顺序，五张都可以缺席：

| 成员 | 关键列 | 说明 |
|---|---|---|
| `names.csv` 姓名 | `surname, ppm, name, name_ppm, last, last_ppm, sep` | 姓 / 名 / 末段三段按位置拼接、各自收集、各自加权：哪格空着就不贡献那条，写 `NONE` 则贡献一个带权空候选；`last` 只是第三段，不重排西式姓/名。`ppm` / `name_ppm` / `last_ppm` 是三段各自的抽样权重（缺省 1，非数字也按 1，非正数不入场）。`sep` 是整表拼接分隔符，取第一个非空值：空 = 直接相连，`SPACE` = 空格，其余按字面值。`name_ppm` / `last` / `last_ppm` / `sep` 都可缺省 |
| `nicks.csv` 昵称 | `nick, appellation, nick_note, nick_weight, substitute_1, substitute_2, substitute_3` | 一行一条昵称，与姓名表各读各的：删一条昵称不带走一个名。`nick` 可写 `{sur}` / `{given}` / `{last}` / `{1}`；`appellation` 是该行的实际称呼（可选，写法同 `nick`，缺省按姓名落库）；`nick_note` 是这一行的说明（不参与抽取）；`nick_weight` 是这一行的抽取权重（缺省 1，非正数不入场） |
| `presets.csv` 身材 | `name` + 15 个 `*_ratio` 比例列 | 比例列必须全部填、取值在 0 与 2 之间（越界按该字段默认值补，空着则整行跳过）；`weight` 可选，缺省 1 |
| `personalities.csv` 性格 | `name` + `init_intrusion, depth_intrusion, init_destruction, depth_destruction, sensitivity, gravity, skip_base_prob, baseline_c, baseline_e, baseline_r, r_in, r_out, gamma, explore_depth, description` | 前七列保留给副本局内与旧两轴兼容钩子；后七列是探索主路径的三轴心智模型（缺省基线 `none`、增益与深度 0；旧表缺列或全缺省时回退前七列映射）；数值列缺一格整行跳过（`gravity` 例外，旧表没有按 0） |
| `news.csv` 新闻 | `size_category, axis_band, memorial, intrusion, destruction, text, substitute_1, substitute_2, rating` | `size_category` 与 `axis_band`（`high` / `low`，空为通配）做粗档筛选，`memorial` 做日历命中；`intrusion` / `destruction` 仅在旧表缺 `axis_band` 时用于粗化；`rating` 是条目级展示分级，不进筛选 |

**姓名与昵称各占一个成员**：删一条昵称不该带走一个名，调昵称配额也不该动姓名的行——
两件事的维护节奏不同。拆表前导出的旧表仍可读：`nicks.csv` 在整个回落链上都不存在时，
`NameRepo` 按 `names.csv` 里的 `nick` 列读；迁移会把旧表就地拆成两份。

**昵称占位符与轮换槽位**：`nick` 列里的 `{sur}` 指本次抽到的姓、`{given}` 指本次抽到的名、
`{last}` 指本次抽到的末段（分别对应 `surname` / `name` / `last` 列）；`{1}` / `{2}` 则从本行的
`substitute_1` / `substitute_2` 里轮换取词。候选按逗号分隔（中英文逗号都认，重复按一份算），
缺候选的行整行跳过。掷昵称时先填数字槽位、再用同一轮的姓/名/末段单次替换占位符，不认识的
占位符原样保留。例：抽到「王」+「静」，`{sur}家的{1}` 配候选「猫,狗」→ `王家的猫` 或
`王家的狗`。

**`appellation` 是实际称呼列**：世界里她实际被叫的名字，与玩家确定的显示昵称解耦——
显示昵称只上主页与档案条目，实际称呼进所有 AI 语境（描述条目的 `{nick}`、近况新闻、
副本提示词、说话人记法），聊天中还可由 AI 改。主页给的是她这一页写着什么，称呼给的
是别人怎么开口。写法与 `nick` 相同（占位符、槽位、同一行候选池都通用）。

**称呼列有三种取值**，决定这一行的称呼从哪来：

| `appellation` | 含义 | 掷出后 |
|---|---|---|
| 文本 | 行内绑定：这一行配这个称呼 | 用它，与昵称共用一次填槽（同一个 `{1}` 取同一个值） |
| 空 | 解耦：从称呼池独立抽 | 抽一条，用那一条自己的槽位 |
| `NONE` | 明确不给 | 空（报告、副本等处按姓名回落） |

**称呼池就是表里的称呼单元格**：所有非空、非 `NONE` 的称呼列都是池里的一条。权重按行分：
纯称呼行写在自己的 `nick_weight`（它没有昵称可加权），行内称呼默认等权 1、想让它更常被
借用就填可选列 `appellation_weight`；非正数不入池。称呼面向所有人中性，**不绑调性**——
同一条称呼可以被任何一行借用，所以它不需要出处，也不需要跟借它的昵称对上。

纯称呼行（昵称列写 `NONE`）是给「只像称呼、不像主页标题」的短词一个落点：`NONE | 阿枝`。
纯称呼行的称呼列也写 `NONE` 时，池里多一条**留空**条目，权重就是全局不给称呼的比例
（`NONE | NONE | 留空：她没给称呼 | 4.0`）。两者可叠加：留空条目管基线，行级 `NONE`
管例外。昵称权重非正的行整行停用，既不掷也不入池。

解耦的称呼只能用自己那一条的 `{N}`；要让称呼与昵称共槽（她叫 Rei 就被叫 Rei），写回
行内绑定。**行内绑定原样保留**，包括 `{1}` / `{1}` 这类自绑定——作者把称呼写成同一个
值就是要「她就被这么叫」，不是漏填，所以渲染后即使与昵称相同也不置空。只有从池里解耦
抽到的称呼才做撞名检查：那条本不是为她写的，渲染后与昵称相同则按空处理——被用账号名
称呼没有意义。称呼槽缺候选时，这一行按不给称呼处理，不回落到池。

**昵称权重写在每行**：一行一条、各带 `nick_weight`；带 `{1}`/`{2}` 的模板行按一条计权，
掷出后再填槽。掷昵称按 `nick_weight` 加权抽行，先抽行、后渲染，所以模板能产出的串
不受条目数限制，也不用按状态实时调概率——想改配比直接改表里的权重。

**`nick_note` 是给人看的列**：一行一句，写清这一行是什么——原句、哪个家族池、
覆盖了哪些原条目、为什么保留。它不参与抽取、不进渲染，旧表没有这列就按空注释读。
条目合并成池行之后，一条 `{1}{2}` 会摊开几十个昵称，光看 `nick` 已经看不出它替换了
哪些句子，来源与用法就落在这列上；读取侧只把它原样带在 `NickEntry.note` 里，
需要查表的人（自检、取材工具）直接取，不必再解析。

**注释头有四段**：`调性｜用心度｜族｜说明`。调性是抽取配额的依据；用心度是分类码
`1`/`2`/`3`，按族名机械映射（1=网络meme/短小网感/内容池，2=意象/裸人名/造词与符号，
3=其他），不打分、也不参与配额，取值见 `docs/tone.md`。族写这一行属于哪个池或哪一类（`事业`、
`纯名池·日式汉字：16 人`、`西式可爱×尾巴`），只描述内容来源与用心度归类。署名与否不单设
标记：族段自己说明（`纯名池`、`×尾巴`、`运营账号`），称呼要的核心词按行取。

解析侧对旧写法容错：外部组、旧包里的 `桶｜族｜说明` 按「首段不是调性名」识别，
调性与用心度留空算「未标」。配比统计用 `developer_tools/nickname_buckets.py`：
`--by tone`（默认）/ `--by effort` / `--by family`，`--targets` / `--check` 对目标。
注释仍然不参与抽取与渲染。

**昵称与称呼写什么、现在什么分布**：判据在 `docs/tone.md`（§1 四义、§2 调性、§3 用心度、
§7 现实度）；这一组的写法、目标配比与现状见 `docs/resources/mat_default.md`。本节只记表怎么读、
注释怎么标、称呼池怎么算。

**为什么身材 / 性格 / 新闻只能整组换**：这三张表共用一套角色状态坐标系——新闻表的
筛选列（尺寸档、三轴总体高低；旧表缺列时才由旧介入度/破坏性粗化）来自另外两张表产出的
状态，所以单表混搭会让筛选对不上内容。姓名与昵称不吃这套坐标系，但同样随组切换：资源设置里只占一个键
（`material_table`），切一次就整组换掉。

**缺席会回落**，所以只覆盖一两张表是可行的：组内缺哪个成员，就依次往下找
`data/packs/materials/<组>/` → 非 `default` 组再找 `.../default/`；全都没有就按空表处理，
不抛异常。取材表的选择行会标出哪些成员是回落来的。

**新闻怎么取一条**：`memorial` 命中当天生日或固定节日时直接取纪念条目；否则先按
`info_update_rate` 决定是否只抽通用条目（`size_category` 与 `axis_band` 都为空），再按
`size_category` 精确匹配和 `axis_band` 的高低档做粗档打分，取匹配分最高的候选并尽量避开
上次正文。空列视为通配；旧表缺 `axis_band` 列时用 `intrusion` / `destruction` 两列平均值
粗化出高/低（不低于 2.5 为高）。`text` 里的 `{name}` / `{nick}` 和 `substitute_1/2`
（逗号分隔、随机取一）是渲染用的，不参与筛选。碎片表不走这套筛选，只按权重抽行、按槽位填词。

## 8. 描述语料：`quips.csv` 与 `config.json`

描述风格目录里两件东西：`quips.csv` 存正文，`config.json` 存这一风格的配套声明。
正文按什么口吻写见 `docs/resources/quips_events.md`，本节只记文件形状与校验。

- **`quips.csv`**：列 `size_category, intrusion, destruction, text, style, step, summary,
  type, rating`，前四列必填。`size_category` 只有五个取值：`small` / `medium` / `large` /
  `huge` / `colossal`。每行一个条目，运行时按「尺寸档 + (介入度, 破坏性)」分组取用；
  `text` 里的类型标记（`[c:3:街道]` 这类）会从替换池里挑词填进槽位。旧两轴兼容报告
  按二维列选池并使用 `step`；`quips.csv` 仍供选池接口读取。三轴探索从
  `scene_descriptions` / `scene_notes` / `scene_csv` 读取动作短句和旁注，直接展示行动摘要，
  不从 `type`、`step` 或描述文字生成行动、伤亡或观测。
  `type` 是事件类型 id，登记处只有 `core/shallow_layer.py::EVENT_TYPES`（方向、默认强度、
  重复策略），资源侧只写引用；未登记按 `general` 零方向处理并告警，不猜方向。
  `rating` 是条目级展示分级，缺省 `general`。
- **`config.json`**：`schema` 是 `gg.quips.config/1`（也接受旧的 `gg.quips/1`），
  主体是 `custom_types`——`c` / `d` / `e` 三个自定义类型各自的 `name`、`subtypes` 细分、
  `allow_confusion`（是否允许邻近坐标混淆改选）。未知键原样保留；`schema` 比程序支持的
  版本新时拒绝编辑，提示先升级应用。

静态检查只有一套判据（`lint_style`），四层：**meta**（类型名称、细分、`allow_confusion`）、
**格式**（未知类型字母、空内容、非数字编号、游离括号、坏坐标键、未知占位符）、
**替换**（内容池是否可用、混淆能否走到）、**接缝**（候选词与模板在标记边界上的字形冲突、
同槽位形态是否一致）。命令行体检（`python developer_tools/quip_report.py`）和描述管理页
的「校验」按钮调的是同一个函数，结论不会分叉；两边都**一次只查一个尺寸档**——全量结论
长到读不动。

## 9. 选择态：现在用的是哪一份

「装了」和「在用」是两件事。选择态单独存在 `data/user/resource_settings.json`，资源中心
里改一下立即落盘，不用点保存：

| 键 | 管什么 | 缺省 |
|---|---|---|
| `selected_styles` | 参与生成的地标风格（多选） | `["chinese_mix"]` |
| `selected_quip_styles` | 参与生成的描述风格（多选） | `["events"]` |
| `material_table` | 当前取材表组（单选） | `default` |

两条会让人意外的规则：

- **同一维度互斥**：已选风格里只要有一条带注册地址，两栏风格列表就按那个维度筛——你换
  选另一维度的风格时，会顺手把不同维度的已选风格剔掉（地标风格先于描述风格决定维度）。
  没注册地址的风格不受这条限制。
- **空选有兜底**：地标风格全取消会自动回退默认风格；描述风格允许留空（那就只用通用旁白）。

世界包启用期间，它拥有的取材表会把 `material_table` 锁住（下拉变灰），世界设定与种子也会
在设置页锁上——这些值以包的清单为准。

## 10. 跨表身份：`Ref`

一条内容的稳定身份写成 `类型:容器/名字`，例如 `landmarks:chinese_mix/上海中心大厦`。
它只由**声明**（风格 + 显示名）算出，跟内存地址、注册地址都无关：复制一份对象照样算得出
同一条身份，改地址也不会把以前的账弄丢。

按 `Ref` 文本记账的表有三处：地标耐久、地址表、档案导出里的地标悬浮信息表。所以改地标
名字等于换身份（旧账不再对应），改地址不算。

## 11. 内部实现

- **一份声明派生所有出口**：类型、容器、字段、id 规则、上限、选择键全部来自
  `core/resource_spec.py::RESOURCE_TYPES`；路径定位、成员核对、界面可打包清单都从它算出来。
  新增一类资源 = 一份声明 + 一个 repo + 一处界面接入，不会出现同一份清单在多处各写一遍。
- **路径只有一个出口**：所有资源路径都从注册表模块拼，主文件的**写路径恒为自由目录**——
  编辑器不会把素材写进世界包。唯一的例外是显示名：启用中的包拥有该类型时，改名写的是
  包内那份信封，因为你说的是「这个包里的这份资源叫什么」。
- **坏文件不拦启动**：读表失败按空表处理；列表里的坏条目跳过并打印；`validate_resource`
  只产出诊断、不改文件，是否致命由调用方决定。读一份资源时也从不「顺手修好」它。
- **索引与诊断的现状**：索引在资源中心构建时刷新；资源校验与同步判定已实现但没有界面
  出口，目前只有自检在跑。
- **哈希的边界**：目录型容器的哈希会随目录里任何非信封文件变化——包括你放进去的草稿。
  取材表按整个组算，改昵称表也算内容改动。

## 12. 拓展用法

界面上没写、但实际成立的四件事，全部只动你的数据：

- **手写信封补元信息**：`author` / `version` / `status` / `tags` / `traits` / `language`
  界面上没有编辑入口，直接写进 `<id>.meta.json` 就行——索引会照单收下，界面取显示名时
  也读同一份信封。`status` 写 `published` 会被当成 `stable`。
- **只覆盖一两张表**：新建一个取材表组，只放 `news.csv`，其余四张自动回落到内置 `default`。
  也可以直接往 `default` 组里添文件，但那个目录只在首次启动时从发布包拷一次、之后不会再
  被覆盖，官方以后对内置组的更新也就进不来了——长期用还是自己建一组。
- **给挑战包加封面**：在 `.chal` 旁边放一张同名 `.png`（`<id>.png`），列表里就用它当图标。
  信封不管这张图，画坏了删掉即可。
- **手写一张话题表**：`data/packs/topics/<id>` 放一个 JSON 数组（形状与内置表相同，见
  [character/chat/lens.md](character/chat/lens.md) §10），资源中心就能选它打包；内置表导出的条目能原样
  导回。注意主文件不带后缀。

## 13. 参数表

作者要写的形状都在这里；副本方案自己的字段不重复，见 [dungeon/script.md](dungeon/script.md)。

<details>
<summary>各类载荷的字段与 CSV 列全表（照表填素材、核对表头时展开）</summary>

**地标风格 `landmarks`**（CSV 表头）

| 列 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | str | 必填 | 地标显示名，同一风格内唯一 |
| `size` | number | 必填 | 米；`vertical` 记高度，`horizontal` 记长度 / 宽度 |
| `dimension` | str | `vertical` | `vertical` / `horizontal` |
| `frequency` | str | `unique` | `unique` 独特地标 / `common` 常见地标 |
| `horizontal_type` | str | `length` | 仅 `horizontal` 有意义：`length` / `width` |
| `address` | str | 空 | 注册地址（见 [address_system.md](address_system.md)） |
| `address_mode` | str | 空 | 空 / `inherit` / `portable` / `exact` / `relative` |
| `scene_kind` | str | 空 | 三轴探索的现场形制，如 `楼房`、`塔楼`，留空按名称推断，`reference` 仅供换算 |
| `destructible` | str | 空 | 空 = 可破坏；`no` = 不可破坏（耐久恒为完好） |

**`frequency` 判的是「报告里有没有真的靠近它」**：`unique` 是报告语境中**确实观察到了物理
接近**的单个实体——她走到了旁边，量得到、碰得到，所以可以指认、登记地址、留下破坏痕迹；
`common` 是**借用数值的对照**，包括一切度量（平均直径、长度、视野）、假设与虚拟情境。所以
真正的分界不是「唯不唯一」，而是「这个量能不能不改动实体就量出来」：太湖只有一个，但
「太湖平均直径」是统计量，`common`；长江也只有一个，可要量它的长度得先把江拉直，而它拉
不直——「长江长度」同样只能是 `common`。反过来，尺寸只是估值的具体构筑物（跨海大桥、
冰雕主塔）仍是 `unique`，因为她真的站在桥下。

措辞跟着这个字段走：`common` 用定性说法（尚不足 / 相当于 / 完全超过），`unique` 才给
两位小数的倍数——只有后者是「量过」的。

三轴探索中，`scene_kind` 描述对象的形制，`frequency` 决定其常见或独特身份，`destructible` 控制耐久。
例如一座塔可写 `塔楼`，两地间的距离可写 `reference`。内置全球地标与极大尺度参照物均只供三轴换算。
地址伴随文件还可用 `environments` 把地址关联到 `templates` 中的环境模板。
配置示例见 `data/packs/landmarks/chinese_mix.addr.json`，字段和同址转向规则见[三轴探索的沙盒与报告](axis_scene.md)。

**`destructible` 管的是另一件事：物理上能坏，不等于叙事上允许坏。** 独特地标默认随报告扣
耐久（`残破` → 耗尽后不再入选），对建筑、桥梁是对的；行星、山脉、海沟这类实体往往必须
永远完整，给它写 `no` 即可。它只影响耐久这一路：地址、措辞、切到独特地标时「收着」的
性格调整都不变。

**描述风格 `quips`**（`quips.csv` 表头）：`size_category`（必填）、`intrusion`（必填，整数）、
`destruction`（必填，整数）、`text`（必填）、`style`、`step`（数值）、`summary`、
`type`（事件类型 id，缺省 `general`）、`rating`（内容分级，缺省 `general`）。
`config.json` 见 §8。

**取材表 `materials`**（五成员，均可缺席）

| 成员 | 列 |
|---|---|
| `names.csv` | `surname, ppm, name, name_ppm, last, last_ppm, sep` |
| `nicks.csv` | `nick, appellation, nick_note, nick_weight, substitute_1, substitute_2, substitute_3` |
| `presets.csv` | `name` + `height_ratio, leg_ratio, foot_length_ratio, arm_span_ratio, index_finger_ratio, palm_length_ratio, chest_width_ratio, thigh_diameter_ratio, forearm_diameter_ratio, index_finger_diameter_ratio, fingerprint_width_ratio, finger_gap_ratio, knee_height_ratio, ankle_height_ratio, stride_ratio`（`weight` 可选） |
| `personalities.csv` | `name, init_intrusion, depth_intrusion, init_destruction, depth_destruction, sensitivity, gravity, skip_base_prob, baseline_c, baseline_e, baseline_r, r_in, r_out, gamma, explore_depth, description`（`weight` 可选） |
| `news.csv` | `size_category, axis_band, memorial, intrusion, destruction, text, substitute_1, substitute_2, rating` |

性格表七个旧数值列会被夹进各自区间：`init_intrusion` / `init_destruction` 取 0～4，
`depth_intrusion` / `depth_destruction` / `sensitivity` / `gravity` 取 −5～5，
`skip_base_prob` 取 0～5；写超范围不会报错，只会被改成最近的边界。

三轴列（`baseline_c/e/r`、`r_in`、`r_out`、`gamma`、`explore_depth`）是探索主路径的心智模型，
由三轴路径读取：基线取 0～4.5，作者未定写 `none`（0 是合法基线，不能当哨兵）；
`r_in` / `r_out` 取 −3～3，`gamma` 取 0～1，`explore_depth` 取 −0.5～0.5，
缺省均为 0。旧表没有这些列时按上述缺省读取，不会整行跳过；`none` 基线闲置不回落。

内容分级 `rating` 出现在 `news.csv` / `quips.csv` / 副本触发器与固定文本上，取值
`general` / `suggestive` / `adult`，缺省 `general`。它只描述展示边界，不参与方向、
强度、重复策略或任何结算；未登记取值在校验器里告警，不改值。展示策略由设置键
`adult_content_display` 提供，关闭时报告与副本固定文本改用回退文本或中性占位，
聊天只在系统提示追加生成约束；这些替换都不消费随机数、不改写存档。

**话题表 `topics`**（JSON 数组，一个条目一个话题类型）：`id`（必填）、`label`、`coord`
（必填，三分量：好感 / 紧张 / 状态）、`radius`、`prompt`、`focus`、`frame`、`opens`、
`denies`、`budget`、`disclosure`（默认 false）、`tags`、`priority`（默认 0）、`cooldown`
（默认 0.0）、`virtual`（兜底视角，默认 false）。

**小游戏 `minigames`**（`manifest.json`）：`id`（必填，且要与目录名一致）、`name`（必填）、
`backend`（目前只有 `py`）、`entry`（默认 `game.py`）、`params`（参数声明列表）。

**行为包 `behaviors`**：目录内的 `.py` 就是全部内容，没有清单；包名要能当 Python 标识符。

</details>

## 14. 官方资源

随程序一起给出去的内置素材（都在 `data/packs/` 下，发行版首次启动时就位）：

官方包的信封要把名片填全：`title` 是界面显示名（不填就只剩 id），`author` 署名，`status`
置 `stable`（随程序发布、可直接选用），`version` 跟随 `paths.APP_VERSION`——发版时与程序
版本一起改，别另起一套资源版本号。`title` 与 `version` 都不进 `content_hash`，改它们不算
内容改动，已下载的包也不会因此被判成「本地改过」。

| 类型 | id | 一句话 |
|---|---|---|
| 地标风格 | `chinese_mix` | 中国地标（36 条常见 + 24 条独特），注册在维度 `RW`，一级分腹地/西部/东北/南海四区，独特地标按「一级大区 → 省份或大城市 → 通用地理片区」申领子地址（同片区可容纳多个地标），也是地标风格全不选时的回退 |
| 地标风格 | `world_free` | 全球地标（46 条，全为常见地标），不申领地址、不做地域分区，只作换算参照；选装，不改默认选择 |
| 地标风格 | `extension` | 从卡门线到地球直径这类极大尺度条目，适合当换算参照物 |
| 描述风格 | `events` | 事件式叙述，三套自定义类型（接触形式 / 身体 / 后果）都用上了，描述风格缺省选它 |
| 取材表 | `default` | 姓名 / 昵称 / 身材 / 性格 / 新闻五张表齐全，同时是所有组缺席成员的回落目标 |
| 行为包 | `imperial_units` | 把长度显示换成英制的示例包（内部仍按米算，只改显示） |
| 副本方案 | `default` | 内置默认方案，不可打包、不可删除 |
| 小游戏 | `escape_giantess` / `reaction` | 「逃离巨大娘」（按关卡推进）与「点击反应」（打满目标命中数） |
| 话题表 | `default` | 没有对应文件，指向代码里的内置话题表，永远可打包 |

## 15. 作者须知

<details>
<summary>写素材之前值得知道的契约（改到类型声明、路径或信封时对照）</summary>

1. **类型声明是唯一真相源**：容器、主文件、字段、id 规则、打包上限、选择键都在
   `core/resource_spec.py::RESOURCE_TYPES`。改表头前先看那里，别按本页抄第二遍。
2. **id 不可改**：界面的「重命名」只写显示名；要换 id 只能新建一份再搬内容。id 不只出现在
   路径里，还写进世界包清单、设置项与 `Ref` 记账。
3. **信封三条硬规则**：字段全可选、读侧补默认但不写回；未知字段原样保留；不可读容器
   （`opaque`）必须外挂信封。
4. **改名不算内容改过**：`content_hash` 只算载荷；所以显示名可以随便改，`set_title` 是
   改名的唯一实现。
5. **整组才是「一份」**：取材表身材 / 性格 / 新闻三张共用坐标系，不能单表混搭；姓名、
   昵称与碎片表不吃坐标系，但同样随组切换。缺席回落不等于可以乱配。
6. **校验只报不修**：`validate_resource` 给诊断，不改文件、不决定是否阻断；读侧遇到坏条目
   一律跳过并打印，不让一条坏数据拖垮整类资源。
7. **守卫**：`python tests/run_checks.py check_resource_spec check_resource_settings check_resource_display`；
   改语料或取材表再加 `check_quip_lint check_quip_repo`。

</details>

## designs 目录

<details>
<summary>designs/ 全目录（wiki 地图）</summary>

**机制目录**

- **dungeon/**：[README](dungeon/README.md)（全景）·
  [script](dungeon/script.md)（章节与触发器字段）·
  [prompts](dungeon/prompts.md)（提示词与上下文）·
  [characters](dungeon/characters.md)（人物表与账本）·
  [voice](dungeon/voice.md)（对话语音）·
  [admission](dungeon/admission.md)（进入准入）·
  [scene](dungeon/scene.md)（地点与参照物）·
  [minigame](dungeon/minigame.md)（小游戏）·
  [components](dungeon/components.md)（显示组件）
- **character/**：[README](character/README.md)（全景）·
  [evolution](character/evolution.md)（介入度 / 深度 / 行动点）·
  [time](character/time.md)（载入与在线闲置 / 作息 / 导出）·
  [chat](character/chat/README.md)（话题与好感 / 紧张度）·
  [lens](character/chat/lens.md)（信息视角细节）
- **behaviors/**：[README](behaviors/README.md)（玩家向）·
  [dev-guide](behaviors/dev-guide.md)（行为包开发）· 钩子契约四篇
  （[logic](behaviors/hooks-logic.md) / [report](behaviors/hooks-report.md) /
  [character](behaviors/hooks-character.md) / [chat](behaviors/hooks-chat.md)）·
  [example-imperial](behaviors/example-imperial.md)（示例包）
- **world_packs/**：[README](world_packs/README.md)（玩家向：启用 / 切换 / 删除）·
  [author](world_packs/author.md)（制作与清单）

**单篇**

[地址系统](address_system.md) · [报告生成](report_selection.md) ·
[资源与包体系](resources.md)（本页） ·
[挑战包](challenges.md) ·
[剧本编辑器](scenario_editor.md) · [界面双模式与外观](ui_modes.md) ·
[身材剪影](body_preview.md) ·
[更新检查](update_check.md)

</details>
