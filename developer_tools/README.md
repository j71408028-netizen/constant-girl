# developer_tools/ — 人工检查的快捷工具

`developer_tools/` 是**查看资源与行为改动所造成影响的快捷工具**。改完一份资源包（地标 /
描述 / 副本 / 小游戏）或行为包，不必真去开局或进副本，用这里的工具就能把改动的效果直接
摆到眼前：起个小服务刷新看渲染、在独立窗口单跑一个小游戏、对语料跑一次体检、把演化模型
批量模拟出图。

仓库里放开发期脚本的地方有三个，分工如下：

| 目录 | 是什么                                                         | 与离线守卫的关系 |
|---|-------------------------------------------------------------|---|
| `tests/` | **常驻自检**：守卫 / 行为 / GUI 冒烟，`python tests/run_checks.py` 自动发现 | ✅ 就是门禁本身 |
| `scripts/` | **可复用工具 + 已落地归档**：真窗口回归、无头模拟、数据迁移、一次性探针留档                   | ⚠️ 不提供自检项，但源码仍被**静态扫描** |
| `developer_tools/` | **人工检查的快捷工具**：看资源包 / 行为包改动的效果                               | ❌ 被三个离线守卫整体排除 |

判据：**「能一眼看到资源 / 行为改动效果」的就放这里**——改完东西反复想"看一眼对不对"的
预览 / 体检工具。一次性用掉就完事、只留档不复用的，去 `scripts/`（例：`scripts/dpg_probe/`）。
注意两边**都不是** `run_checks.py` 的检查项，但 `developer_tools/` 被 `check_entrypoints` /
`check_import_graph` / `check_scenario_naming` 一致排除，而 `scripts/` **不排除**——往
`scripts/` 放东西要守那三个守卫的规则，见 [`scripts/README.md`](../scripts/README.md)。

## 面向谁 / 现状

改动的来源不只有核心开发者：**描述风格与小游戏的改动都可能来自资源开发者**，他们改完也要
有个地方立刻看效果。这些工具当前的开放程度并不一致：

**三轴工具的口径**：内核已收敛为唯一采纳配置（RHC），`evolution_dump.py` /
`axis_calibration_dump.py` / `axis_personality_report.py` 对外一律固定走该配置，
命令行不提供 `off` / `abs` 对照臂开关——那是对外造成认知负担的调参实验分支。
内核开发期需要同口径对照时，直接在 Python 里引用 `evolution_dump.RHC_PRESETS`
字典（`on` / `off` / `abs`），证据链保留在代码里但不进 `--help`。三轴工具目前
整体偏向**内核调参**而非资源创作：`axis_personality_report.py` 面向取材表性格
创作勉强可作资源侧入口，另两个是内核探针；模型尚未证明稳定前先按此定位，不把
调参臂当作对外能力宣发。

