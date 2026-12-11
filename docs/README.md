# docs/ 入口

> 这个目录放的是**面向非特定读者**的说明文档。
> 找东西先看下面两节：先按「我是什么身份」找去向，再看四条准入判据决定「新文档该不该放这」。
>
> 副本是仓库内的**逻辑子项目**（引擎核心 + 窗口运行时 + 宿主集成），
> 不是普通功能页；同仓库、同版本，不单独发版，文档即
> `dungeon_engine.md`（引擎）与 `dungeon_window.md`（窗口与自动化）。

## 什么能进这里

只放面向**非特定**玩家 / 资源开发者 / 代码开发者 / 维护者的通用说明。四条判据：

| # | 情况 | 去哪 |
|---|---|---|
| 1 | 面向非特定的某类读者、内容通用 | ✅ 本目录，按读者分组 |
| 2 | 某个部件自己的贡献指南 | ✅ 留在那个部件（`scripts/`、`developer_tools/`） |
| 3 | 为**某一次**改动写的交接稿 / 给 Agent 的说明 | ❌ 不入库，本地留存 |
| 4 | **某个特定风格**的创作工作流 | ❌ 不入库（步骤随风格而异，写下来只对一种风格成立） |

判据 3 的边界：描述**一次特定改动**（而不是一类读者的通用知识）的文档，正文只在本地留存，
其**结论**若要长期成立，应写进对应的现状文档。

## 我是谁 → 从哪开始

| 你是 | 先读 | 再读 |
|---|---|---|
| 玩家 | [`../README.md`](../README.md)「快速开始」 | [`designs/README.md`](designs/README.md) |
| 想理解程序整体为什么这样设计 | [`design_philosophy.md`](design_philosophy.md)（常驻的她 / 观测面 / 不做什么） | [`tone.md`](tone.md)（官方资源的调性基准，这一篇的姊妹篇）、[`designs/README.md`](designs/README.md)（机制全景） |
| 写界面文案 / 提示词 | [`terminology.md`](terminology.md) | [`designs/README.md`](designs/README.md) |
| 写名字 / 昵称 / 称呼 / 描述风格 | [`tone.md`](tone.md)（定调：官方资源的调性基准） | [`resources/README.md`](resources/README.md)（具体资源的写法与现状：`mat_default.md` / `quips_events.md`） |
| 查某份官方文本资源现在是什么状况 | [`resources/README.md`](resources/README.md) | [`designs/resources.md`](designs/resources.md)（字段、回落与校验） |
| 在 Linux / macOS 上跑 | [`platforms.md`](platforms.md) | 根 [`../README.md`](../README.md)「平台支持」 |
| 做资源包 / 世界包 / 小游戏 | [`designs/README.md`](designs/README.md) | [`designs/behaviors/dev-guide.md`](designs/behaviors/dev-guide.md) |
| 写副本方案 / 改副本引擎 | [`designs/dungeon/script.md`](designs/dungeon/script.md)（方案作者）；[`dungeon_engine.md`](dungeon_engine.md)（改引擎） | [`dungeon_window.md`](dungeon_window.md)（改窗口） |
| 改代码 | [`architecture.md`](architecture.md) | [`dungeon_engine.md`](dungeon_engine.md)（改副本时） |
| 发版 | [`release.md`](release.md) | [`release.md`](release.md) §9（v1.0.0 之后直接进 2.0 线） |

## 约定

1. 文档平铺在本目录，机制类收在 `designs/`、文本资源的写法与现状收在 `resources/`；
   两组的 README 分别是组内入口。
2. 现状文档只写「现在是什么」；历史不进仓库（蒸馏后留在 git 历史），现状文档里
   只留结论，不展开叙述。`resources/` 各页末尾的「沿革」不算历史：只记改过判法的
   事与原因，一行一条，不写日期与轮次。
3. `designs/` 按**机制目录式**组织：机制目录的 `README.md` 是全景页，细节页从那里
   进入；未拆分的机制仍是单篇，前半全景、后半开发事项（详见该组 README）。
4. 新增文档前先过上面四条判据；跨组引用用相对链接，别复制正文。
5. `designs/` 与代码**单向引用**：机制页写明对应的代码符号便于对照；反过来，代码
   注释不指向 designs 页——wiki 是面向读者的说明文，不保证与代码逐步同步。代码
   注释要自述「这是什么机制的哪一部分」，需要给出处时指向代码符号（常量、函数、
   模块）。守卫见 `tests/check_docs_links.py`。