| 工具 | 对应的改动 | 现状 |
|---|---|---|
| `quip_report.py` | 描述风格（quip 语料） | ✅ 描述风格改动可能来自资源开发者，直接可用；判据与主程序描述管理页的「校验」按钮是同一套（`services/exploration/quip_lint.py`）。人改语料用界面更快，脚本与本机 Agent 走 `--json` |
| `quip_draft_bench.py` | 描述素材草稿（出题 / 写 / 收卷 / 校正） | ⏸ **暂停使用**——工具本身没坏，是它编码的口径与下版本的描述重构冲突：出题把着重部位 / 动作类型 / 表现手法 / 视角 / 可接触范围压进同一段，写手照着填就会给每条都凑齐几处交代；压手法、压字数都只是把腾出的空间转给破坏、心理与旁人。已有语料照用，体检语料走 `quip_report.py`。题材数据与两栏口径仍在 `quip_profiles/`，按存档读，不再往里扩写 |
| `minigame_preview.py` | 小游戏 | ✅ 小游戏改动可能来自资源开发者，直接可用 |
| `archive_preview.py` | 角色档案导出 | ⏸ **HTML 档案模板暂不开放**——当前只服务核心开发者调模板，尚不作为资源开发者的扩写点 |
| `evolution_dump.py` | 演化模型 | ✅ 可加载行为包（`--pack` / `--world`）——不用建世界包、不用开局，直接看行为包对演化的覆盖效果；不指定包时只反映核心演化模型自身的改动 |
| `behavior_hooks_report.py` | 行为包钩子 | ✅ 写行为包前先看一眼：按 scope 列出全部可覆盖目标（细度 / 层级 / 签名 / 常量默认值），`--json` 给机器可读目录；`evolution_dump.py --list-hooks` 同一入口 |
| `nickname_report.py` | 昵称表（配比 / 手感 / 碰撞） | ✅ 三个昵称工具已合一。改完昵称表的权重 / 槽位后，用子命令看三件事：`buckets` 按调性 / 用心度 / 族看配比，`preview` 连抽看真实昵称，`collision` 看反复抽取的重复与近似重复。共用 `NameRepo` 口径，`--json` 机器可读；旧命令名 `nickname_buckets.py` 保留为兼容入口 |
| `address_registry_preview.py` | 地址注册表（两级视图 / 邻接 / 风格注册） | ✅ imgui 节点编辑器一次只画两级：上一级作彩色框、下一级作节点，维度不画、父子不连线；`--depth` 切换层级，`--style` 聚焦某风格的注册地址，节点与框可拖拽、同一地址跨层级共享坐标并保存，便于手动对齐真实地理，`--check` 无显示器也能核对统计 |

## 命名：`<领域>_<输出>.py`

文件名 = **检查领域** + **运行输出**，下划线相连。输出固定四类，它决定工具「怎么把结论
交给你」——也决定要不要落盘：

| 输出类别 | 后缀 | 形态 | 落盘 |
|---|---|---|---|
| 打开预览 | `_preview` | 起窗口 / 起本地 HTTP / 控制台交互，人眼看、可实时刷新 | 无 |
| 控制台工作台 | `_bench` | 控制台交互 + 反复产出素材：出题、写、校验、落盘 | 写 `_out/`（或用 `--csv` 指定） |
| 简略报告 | `_report` | 往 stdout 打结论（可 `--json`） | 无 |
| 详细产物 | `_dump` | 出文件：PNG / md / txt / dmp / json | 写 `_out/` |

| 工具 | 领域 | 输出 | 用途 |
|---|---|---|---|
| `archive_preview.py` | 角色档案导出 | 打开预览 | 改 `services/character/archive_export.py` 后起个小服务，F5 即用最新代码重渲染角色档案 |
| `minigame_preview.py` | 小游戏舞台 | 打开预览 | 不进副本，直接在独立 imgui 窗口跑一个小游戏；帧时钟 / 输入层 / 纹理上传与副本同一套 |
| `quip_report.py` | quip 语料 | 简略报告 | 检查 `data/packs/quips/<风格>/` 的 `quips.csv`、`config.json` 类型 meta、标记格式、单条文本排版，以及类型替换的**组合级语法风险**并双向溯源。**一次只查一个风格的一个尺寸档**。判据全在 `services/exploration/quip_lint.py`——主程序描述管理页的「校验」按钮走同一个 `lint_style`，本脚本只负责读盘与呈现。缺省文本只出结论（一条一行，组合级问题附缩进溯源链）；meta 表与语法统计这类调判据用的详细视图只在 `--json` 里。不带风格跑命令会列可选分组（每档的坐标/条目/标记数），加 `--json` 给机器读的同一份清单 |
| `quip_draft_bench.py` | 描述素材草稿 | 控制台工作台 | ⏸ **暂停使用**（见上；以下是它当时的用法，只作存档）：按隐坐标轮换场景卡出题、校验、落盘，事后可人工校正坐标。**一次只做一个观测等级**：目标跨等级直接报错，`--band` 挑一个（等级内部自洽，跨等级写出来的东西事后按坐标改不回来；一个等级约 20~100 条，正好是一次写的上限）。**每级 14 格**：(1,4)、(4,1) 两根轴的端点互相否定、不存在；写哪几格看 `status` 的缺口，用 `--cell 档位:主轴:副轴` 指定。三种写手走同一管道：`write` 人逐条写、`draft` AI 生成后人工逐条裁决、`fill` agent 无人值守（带失败原因重试）；`prompt` 只出提示词不调 API。AI 的两条路一次调用写一组（`--batch`，默认 3 条相邻的卡），**组内着重部位、衣着姿势、动作类型、可接触范围全部固定，只有表现手法与视角逐条轮换**——批内不必反复重建同一个身体姿态，某条不对也能分清是部位还是手法的问题；**一次运行里每写完一批就换下一个部位**，所以同一个格能在一轮里覆盖池中的多个部位。要让所有批都用同一个部位用 `--part N`，`--seed` 默认每次随机。题面形态（着重部位 · 动作类型 · 表现手法 · 视角 · 可接触范围）与各字段含义见 [`quip_profiles/README.md`](quip_profiles/README.md)。题材数据在 `quip_profiles/`，`--profile` 切换；判定口径随 profile 走。**字数严进宽出**：题面只报 `text.min~max`，收卷按 `text.slack`（默认 15%）两头放宽，只拦明显压不够或写散了的条目。**题面针对 DeepSeek 调过、也只在 DeepSeek 上验过，尚未完全稳定**：一到两成条目仍要人手改（主要是破坏用词、字数不足），个别批会整格被模型的自我检查污染，破坏性 2 与 3 的边界仍会飘。换后端要重看题面；别一次跑满整档，先跑一格看 |
| `behavior_hooks_report.py` | 行为包钩子 | 简略报告 | 把 `runtime.catalog()` 按 scope 分组打到 stdout（细度 / 层级 / 签名 / 常量默认值），可 `--scope` 过滤、`--json` 机器可读 |
| `lens_preview.py` | 聊天话题视角 | 简略报告 | 改完 `services/chat/topic_kinds.py`（类型定义）或 `topic_lens.py`（字段目录）后，对真实存档逐类型打印"此刻给 AI 的信息"，附取用/挡掉账本；`--kind X --full` 可看整份系统提示词，`--out` 另存到 `_out/lens_preview/` |
| `chat_session_preview.py` | 聊天会话 | 打开预览（控制台） | 在控制台里跟角色**实际聊天**，每轮打印视角账本（取用/挡掉/预算）、话题变化、属性与原始 JSON；`/topic` 锁定类型、`/attitude` 验证隐藏介绍门槛、`/reroll` 同前提重掷。默认在 `_out/` 沙盒里聊，**不写 `data/`** |
| `evolution_dump.py` | 演化模型 | 详细产物 | 演化模型二阶退化模拟（**默认性格表**，可 `--pack` / `--world` 加载行为包），出 PNG 与 `report.md`；需要 matplotlib。三轴模式固定走内核采纳配置（无对照臂开关） |
| `axis_continuity_report.py` | 三轴生产采样 | v3 请求明细和分组统计 | 临时档连续探索与每次重载配对，按地址、身高、种子和供点方式分组。`--tag baseline` 关闭小物件下限，默认 `current`，可用 `--steps`、`--people` 缩小矩阵。`--probe` 单跑空池、无地址、切换描述风格和连续返还 |
| `axis_scene_report.py` | 三轴现场沙盒 | 路线明细和机制对照 | 按身高和现场汇总地物、反应、示人方式，路线明细记录换姿次数。固定可选集与放开路线分别去掉深度或回应对偏移的作用，复核遮挡、旧区、地标归属和跨维度费用 |
| `axis_calibration_dump.py` | 三轴标定探针 | 详细产物 | 每角色输出三轴去预热均值、基线处代表事件在 natural / exclusive 下的 `applied_effect`、符号保真率 / 余弦 / 综合偏角 / 场偏角 / 反馈偏角，以及 `exclusive` 单轴一致性；固定走内核采纳配置；`--only`、`--seeds`、`--steps`、`--warmup`、`--profile` 可选；写 `_out/axis_calibration_dump/` 的 `report.md` 与 `metrics.json` |
| `axis_personality_report.py` | 三轴性格表 | 简略报告 | 面向取材表性格创作的三轴体检：① 参数体检（合法域、语义提示、基线静态读数、重复行、取材表角色介绍对照）；② 角色**微观反应**——在基线与长时轨迹抽样坐标上逐条跑代表事件（`AXIS_EFFECTS` 去零池），输出基线处 natural / exclusive 的 `applied_effect` 与翻号标记，以及符号保真 / 综合偏角 / 场偏角 / 反馈偏角 / `exclusive` 单轴一致性（探针同 `axis_calibration_dump.probe_role_reactions`）；③ **长时分布结论**直接调用 `evolution_dump.axis_long_run_distribution`（默认 400 步、种子 20260919、AP 档 `ap_moderate`、固定 RHC 采纳配置；`--steps/--seed/--profile` 可调），取去预热均值、有符号偏移、占用格/熵、末段贴边率、破坏变化与退化检测，不另立长时指标。只读影子表（`axis_personalities.get_row`）与取材表描述、不写盘；逐行写回接口 `axis_personalities.save_row` 已预留（不接 CLI）；`--json` 机器可读，`--strict` 有警告即退出 1；缺 matplotlib 时仍输出参数体检并提示微观/长时未运行 |
| `nickname_report.py` | 昵称表 | 简略报告 | 三个昵称工具合一，共用 `NameRepo` / `CreationService` 口径（按 `nick_weight` 加权有放回抽行 + 填槽）。不带子命令时按旧行为跑 `collision`：行级 / 文本级 / 归一化有效池、生日曲线（理论 + 蒙特卡洛）、归一化与序列相似度近似对，`--json` 机器可读。`buckets` 按调性 / 用心度 / 族统计权重配比与供水比，`--appellation` 附称呼池报告；`preview` 连抽看真实昵称与重复标记（`-c` 只抽一次出统计）。缺省只打 stdout，不落盘。`nickname_buckets.py` 是 `buckets` 的兼容入口，命令名被 `tone.md` 等正式文档引用 |
| `address_registry_preview.py` | 地址注册表 | 打开预览 | imgui 节点编辑器按两级视图展示：`--depth 2`（默认）一级地域作彩色框、二级地域作节点，`--depth 3` 二级作框、三级作节点，`--depth 1` 只画一级；维度不画、父子不连线，只留节点级声明（蓝=`adjacent`、绿=`same`、暗红=未生效）。二 / 三级只画邻域：以中心框为起点沿该层生效声明图走两跳（与距离计算同口径），可达的框及其子节点才进画布；一级画全图。侧栏「邻域中心」或 `--center RW-CN1-Shanghai` 切中心，侧栏单选可切换层级，节点与框可拖、坐标按地址共享中心点存 `_out/address_registry_preview/layout.json`（`_format=4`：`points` 规范中心 + `sizes` 用户拖宽的框尺寸；三个视图按 1 / 3 / 9 缩放，框按自身宽高反算左上角，子对象随之重排），便于手动对齐真实地理；旧版坐标会自动迁移。默认读缓存，`--registry` 可指向 Gist body；`--style` 聚焦某风格的注册地址及其祖先框；`--check` 不开窗，打印节点 / 声明 / 风格注册统计与同址组 |

## 产物统一写 `_out/`（整目录不入库）

落盘产物都进 **`developer_tools/_out/`**，按工具分子目录：

| 子目录 | 来源 |
|---|---|
| `_out/evolution/` | `evolution_dump.py`（`--out` 可改写别处；带 `--pack` / `--world` 时嵌一层 `pack_<名>/`，与基线目录并排对比） |
| `_out/axis_calibration_dump/` | `axis_calibration_dump.py`：`report.md`（角色摘要 + 基线代表事件明细）与 `metrics.json`（同数据的机器可读版） |
| `_out/lens_preview/` | `lens_preview.py --out <文件名>`（不传 `--out` 时只打 stdout） |
| `_out/chat_session_preview/` | `chat_session_preview.py`：`sandbox/<角色ID>/` 是会话用的数据副本（档案 + 聊天记录，`--fake` 另开 `sandbox_fake/`），`logs/` 存放 `--log` 写出的会话记录 |
| `_out/quip_draft/` | `quip_draft_bench.py`：默认 CSV（`<profile>.csv`）、`write` 存的草稿 `drafts-*.jsonl`、`plan --out` 的题面 |
| `_out/address_registry_preview/` | `address_registry_preview.py`：`layout.json`（`_format: 4`：`points` 为跨层级共享的规范中心，`sizes` 为手拖保存的框宽高，视图缩放 1 / 3 / 9；编辑器自带 ini 已关闭，避免两套状态打架） |

好处：根 `.gitignore` **一行**就够（`/developer_tools/_out/`）——新增工具无论写多少种后缀
的产物都不必再动忽略规则。`_out/` 本身不入库，克隆后不存在，首次运行时由脚本自动创建
（`evolution_dump.py` 靠 `--out` 目录的 `mkdir(parents=True, exist_ok=True)`）。

**预览 / 报告类工具不落盘**：`archive_preview.py` 只起 HTTP 服务、`quip_report.py` 只打
stdout，都不产生需要排除的文件。例外是 `chat_session_preview.py`：它需要一份可写的
数据副本才能真聊，默认把档案复制到 `_out/chat_session_preview/sandbox/`（仍在 `_out/`
之内，不碰 `data/`），`--data-dir` 才会改用别处。

`_bench` 本来就是产出工具，落盘是常态：`quip_draft_bench.py` 默认写
`_out/quip_draft/<profile>.csv`，要读写仓库里的现成语料必须显式 `--csv`。

## 新增文件请照这 8 条

1. **文件头必须有模块 docstring**：第一行一句话说清"这是干什么的"，接着写**可直接复制
   的用法**（含 `python developer_tools/xxx.py` 全路径）、产物落在哪、有什么前置条件
   （依赖 / 需要显示器 / 会读哪些数据）。
2. **命令行用 argparse**，`--help` 能看全用法。纯探针可以不收参数，但 docstring 里得写清
   怎么跑、预期看到什么。
3. **不依赖 CWD**：仓库根用 `Path(__file__).resolve().parents[1]` 或 `paths.py` 定位；
   产物**一律写 `_out/<工具名>/`**，别在仓库根或脚本目录撒文件。
4. **打印中文时建议显式 UTF-8**：Windows 控制台与重定向管道的默认编码不一致，多行中文
   输出容易出现乱码。`quip_report.py` 在模块开头加了
   `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`，照抄即可（仓库其余部分
   没有这个习惯，所以这条是「建议」而非「必须」）。
5. **只读用户数据**：`data/` 是用户数据区（见 `docs/architecture.md` §2.2），这里的工具
   不写它——要落文件就写 `_out/` 或系统临时目录。清理产物用
   `shutil.move(..., tempfile.mkdtemp())`，**不要 `rm`**。
6. **不加运行期依赖**：只用 `requirements.txt` 里已有的（`imgui_bundle` / `Pillow` / …）。
   确实需要私有依赖（如 `evolution_dump.py` 的 matplotlib）就在 docstring 里写明，并在
   import 处给一句可读的安装提示，而不是抛原始 `ImportError`。
7. **命名**：顶层工具叫 `<领域>_<输出>.py`（`quip_report.py`，不要 `check2.py`；后缀只准
   `_preview` / `_bench` / `_report` / `_dump` 四种）。`_preview` 是「看效果就走」，`_bench`
   是「反复出题—写—校验—落盘」的工作台，两者都不改变用户数据。带下划线前缀的特殊集合（如 `scripts/dpg_probe/`
   的 `_probe_*`）另有自己的约定，写在它那一侧的 README 里。
8. **要长期维护的判定逻辑搬进 `services/` 或 `tests/`**：这里可以"很笨"，但别让门禁反过来
   import developer_tools。描述语料的判据在 `services/exploration/quip_lint.py`（命令行与
   主程序共用），回归在 `tests/check_quip_lint.py`，已挂 `tests/run_checks.py`——新增检查项
   请改那两处，不要在本目录再养一份只在命令行生效的判定。

## 入库范围

入库的是**脚本本体**与 `quip_profiles/` 里的样板。不入库的两类（规则见根 `.gitignore`）：

- `_out/`（整目录；目前只有 `evolution_dump.py` 的 PNG / md 与 `quip_draft_bench.py` 的 CSV / jsonl）
- `quip_profiles/*.json` 中除 `template.json` 以外的题材数据（一个题材就是一位作者的口径，各写各的）

`__pycache__/`、`*.pyc` 全局已忽略。

## 附录：现有文件的 module docstring 覆盖

规范第 1 条是硬要求，本目录的 `.py` 目前 **全部有模块 docstring**，新增文件请保持。
核对方法：

```bash
python - <<'PY'
import ast, pathlib
for p in sorted(pathlib.Path("developer_tools").rglob("*.py")):
    if "__pycache__" in str(p):
        continue
    if ast.get_docstring(ast.parse(p.read_text(encoding="utf-8"))) is None:
        print("无 docstring:", p)
PY
```

## 已迁出的东西

`dpg_probe/`（DPG 原生崩溃的一次性调查留档）2026-10-08 起搬到
[`scripts/dpg_probe/`](../scripts/dpg_probe)——它自述「只存档不复用」，既不是资源 / 行为改动
的入口、也不会反复拿来"看"，不符合本目录的判据。其产物随之落 `scripts/_out/dpg_probe/`，
说明见 [`scripts/README.md`](../scripts/README.md)。DPG 专属的 5 支探针已在 2026-11-09
随 `dearpygui` 依赖移除一并删除，只留通用的 Windows 原生崩溃工具。

`quip_filler.py`（旧「描述填充」GUI）2026-08 起曾在本目录，随目录清理删除。它的 GUI 部分
**没有恢复**：选题、AI 提示词组装、响应容错解析、保存前校验这四件事已经并进
`quip_draft_bench.py`（`draft` / `fill` / `prompt`），且不再依赖 customtkinter。
`quip_profiles/` 是纯数据目录，不是工具，不受「`<领域>_<输出>.py`」命名约束。其中只有
`template.json`（通用起点，从作者本机的 `giantess.json` 复制）入库；具体的题材数据各人写各人的，
已在根 `.gitignore` 里排除。档位的名字与区间（`small`…`colossal`）由主程序
`core/logic/sizing.py` 定，profile 只填每档的 `can` / `anchor` / `limits`，`doctor` 会与主程序比对；
写哪几档随题材，缺档位不报错，只提示。

`nickname_preview.py`（手感预览）与 `nickname_report.py` / `nickname_buckets.py`（碰撞 / 配比）
2026-12 合并为 `nickname_report.py` 的三个子命令 `preview` / `collision` / `buckets`，统一注释头
解析与 `NameRepo` 口径。`nickname_buckets.py` 保留为薄封装——命令名被 `docs/tone.md` §6、
`docs/designs/resources.md`、`docs/resources/README.md` 引用，参数不变，实现全在主文件。
`quip_pool_report.py`（槽位池交叉填充）曾短暂加入又撤回：当前语料虽有槽位标记，但槽位体系正在
随描述重构调整，先不单列工具；需要时按 `quip_report.py` 的 lint 结论直接读 `quips.csv`。
