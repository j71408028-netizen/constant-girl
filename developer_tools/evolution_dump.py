"""演化模型退化模拟脚本（三轴 2.x 影子验证 / 旧两轴二阶退化，``--model`` 切换）。

``--model axes``（默认）——三轴状态模型（接触/示人/俯视 + 派生破坏）：
性格读 ``developer_tools/axis_personalities.py`` 的影子表（机械迁移 + 人工微调），
模拟走 ``StateService`` 五个三轴门面；报告步进按报告事件试跑（占步数 50%：
旧臂 ``--report-arm channel`` 走读出位 + 性格增益、``vulgar`` 走庸俗期待固定向量，
均叠加 AP 通道并每条实时扣 AP；新臂 ``simple_add`` 接沙盒地标事实简单加算、
``rhc`` 接沙盒场景机会 -> 选择/结算/评价 -> 原解析 RHC，二者共用同一沙盒场景序列），
副本/地标事件仍用占位向量（非真实语料），mode 按 25% 取 exclusive。
退化口径：NaN/Inf、坐标越界、坐标贴边/静止、派生破坏不可复算。
这是设计稿 §8.1 的影子验证，**不接游戏调用侧**。

``--model old``——旧两轴模型：对**默认性格表**预设持续模拟各类行为
（报告步进、地标切换、副本演化、闲置衰减、离线恢复、负向演化），追踪介入度/破坏性
与二阶量（步长、策略值），检测步长发散/坍缩、坐标贴边、步长符号振荡、坐标静止、NaN/Inf。

预设只取性格表：

- old 模式读取材表组的 ``personalities.csv``（``--table``，默认内置组
  ``data/packs/materials/default``）；
- axes 模式读 ``developer_tools/axis_personalities.py`` 的影子表默认性格部分。

用 ``--pack`` / ``--world`` 可把**行为包**加载进进程内行为运行时后再模拟，用来直接查看
行为包对演化的覆盖效果（不必开局、不必先建世界包）：

- ``--pack <名>``：开发副本 ``data/packs/behaviors/<名>``；
- ``--pack <目录/文件>``：任意行为包目录（或单个 ``.py``）——包还在别处开发时用；
- ``--world <id>``：已部署世界包 ``data/worlds/<id>`` 声明的行为包（与游戏同一加载路径）。

能力边界（报告里也会写明，别把它当成 bug）：副本演化主体公式
``dungeon/rules.py::EvolutionRules.evolve_attributes`` **没有**行为钩子，副本路径只通过
注入的 ``StateService.decay_depths`` 受行为包影响；报告路径用到的
``StateService`` 坐标/步长方法则全部可被覆盖。

用法：
    python developer_tools/evolution_dump.py                      # 三轴，默认性格表，400 步
    python developer_tools/evolution_dump.py --model old          # 切回旧两轴二阶退化模拟
    python developer_tools/evolution_dump.py --only 温柔,沉溺      # 只跑指定性格
    python developer_tools/evolution_dump.py --steps 2000 --seed 42
    python developer_tools/evolution_dump.py --trajectory 60       # 短步数逐事件轨迹
    python developer_tools/evolution_dump.py --pack my_pack        # 带静态行为包模拟
    python developer_tools/evolution_dump.py --list-packs          # 看有哪些包 / 表
    python developer_tools/evolution_dump.py --list-hooks          # 看行为包能接管哪些 key

三轴模式固定走内核采纳配置（RHC + 角色级探索深度），不再提供对照臂的命令行
开关；内核开发期的 off / abs 对照参数留在 ``RHC_PRESETS`` 字典里，供需要在
Python 里做同口径对照的开发者直接引用，不进 ``--help``。

输出：坐标跟踪图（PNG）+ 退化检测报告（report.md），写入 ``--out`` 目录
（默认 ``developer_tools/_out/evolution/``；axes 模式嵌 ``axes/``，
带 ``--pack`` / ``--world`` 时再嵌一层 ``pack_<名>/``）。该目录不入库。

依赖：matplotlib（本工具私有，故意不在 requirements.txt）——缺了会提示安装命令。
"""

import argparse
import math
import os
import random
import re
import statistics as st
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Windows 控制台 / 重定向管道的默认编码与中文多行输出不一致，显式改 UTF-8
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 老解释器 / 特殊管道
    pass

# matplotlib 是本工具的私有依赖（只用来出 PNG），**故意不进 requirements.txt**：
# 运行时不需要它。缺了就直说怎么办，别抛一长串 ImportError 让人猜。
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ImportError as exc:  # pragma: no cover - 环境缺失路径
    raise SystemExit(
        f"evolution_dump.py 需要 matplotlib 才能出图（不在 requirements.txt 里）：\n"
        f"    pip install matplotlib\n"
        f"（原始错误：{exc}）")

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "sans-serif"]
plt.rcParams["axes.unicode_minus"] = False

from core import axis_model, shallow_layer                    # noqa: E402
from core.models import CharacterSnapshot, Personality       # noqa: E402
# _load_module / _python_files 是行为运行时的私有加载原语：借它们把「静态包 / 世界包」
# 之外的任意目录也接进来，行为（含 [BehaviorPack] 诊断）与游戏完全一致，不另写一套。
from core.behavior_runtime import (                           # noqa: E402
    _load_module, _python_files, get_runtime, resolve_behavior_source)
from paths import behaviors_dir, data_dir, worlds_dir         # noqa: E402
from persistence.material_tables import DEFAULT_MATERIAL_TABLE  # noqa: E402
from persistence.personality_repo import PersonalityRepo      # noqa: E402
from persistence.world_pack import (                          # noqa: E402
    WORLD_MANIFEST_NAME, WorldPackManifest, installed_dir,
    is_behavior_pack_name, load_manifest_file)
from services.state_service import StateService               # noqa: E402
from dungeon.models import DungeonState, DungeonTextType      # noqa: E402
from dungeon.rules import EvolutionRules                      # noqa: E402
from developer_tools import axis_personalities as axis_table  # noqa: E402

MODEL_AXES = "axes"
MODEL_OLD = "old"

# 三轴影子模拟使用的事件效果池：**占位向量，不是真实语料标注**（设计稿 §5）。
# 每条为 (效果向量, 标签)；效果向量逐轴 ±1、L1≤1，与 core.axis_model 约定一致。
# 正负成对、期望为零：长时模拟要验证模型本身，输入池若带均值偏置会被
# 贴边余量稳态放大成全体顶格，测到的是占位池而不是模型。
AXIS_EFFECTS = (
    ((1.0, 0.0, 0.0), "接触+"),
    ((-1.0, 0.0, 0.0), "接触-"),
    ((0.0, 1.0, 0.0), "示人+"),
    ((0.0, -1.0, 0.0), "示人-"),
    ((0.0, 0.0, 1.0), "俯视+"),
    ((0.0, 0.0, -1.0), "俯视-"),
    ((0.5, 0.5, 0.0), "接触+示人"),
    ((-0.5, -0.5, 0.0), "接触-示人"),
    ((0.5, 0.0, 0.5), "接触+俯视"),
    ((-0.5, 0.0, -0.5), "接触-俯视"),
    ((0.0, 0.5, 0.5), "示人+俯视"),
    ((0.0, -0.5, -0.5), "示人-俯视"),
    ((0.0, 0.0, 0.0), "保持"),
)


def axis_effect_pool_bias(pool=None) -> tuple:
    """占位效果池的期望向量（逐轴均值），供零均值门禁校验。"""
    items = AXIS_EFFECTS if pool is None else pool
    if not items:
        raise ValueError("三轴效果池为空")
    return tuple(
        sum(float(vector[i]) for vector, _ in items) / len(items)
        for i in range(axis_model.AXIS_COUNT))


def check_axis_effect_pool(pool=None, tol: float = 1e-12) -> tuple:
    """断言效果池期望向量为零；非零均值会让长时模拟整体漂向边界。"""
    bias = axis_effect_pool_bias(pool)
    if max(abs(value) for value in bias) > tol:
        raise ValueError(f"三轴效果池非零均值 {bias}，拒绝长时模拟")
    return bias


AXIS_STEP_SIZES = (0.15, 0.35, 0.55, 0.85, 1.05)
AXIS_EXCLUSIVE_RATIO = 0.25
AXIS_AP_NEUTRAL = axis_model.NEUTRAL_ACTION_POINTS

# 报告事件试跑（2026-12-21）：把报告步进按描述通道事件处理——
# - 事件解释 = (入射, 出射) 两个 0/1 读出位；方向/符号由性格 r_in/r_out 决定；
# - AP 通道 = AP / 100 × 探索深度（explore_depth，经 RHC.alpha_a 带入），沿对角轴；
# - 每出一条描述实时扣 5 AP（与游戏报告 5 AP/比较项一致），再按扣后 AP 计算本步；
# - 非报告事件（副本段 / 地标切换）仍走原向量 + RHC 路径。
AXIS_REPORT_EVENT_SHARE = 0.5
AXIS_REPORT_AP_COST = 5
AXIS_AP_CHANNEL_GAIN = 1.0
AXIS_REPORT_READOUTS = (
    ((1, 0), "入射1出射0"),
    ((0, 1), "入射0出射1"),
    ((1, 1), "入射1出射1"),
    ((0, 0), "入射0出射0"),
)

# 报告事件方向的两条旧对照臂（同一 RNG 序列、步长池与 AP 通道，仅方向来源不同）：
# - channel：读出位进 r_in/r_out 生成方向（性格决定符号）；
# - vulgar：庸俗期待演化指令（事件条件直接给固定向量，符号写在表里、与性格无关）。
# 四类骨架沿用 readout 位，对应 状态(清醒/迷糊) × 结果(成功/受挫)，表可按需改。
# 沙盒报告臂替代旧的报告事件推进：
# - simple_add：沙盒地标事实 -> 直加谓词/极性/性格增益/尺度 -> 坐标增量（不造 q、不走 RHC）；
# - rhc：沙盒场景机会 -> 选择/结算/评价 q -> 原解析 RHC（含按行为族的重复衰减）。
AXIS_SANDBOX_REPORT_ARMS = ("simple_add", "rhc")
AXIS_REPORT_ARMS = ("channel", "vulgar") + AXIS_SANDBOX_REPORT_ARMS
AXIS_REPORT_ARM = "channel"
AXIS_VULGAR_GAIN = 1.0 / 3.0
AXIS_VULGAR_EVENTS = {
    (1, 1): ("清醒·成功破坏（全加）", (1.0, 1.0, 1.0)),
    (0, 1): ("迷糊·成功破坏（不加凌驾）", (1.0, 1.0, 0.0)),
    (1, 0): ("清醒·受挫（全减）", (-1.0, -1.0, -1.0)),
    (0, 0): ("迷糊·受挫（不加凌驾）", (-1.0, -1.0, 0.0)),
}

# RHC 对照参数：内核已移除开关、默认即采纳配置。本字典供内核开发期在 Python 里
# 做同口径对照（证据链保留），不通过命令行暴露——对外的三个工具一律固定走 on。
# on 为采纳配置（纯切向螺旋场 + 角色 explore_depth 作为轴向分量 alpha_a）；
# off 为无场对照（保留旧旋钮、无螺旋场，不是"关闭内核"）；abs 为力矩实验臂。
RHC_PRESETS = {
    "off": axis_model.RhcParams(
        release=axis_model.ROTATION_GAIN,
        cap_deg=math.degrees(axis_model.MAX_ROTATION_ANGLE),
        alpha_t=0.0, alpha_a=0.0, blend=0.0),
    "on": axis_model.RhcParams(),
    "abs": axis_model.RhcParams(abs_torque=True),
}

# ==================== 性格预设 ====================
# ``Personality`` 的参数列（预设 dict 里除 key/name/source/... 之外，正好是这 7 个）。
PERSONALITY_FIELDS = ("init_intrusion", "init_destruction",
                      "depth_intrusion", "depth_destruction",
                      "sensitivity", "gravity", "skip_base_prob")

SOURCE_TABLE = "默认性格表"

# 行为阶段（权重为每步抽样概率；offline 为周期性整块插入）
PHASE_REPORT = "报告步进"
PHASE_DUNGEON = "副本演化"
PHASE_IDLE = "闲置衰减"
PHASE_OFFLINE = "恢复结算"
PHASE_WEIGHTS = {PHASE_REPORT: 0.45, PHASE_DUNGEON: 0.30, PHASE_IDLE: 0.25}
# 三轴试跑：报告步进占比改由 AXIS_REPORT_EVENT_SHARE 控制，其余两类按原比例缩放。
_AXIS_OTHER_SCALE = ((1.0 - AXIS_REPORT_EVENT_SHARE)
                     / (1.0 - PHASE_WEIGHTS[PHASE_REPORT]))
AXIS_PHASE_WEIGHTS = {
    PHASE_REPORT: AXIS_REPORT_EVENT_SHARE,
    PHASE_DUNGEON: PHASE_WEIGHTS[PHASE_DUNGEON] * _AXIS_OTHER_SCALE,
    PHASE_IDLE: PHASE_WEIGHTS[PHASE_IDLE] * _AXIS_OTHER_SCALE,
}
PHASE_COLORS = {PHASE_REPORT: "#d9e8fb", PHASE_DUNGEON: "#fde2e2",
                PHASE_IDLE: "#e2f7e2", PHASE_OFFLINE: "#fff3cc"}

CUSTOM_ATTR = {"name": "亲密", "rate": 1.0, "random_offset": 0.2}
OFFLINE_INTERVAL = 240   # 每隔多少步进入一次结算块
OFFLINE_BLOCK = 12       # 结算块持续步数（模拟步）

# 行动点消耗习惯：ap_short = 长期点数不足（负向演化常态化）；
# ap_moderate = 点数适中（每步回复，偶发低谷，负向演化仅偶发触发）
AP_PROFILES = {
    "ap_short": dict(label="长期点数不足", report_cost=(15, 30), dungeon_cost=25,
                     per_step_recovery=0),
    "ap_moderate": dict(label="点数适中", report_cost=(10, 20), dungeon_cost=25,
                        per_step_recovery=18),
}

BOUND_LO, BOUND_HI = 0.5, 4.5


def make_personality(preset: dict) -> Personality:
    """由预设 dict 构造 Personality（只取 7 个参数列，忽略 key/note/source 等元数据）。"""
    return Personality(name=preset["name"],
                       description=preset.get("description", ""),
                       **{k: preset[k] for k in PERSONALITY_FIELDS})


def make_snapshot(preset: dict) -> CharacterSnapshot:
    state = CharacterSnapshot(giantess_id=preset["key"], name=preset["name"],
                              personality=make_personality(preset))
    state.action_points = 100   # 满行动点开局，否则第一步就触发负向演化
    state.record_change(intrusion=preset["init_intrusion"],
                        destruction=preset["init_destruction"], source="init")
    return state


# ==================== 预设集合：默认性格表 ====================

def build_table_presets(table: str) -> list:
    """从取材表组（data/packs/materials/<table>/personalities.csv）逐条构造预设。

    读不到表时返回空列表，由 select_presets 报错并列出可用组名。
    """
    repo = PersonalityRepo(group=table)
    presets = []
    for item in repo.load():
        preset = dict(key=item.name, name=item.name, source=SOURCE_TABLE,
                      note=f"{table}/personalities.csv", description=item.description)
        preset.update({k: getattr(item, k) for k in PERSONALITY_FIELDS})
        presets.append(preset)
    return presets


def _dedupe_keys(presets: list) -> list:
    """同名性格（表里重名）时把 key 去重，保证文件名与 --only 匹配都唯一。"""
    used = {}
    for preset in presets:
        base = preset["key"]
        used[base] = used.get(base, 0) + 1
        if used[base] > 1:
            preset["key"] = f"{base}_{used[base]}"
    return presets


def available_personality_tables() -> list:
    return PersonalityRepo(group=DEFAULT_MATERIAL_TABLE).get_groups()


def select_presets(table: str, only: str) -> list:
    """挑出本次要跑的取材表性格预设（--only 可按性格名筛选）。"""
    presets = _dedupe_keys(build_table_presets(table))
    if not presets:
        raise SystemExit(
            f"取材表组 '{table}' 读不到或为空"
            f"（目录 {os.path.dirname(PersonalityRepo(group=table).resolve())}），"
            f"可用组：{available_personality_tables() or '（无）'}")

    if only:
        wanted = [k.strip() for k in only.split(",") if k.strip()]
        by_id = {}
        for preset in presets:
            by_id[preset["key"]] = preset
            by_id.setdefault(preset["name"], preset)
        missing = [k for k in wanted if k not in by_id]
        if missing:
            raise SystemExit(
                f"--only 无法匹配：{', '.join(missing)}\n"
                f"    可选：{', '.join(p['key'] for p in presets)}")
        picked, seen = [], set()
        for key in wanted:
            preset = by_id[key]
            if preset["key"] not in seen:
                seen.add(preset["key"])
                picked.append(preset)
        presets = picked

    if not presets:
        raise SystemExit("没有可模拟的性格预设（--only 组合过窄）")
    return presets


# ==================== 三轴预设（影子表 + 参数校验） ====================

def select_axis_presets(only: str) -> list:
    """从 developer_tools/axis_personalities.py 的影子表挑三轴性格预设。

    preset 形状与旧路径一致（key/name/source/note），额外带 ``axis_row`` 存
    三轴参数行。
    """
    presets = []
    for name in axis_table.table_names():
        row = axis_table.AXIS_PRESETS[name]
        presets.append(dict(key=name, name=name, source=SOURCE_TABLE,
                            note=row.get("note", ""), axis_row=row))
    presets = _dedupe_keys(presets)

    if only:
        wanted = [k.strip() for k in only.split(",") if k.strip()]
        by_id = {}
        for preset in presets:
            by_id[preset["key"]] = preset
            by_id.setdefault(preset["name"], preset)
        missing = [k for k in wanted if k not in by_id]
        if missing:
            raise SystemExit(
                f"--only 无法匹配：{', '.join(missing)}\n"
                f"    可选：{', '.join(p['key'] for p in presets)}")
        picked, seen = [], set()
        for key in wanted:
            preset = by_id[key]
            if preset["key"] not in seen:
                seen.add(preset["key"])
                picked.append(preset)
        presets = picked

    if not presets:
        raise SystemExit("没有可模拟的三轴性格预设（--only 组合过窄）")
    return presets


def axis_params_for(preset: dict) -> tuple:
    """把影子表的一行转成 (AxisParams, 警告列表)。

    表是手改的影子数据，可能越界；这里**夹取到合法域**并把每个越界项
    写进警告。角色的 ``explore_depth`` 写入 RHC 轴向分量 ``alpha_a``；
    RHC 臂由 preset 的 ``rhc`` 携带（默认 on，即内核采纳配置）。
    """
    row = preset["axis_row"]
    warnings = []

    def clamp(name, value, lo, hi):
        if value is None:
            return None
        number = float(value)
        if not (lo <= number <= hi):
            warnings.append(f"{name}={number:g} 超出 [{lo:g},{hi:g}]，已夹取")
            return min(hi, max(lo, number))
        return number

    baseline = tuple(
        clamp(f"基线[{axis_model.AXIS_NAMES[i]}]", value,
              axis_model.MIN_COORDINATE, axis_model.MAX_COORDINATE)
        for i, value in enumerate(row["baseline"]))
    rhc = preset.get("rhc", RHC_PRESETS["on"])
    # 探索深度（角色级）：带符号写入 RHC 轴向分量 alpha_a，常驻生效。
    # 越界按 [-0.5, 0.5] 夹取并记警告。
    depth = clamp("探索深度", row.get("explore_depth", 0.0), -0.5, 0.5)
    rhc = replace(rhc, alpha_a=depth)
    params = axis_model.AxisParams(
        baseline=baseline,
        inbound_feedback_gain=clamp("r_in", row["r_in"], -3.0, 3.0),
        outbound_feedback_gain=clamp("r_out", row["r_out"], -3.0, 3.0),
        action_point_strength=clamp("gamma", row["gamma"], 0.0, 1.0),
        rhc=rhc,
    )
    return params, warnings


def axis_traits_for(preset: dict) -> tuple:
    """影子表一行 → (浅层日常性格快照, 警告列表)。

    影子表只登记 sigma（特质锚定）；前三格按中性 0.5 补齐。sigma 越界时
    夹取到 [0, 5] 并记警告。
    """
    row = preset["axis_row"]
    warnings = []
    raw = row.get("sigma", shallow_layer.TRAIT_ANCHOR_REFERENCE)
    try:
        sigma = float(raw)
    except (TypeError, ValueError):
        warnings.append(f"sigma={raw!r} 非法，按中性参考 "
                        f"{shallow_layer.TRAIT_ANCHOR_REFERENCE:g} 处理")
        sigma = shallow_layer.TRAIT_ANCHOR_REFERENCE
    if not math.isfinite(sigma):
        warnings.append("sigma 非有限数值，按中性参考处理")
        sigma = shallow_layer.TRAIT_ANCHOR_REFERENCE
    elif not (0.0 <= sigma <= 5.0):
        warnings.append(f"sigma={sigma:g} 超出 [0,5]，已夹取")
        sigma = min(5.0, max(0.0, sigma))
    return shallow_layer.ShallowTraits(trait_anchor=sigma), warnings


# ==================== 沙盒报告臂（simple_add / rhc） ====================

# 原型位于仓库 .temp/axis_proto（被 gitignore 排除，未入库）；只有选择沙盒
# 报告臂时才延迟导入，保证 channel / vulgar / old 路径不依赖它。
AXIS_PROTO_DIR = Path(__file__).resolve().parents[1] / ".temp" / "axis_proto"
_SANDBOX_PROTO = None


def _axis_proto():
    """延迟加载沙盒原型模块包；缺失时给出可操作的错误提示。"""
    global _SANDBOX_PROTO
    if _SANDBOX_PROTO is not None:
        return _SANDBOX_PROTO
    if not AXIS_PROTO_DIR.is_dir():
        raise SystemExit(
            "沙盒报告臂需要 .temp/axis_proto 原型模块，但当前未找到：\n"
            f"    {AXIS_PROTO_DIR}")
    proto_root = AXIS_PROTO_DIR.parent
    if str(proto_root) not in sys.path:
        sys.path.insert(0, str(proto_root))
    from types import SimpleNamespace
    from axis_proto import (adapter, arms, brain, chain, contracts,
                            direct_add, scenarios, timeline, world)
    _SANDBOX_PROTO = SimpleNamespace(
        adapter=adapter, arms=arms, brain=brain, chain=chain,
        contracts=contracts, direct_add=direct_add, scenarios=scenarios,
        timeline=timeline, world=world)
    return _SANDBOX_PROTO


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _sandbox_traits_character(r_in: float, r_out: float, explore_depth: float,
                              baseline, sigma: float):
    """构造沙盒臂的浅层特质与 RHC 角色参数（表行/内核参数共用同一映射）。"""
    proto = _axis_proto()
    base = tuple(
        2.5 if value is None else max(0.0, min(4.5, float(value)))
        for value in baseline)
    r_in = max(-3.0, min(3.0, float(r_in)))
    r_out = max(-3.0, min(3.0, float(r_out)))
    depth = max(-0.5, min(0.5, float(explore_depth)))
    if not math.isfinite(float(sigma)):
        sigma = shallow_layer.TRAIT_ANCHOR_REFERENCE
    sigma = max(0.0, min(5.0, float(sigma)))
    traits = proto.contracts.TraitProfile(
        # r_in 高 -> 人前约束低；r_out 高 -> 接触耐受高；俯视基线低 -> 人际需求高。
        interpersonal_need=_clamp01(0.5 - 0.15 * (base[2] - 2.5)),
        tolerance=_clamp01(0.5 + 0.25 * r_out),
        public_restraint=_clamp01(0.5 - 0.25 * r_in),
        trait_anchor=sigma,
    )
    character = proto.arms.RhcCharacter(
        r_in=r_in, r_out=r_out, explore_depth=depth, baseline=base)
    return traits, character


def axis_sandbox_profile(preset: dict) -> tuple:
    """影子表一行 -> (TraitProfile, RhcCharacter)，不新增表字段。"""
    row = preset["axis_row"]
    try:
        sigma = float(row.get("sigma", shallow_layer.TRAIT_ANCHOR_REFERENCE))
    except (TypeError, ValueError):
        sigma = shallow_layer.TRAIT_ANCHOR_REFERENCE
    return _sandbox_traits_character(
        row["r_in"], row["r_out"], row.get("explore_depth", 0.0),
        row["baseline"], sigma)


def _sandbox_profile_from_sim(sim):
    """直调报告步时从 AxisSimState 兜底还原沙盒臂输入。"""
    params = sim.params
    sigma = getattr(getattr(sim, "traits", None), "trait_anchor",
                    shallow_layer.TRAIT_ANCHOR_REFERENCE)
    return _sandbox_traits_character(
        params.inbound_feedback_gain, params.outbound_feedback_gain,
        params.rhc.alpha_a, params.baseline, sigma)


class _SandboxTimeline:
    """按需扩展的沙盒场景时间线；两臂共用同一 build_world_timeline 序列。"""

    def __init__(self, initial_rounds: int = 2):
        self._proto = _axis_proto()
        self._rounds = max(1, int(initial_rounds))
        self.specs = self._proto.timeline.build_world_timeline(self._rounds)

    def ensure(self, index: int) -> None:
        if index < len(self.specs):
            return
        self._rounds = max(self._rounds + 2, int(self._rounds * 1.5))
        self.specs = self._proto.timeline.build_world_timeline(self._rounds)


class SimpleAddArm:
    """报告步进简单加算臂：沙盒事实 -> DirectFact -> apply_direct_add。"""

    def __init__(self, traits):
        self.proto = _axis_proto()
        self.traits = traits
        self.timeline = _SandboxTimeline()
        self.adapter = self.proto.adapter.SandboxSceneAdapter()
        self.scene_index = 0
        self.durabilities = {}
        self._pending = []
        self.fact_count = 0
        self.predicate_counts = {}
        self.channel_counts = {}
        self.axis_applied = [0.0, 0.0, 0.0]
        self.masked_count = 0

    def summary(self) -> dict:
        return {
            "arm": "simple_add",
            "facts": self.fact_count,
            "predicates": dict(self.predicate_counts),
            "channels": dict(self.channel_counts),
            "axis_applied": tuple(self.axis_applied),
            "masked": self.masked_count,
        }

    def _snapshot(self, spec, sim):
        for item in spec.landmarks:
            self.durabilities.setdefault(
                item.landmark_id, float(item.durability))
        return self.adapter.snapshot(
            spec, coordinates=tuple(sim.axis_state.coordinates),
            action_points=float(sim.action_points),
            durabilities=self.durabilities)

    def _facts_for_scene(self, spec, snapshot):
        proto = self.proto
        facts = []
        blocked = set(spec.blocked_actions)
        for item in spec.landmarks:
            lid = item.landmark_id
            for fact in proto.world.scene_facts(snapshot, lid):
                facts.append((fact, spec.scene_id, lid, "scene",
                              spec.allowed_axes))
            landmark = snapshot.landmark(lid)
            if ("contact.take" in blocked
                    or not proto.world.can_take_scene(spec.height_m, landmark)):
                continue
            opp = proto.scenarios.build_contact_opportunity(
                snapshot, lid, f"{spec.scene_id}:{lid}:contact")
            if not any(action.action_id == "try_take"
                       for action in opp.legal_actions):
                continue
            outcome = proto.scenarios.settle_contact(
                snapshot, opp, "try_take", actual_value=0.0,
                evidence=proto.contracts.EvidenceKind.NEW, resisted=False)
            if abs(outcome.durability_after - landmark.durability) > 1e-9:
                self.durabilities[lid] = outcome.durability_after
            for fact in proto.world.contact_facts(snapshot, lid, outcome):
                facts.append((fact, spec.scene_id, lid,
                              f"contact:{outcome.landmark_state}",
                              spec.allowed_axes))
        return facts

    def _next_fact(self, sim):
        for _ in range(256):
            if not self._pending:
                self.timeline.ensure(self.scene_index)
                if self.scene_index >= len(self.timeline.specs):
                    break
                spec = self.timeline.specs[self.scene_index]
                self.scene_index += 1
                snapshot = self._snapshot(spec, sim)
                self._pending.extend(self._facts_for_scene(spec, snapshot))
                continue
            return self._pending.pop(0)
        return None

    def step(self, sim, rng=None):
        del rng
        proto = self.proto
        before = sim.axis_state
        record = self._next_fact(sim)
        if record is None:
            return {
                "predicate": None, "scene_id": None, "landmark_id": None,
                "channel": None, "axis": None, "axis_name": None,
                "polarity": 0, "gain": 0.0, "scale": 0.0, "raw_delta": 0.0,
                "capped_delta": 0.0, "applied_delta": 0.0, "masked": False,
                "origin": "empty", "step_size": 0.0, "rotation_angle": 0.0,
                "coordinates_before": before.coordinates,
                "coordinates_after": before.coordinates,
                "effect": (0.0, 0.0, 0.0), "applied": (0.0, 0.0, 0.0),
                "effect_label": "无可用沙盒事实",
                "allowed_axes": (True, True, True),
            }
        fact, scene_id, landmark_id, origin, allowed_axes = record
        log = proto.direct_add.apply_direct_add(
            before.coordinates, fact, self.traits, allowed_axes)
        sim.axis_state = axis_model.AxisState(log.coordinates_after)
        self.fact_count += 1
        self.predicate_counts[log.predicate] = (
            self.predicate_counts.get(log.predicate, 0) + 1)
        self.channel_counts[log.channel] = (
            self.channel_counts.get(log.channel, 0) + 1)
        self.axis_applied[log.axis] += log.applied_delta
        if log.masked:
            self.masked_count += 1
        capped = [0.0, 0.0, 0.0]
        applied = [0.0, 0.0, 0.0]
        capped[log.axis] = log.capped_delta
        applied[log.axis] = log.applied_delta
        return {
            "predicate": log.predicate, "scene_id": scene_id,
            "landmark_id": landmark_id, "channel": log.channel,
            "axis": log.axis, "axis_name": log.axis_name,
            "polarity": log.polarity, "gain": log.gain,
            "scale": log.scale, "raw_delta": log.raw_delta,
            "capped_delta": log.capped_delta,
            "applied_delta": log.applied_delta, "masked": log.masked,
            "origin": origin, "step_size": log.scale,
            "rotation_angle": 0.0,
            "coordinates_before": before.coordinates,
            "coordinates_after": log.coordinates_after,
            "effect": tuple(capped), "applied": tuple(applied),
            "effect_label": f"{log.predicate}·{landmark_id}",
            "allowed_axes": tuple(bool(v) for v in allowed_axes),
        }


class RhcArm:
    """报告步进 RHC 臂：共享沙盒场景 -> 选择/结算/评价 q -> 原解析 RHC。"""

    def __init__(self, traits, character, seed: int = 0):
        self.proto = _axis_proto()
        self.traits = traits
        self.character = character
        self.config = self.proto.chain.ChainConfig(seed=int(seed))
        self.timeline = _SandboxTimeline()
        self.adapter = self.proto.adapter.SandboxSceneAdapter()
        self.scene_index = 0
        self.seen_ids = set()
        self.durabilities = {}
        self.behavior_counts = {}
        self.endgame_reason = None
        self.receipts = []
        self.comparisons = []
        self.action_ap_spent = 0.0

    def summary(self) -> dict:
        settled = len(self.receipts)
        comparison_reasons = {}
        for item in self.comparisons:
            reason = item.get("reason", "unknown")
            comparison_reasons[reason] = comparison_reasons.get(reason, 0) + 1
        direct_axes = [0, 0, 0]
        choices = {}
        predicates = {}
        activation = {"single": 0, "dual": 0, "none": 0}
        repeat_decayed = 0
        max_rotation = 0.0
        max_field = 0.0
        for receipt in self.receipts:
            for axis in receipt.direct_axes:
                direct_axes[axis] += 1
            choices[receipt.choice.chosen_action_id] = (
                choices.get(receipt.choice.chosen_action_id, 0) + 1)
            for predicate in receipt.predicates:
                predicates[predicate] = predicates.get(predicate, 0) + 1
            has_in = receipt.activation_in > 1e-9
            has_out = receipt.activation_out > 1e-9
            if has_in and has_out:
                activation["dual"] += 1
            elif has_in or has_out:
                activation["single"] += 1
            else:
                activation["none"] += 1
            if receipt.repeat_before > 0:
                repeat_decayed += 1
            log = receipt.kernel_log
            if log is not None:
                max_rotation = max(
                    max_rotation, math.degrees(log.rotation_angle))
                max_field = max(max_field, log.field_weight)
        return {
            "arm": "rhc",
            "rule_version": self.config.rule_version,
            "kernel_arm": self.config.arm,
            "scale": self.config.scale,
            "repeat_decay": self.config.repeat_decay,
            "repeat_floor": self.config.repeat_floor,
            "settled": settled,
            "comparison_only": len(self.comparisons),
            "comparison_reasons": comparison_reasons,
            "behaviors": dict(self.behavior_counts),
            "choices": choices,
            "direct_axes": tuple(direct_axes),
            "predicates": predicates,
            "activation": activation,
            "repeat_decayed": repeat_decayed,
            "max_rotation_deg": max_rotation,
            "max_field_weight": max_field,
            "action_ap_spent": self.action_ap_spent,
            "endgame_reason": self.endgame_reason,
        }

    def _snapshot(self, spec, sim):
        for item in spec.landmarks:
            self.durabilities.setdefault(
                item.landmark_id, float(item.durability))
        return self.adapter.snapshot(
            spec, coordinates=tuple(sim.axis_state.coordinates),
            action_points=float(sim.action_points),
            durabilities=self.durabilities)

    def _next_opportunity(self, sim):
        proto = self.proto
        for _ in range(256):
            self.timeline.ensure(self.scene_index)
            if self.scene_index >= len(self.timeline.specs):
                return None
            spec = self.timeline.specs[self.scene_index]
            snapshot = self._snapshot(spec, sim)
            for opp in proto.adapter.derive_opportunities(snapshot):
                if opp.opportunity_id in self.seen_ids:
                    continue
                return spec, snapshot, opp
            self.scene_index += 1
        return None

    def _inactive(self, begin, reason):
        return {
            "comparison_only": True, "reason": reason,
            "opportunity_id": None, "scene_id": None,
            "landmark_id": None, "kind": None,
            "legal_action_ids": (), "excluded": (),
            "choice_action_id": None, "action_kind": None,
            "q_direct": (0.0, 0.0, 0.0), "direct_axes": (),
            "scale": self.config.scale, "effective_scale": 0.0,
            "repeat_before": 0, "repeat_factor": 1.0,
            "repeat_decay": self.config.repeat_decay,
            "repeat_floor": self.config.repeat_floor,
            "rotation_angle": 0.0, "field_weight": 0.0,
            "activation_in": 0.0, "activation_out": 0.0,
            "activation_in_sources": (),
            "activation_out_sources": (), "predicates": (),
            "grounding": reason,
            "step_size": 0.0, "coordinates_before": begin.coordinates,
            "coordinates_after": begin.coordinates,
            "effect": (0.0, 0.0, 0.0), "applied": (0.0, 0.0, 0.0),
            "effect_label": ("终局·无后续机会" if reason == "endgame"
                             else "无可用沙盒机会"),
            "rule_version": self.config.rule_version,
            "kernel_arm": self.config.arm,
            "durability_before": None, "durability_after": None,
            "landmark_state": None, "endgame_after": self.endgame_reason,
            "allowed_axes": (True, True, True),
            "action_ap_cost": 0.0,
            "snapshot": None, "opportunity": None, "choice": None,
            "outcome": None, "experience": None,
        }

    def step(self, sim, rng=None):
        del rng
        proto = self.proto
        begin = sim.axis_state
        if self.endgame_reason is not None:
            return self._inactive(begin, "endgame")
        found = self._next_opportunity(sim)
        if found is None:
            return self._inactive(begin, "no_opportunity")
        spec, snapshot, opp = found
        self.seen_ids.add(opp.opportunity_id)
        legal, excluded = proto.brain.constrain_opportunity(snapshot, opp)
        landmark = snapshot.landmark(opp.landmark_id)
        del spec
        if len(legal) < 2:
            choice = (proto.brain.choose(snapshot, opp, self.traits)
                      if legal else None)
            reason = "no_real_choice" if legal else "no_legal_action"
            self.comparisons.append({
                "opportunity_id": opp.opportunity_id,
                "scene_id": opp.scene_id,
                "landmark_id": opp.landmark_id,
                "kind": opp.kind,
                "reason": reason,
                "legal_action_ids": tuple(a.action_id for a in legal),
                "choice_action_id": (None if choice is None
                                     else choice.chosen_action_id),
            })
            return {
                "comparison_only": True, "reason": reason,
                "opportunity_id": opp.opportunity_id,
                "scene_id": opp.scene_id, "landmark_id": opp.landmark_id,
                "kind": opp.kind,
                "legal_action_ids": tuple(a.action_id for a in legal),
                "excluded": tuple(
                    (item.action_id, item.reason) for item in excluded),
                "choice_action_id": (None if choice is None
                                     else choice.chosen_action_id),
                "action_kind": None, "q_direct": (0.0, 0.0, 0.0),
                "direct_axes": (), "scale": self.config.scale,
                "effective_scale": 0.0, "repeat_before": 0,
                "repeat_factor": 1.0,
                "repeat_decay": self.config.repeat_decay,
                "repeat_floor": self.config.repeat_floor,
                "rotation_angle": 0.0, "field_weight": 0.0,
                "activation_in": 0.0, "activation_out": 0.0,
                "activation_in_sources": (),
                "activation_out_sources": (), "predicates": (),
                "grounding": reason, "step_size": 0.0,
                "coordinates_before": begin.coordinates,
                "coordinates_after": begin.coordinates,
                "effect": (0.0, 0.0, 0.0), "applied": (0.0, 0.0, 0.0),
                "effect_label": f"仅比较·{reason}",
                "rule_version": self.config.rule_version,
                "kernel_arm": self.config.arm,
                "durability_before": landmark.durability,
                "durability_after": landmark.durability,
                "landmark_state": "intact", "endgame_after": None,
                "allowed_axes": snapshot.allowed_axes,
                "action_ap_cost": 0.0,
                "snapshot": snapshot, "opportunity": opp,
                "choice": choice, "outcome": None, "experience": None,
            }

        choice = proto.brain.choose(snapshot, opp, self.traits)
        action = opp.action(choice.chosen_action_id)
        repeat_before = self.behavior_counts.get(action.kind, 0)
        repeat_factor = (
            1.0 if repeat_before <= 0 else max(
                self.config.repeat_floor,
                self.config.repeat_decay ** repeat_before))
        effective_scale = self.config.scale * repeat_factor
        outcome = proto.chain.resolve_outcome(
            snapshot, opp, action.action_id, seed=self.config.seed,
            rule_version=self.config.rule_version)
        # 报告步进已统一先扣 AXIS_REPORT_AP_COST；选中动作再按沙盒链扣
        # action.ap_cost（原型 AP 为浮点预算，与报告成本分列）。
        ap_before_action = float(sim.action_points)
        ap_after = max(0.0, ap_before_action - float(action.ap_cost))
        if ap_after != ap_before_action:
            sim.action_points = (int(ap_after) if ap_after.is_integer()
                                 else ap_after)
            self.action_ap_spent += ap_before_action - ap_after
        ap_after = float(sim.action_points)
        experience = proto.brain.evaluate(snapshot, opp, choice, outcome)
        q_direct = tuple(experience.q)
        kernel_log = proto.chain.advance_kernel(
            proto.arms.ARM_ORIGINAL_RHC, begin.coordinates, q_direct,
            self.character, effective_scale, ap_after,
            snapshot.allowed_axes)
        activation = proto.arms.activation_from_scene(
            snapshot, opp.landmark_id, outcome)
        predicates = tuple(
            fact.predicate
            for fact in proto.world.scene_facts(
                snapshot, opp.landmark_id))
        predicates += tuple(
            fact.predicate
            for fact in proto.world.contact_facts(
                snapshot, opp.landmark_id, outcome))
        if abs(outcome.durability_after - landmark.durability) > 1e-9:
            self.durabilities[opp.landmark_id] = outcome.durability_after
        endgame_after = self.endgame_reason
        if (endgame_after is None and outcome.landmark_state == "collapsed"
                and landmark.has_people):
            endgame_after = "occupied_landmark_collapsed"
            self.endgame_reason = endgame_after
        sim.axis_state = axis_model.AxisState(kernel_log.coordinates_after)
        self.behavior_counts[action.kind] = repeat_before + 1
        receipt = proto.chain.Receipt(
            rule_version=self.config.rule_version,
            opportunity_id=opp.opportunity_id, scene_id=opp.scene_id,
            landmark_id=opp.landmark_id, tick=self.scene_index,
            arm=self.config.arm, snapshot=snapshot, opportunity=opp,
            pre_coordinates=begin.coordinates,
            pre_action_points=float(snapshot.action_points),
            post_coordinates=kernel_log.coordinates_after,
            post_action_points=ap_after, choice=choice, outcome=outcome,

            experience=experience, q_direct=q_direct,
            direct_axes=tuple(experience.direct_axes),
            behavior_family=action.kind, repeat_before=repeat_before,
            repeat_decay=self.config.repeat_decay,
            repeat_floor=self.config.repeat_floor,
            repeat_factor=repeat_factor, scale=self.config.scale,
            effective_scale=effective_scale,
            activation_in=activation.inbound,
            activation_out=activation.outbound,
            activation_in_sources=tuple(activation.inbound_sources),
            activation_out_sources=tuple(activation.outbound_sources),
            predicates=predicates, kernel_log=kernel_log,
            durability_before=outcome.durability_before,
            durability_after=outcome.durability_after,
            landmark_state=outcome.landmark_state,
            endgame_after=endgame_after)
        self.receipts.append(receipt)
        return {
            "comparison_only": False, "reason": None,
            "opportunity_id": opp.opportunity_id, "scene_id": opp.scene_id,
            "landmark_id": opp.landmark_id, "kind": opp.kind,
            "legal_action_ids": tuple(a.action_id for a in legal),
            "excluded": tuple(
                (item.action_id, item.reason) for item in excluded),
            "choice_action_id": choice.chosen_action_id,
            "action_kind": action.kind, "q_direct": q_direct,
            "direct_axes": tuple(experience.direct_axes),
            "scale": self.config.scale,
            "effective_scale": effective_scale,
            "repeat_before": repeat_before,
            "repeat_factor": repeat_factor,
            "repeat_decay": self.config.repeat_decay,
            "repeat_floor": self.config.repeat_floor,
            "rotation_angle": kernel_log.rotation_angle,
            "field_weight": kernel_log.field_weight,
            "activation_in": activation.inbound,
            "activation_out": activation.outbound,
            "activation_in_sources": tuple(activation.inbound_sources),
            "activation_out_sources": tuple(activation.outbound_sources),
            "predicates": predicates,
            "grounding": experience.grounding,
            "step_size": effective_scale,
            "coordinates_before": begin.coordinates,
            "coordinates_after": kernel_log.coordinates_after,
            "effect": q_direct,
            "applied": tuple(kernel_log.applied_effect),
            "effect_label": f"{action.kind}·{opp.landmark_id}",
            "rule_version": self.config.rule_version,
            "kernel_arm": self.config.arm,
            "durability_before": outcome.durability_before,
            "durability_after": outcome.durability_after,
            "landmark_state": outcome.landmark_state,
            "endgame_after": endgame_after,
            "allowed_axes": snapshot.allowed_axes,
            "action_ap_cost": float(action.ap_cost),
            "snapshot": snapshot, "opportunity": opp,
            "choice": choice, "outcome": outcome,
            "experience": experience,
        }


def _make_sandbox_arm(preset: dict, arm: str, seed: int):
    traits, character = axis_sandbox_profile(preset)
    if arm == "simple_add":
        return SimpleAddArm(traits)
    return RhcArm(traits, character, seed=seed)


def _sandbox_arm_for_sim(sim, arm: str):
    driver = getattr(sim, "sandbox_driver", None)
    if driver is not None:
        return driver
    traits, character = _sandbox_profile_from_sim(sim)
    driver = (SimpleAddArm(traits) if arm == "simple_add"
              else RhcArm(traits, character, seed=0))
    sim.sandbox_driver = driver
    return driver


# ==================== 行为包（把覆盖实现加载进进程内运行时） ====================

# 本模拟**实际调用**的可覆盖目标：只有这些被覆盖才会体现在结果里。
SIMULATED_HOOKS = (
    ("StateService.advance_coordinates", "报告步进：坐标推进"),
    ("StateService.evolve_depths", "报告 / 负向：步长演化"),
    ("StateService.decay_depths", "不适应性衰减（也注入副本 EvolutionRules）"),
    ("StateService.apply_landmark_switch", "地标切换"),
    ("StateService.decayed_coordinates", "闲置 / 离线衰减"),
    ("StateService.apply_step_decay", "面板逗留衰减"),
    ("StateService.apply_negative_evolution", "负向演化"),
    ("StateService.clamp_coordinates", "坐标夹取"),
    ("StateService.shift_coordinates", "坐标平移"),
    ("StateService.consume_action_points", "行动点消耗"),
    ("StateService.receive_action_points", "行动点自然回复"),
    ("StateService.recover_action_points", "面板行动点回复"),
)

# 同为可覆盖目标、但**本模拟不调用**：覆盖后不会体现在结果里（报告里点明，免得误判）。
NOT_SIMULATED_HOOKS = (
    "StateService.refund_action_points（返回副本结算才用）",
    "offline.recover_plan / report_text（真实恢复结算走 services.character.offline）",
    "CreationService.*（身高生成 / 出身烙印派生，与演化无关）",
    "logic.*（尺寸格式化 / 描述 / 屏蔽词等显示层）",
)

EVOLUTION_UNCALLABLE = (
    "副本演化主体公式 dungeon/rules.py::EvolutionRules.evolve_attributes 未提供行为钩子；"
    "副本路径只通过注入的 StateService.decay_depths 受行为包影响"
)

# 三轴模式（--model axes）实际调用的钩子：五个新门面 + AP 三件套。
# axis_params_from_personality 不经此路径（性格来自影子表），列入未调用说明。
AXIS_SIMULATED_HOOKS = (
    ("StateService.axis_initial_state", "三轴：出生坐标"),
    ("StateService.axis_event_step", "三轴：报告/地标/副本事件步进"),
    ("StateService.axis_settle_idle", "三轴：闲置/离线回落（AP 不参与）"),
    ("StateService.consume_action_points", "行动点消耗"),
    ("StateService.receive_action_points", "行动点回复"),
    ("StateService.recover_action_points", "面板行动点回复"),
)
AXIS_NOT_SIMULATED_HOOKS = NOT_SIMULATED_HOOKS + (
    "StateService.axis_params_from_personality（三轴性格直接读影子表，不经旧性格迁移）",
)
AXIS_EVOLUTION_UNCALLABLE = (
    "三轴模式的副本段用代表性效果向量直接调用 axis_event_step；"
    "尚无三轴版的副本段落 effect/mode 语料（设计稿 §5 / §9.2 待迁移）"
)


@dataclass
class BehaviorPackInfo:
    """已加载行为包的标签与本模拟关心的钩子覆盖情况。"""

    label: str
    tag: str                     # 输出子目录名（pack_<名>）
    coverage: dict = field(default_factory=dict)
    hooks: tuple = SIMULATED_HOOKS      # 当前模式实际调用的钩子清单
    not_simulated: tuple = NOT_SIMULATED_HOOKS
    uncallable: str = EVOLUTION_UNCALLABLE

    @property
    def affected(self) -> list:
        return [key for key, _ in self.hooks if self.coverage.get(key)]

    @property
    def untouched(self) -> list:
        return [key for key, _ in self.hooks if not self.coverage.get(key)]


def _pack_tag(name: str) -> str:
    return "pack_" + re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def list_static_packs() -> list:
    from persistence.world_pack import list_behavior_packs
    return list_behavior_packs()


def list_installed_worlds() -> list:
    """列出已部署且带 world.json 的世界包 id。"""
    root = worlds_dir()
    if not os.path.isdir(root):
        return []
    return sorted(name for name in os.listdir(root)
                  if os.path.isfile(os.path.join(root, name, WORLD_MANIFEST_NAME)))


def _load_pack_source(source: str, runtime) -> None:
    """加载任意目录（或单个 .py）里的行为模块并调用 register(runtime)。

    刻意复用行为运行时的私有加载原语，保证与 ``load_pack`` 同一套约定与
    ``[BehaviorPack]`` 诊断，不让两套加载逻辑漂移。
    """
    paths = _python_files(source) if os.path.isdir(source) else [source]
    for path in paths:
        name = os.path.splitext(os.path.basename(path))[0]
        module, error = _load_module(f"_evo_behavior_{name}", path)
        if module is None:
            print(f"[BehaviorPack] 行为模块 '{path}' 加载失败: {error}")
            continue
        register = getattr(module, "register", None)
        if not callable(register):
            print(f"[BehaviorPack] 行为模块 '{path}' 未定义 register(runtime) 入口")
            continue
        try:
            register(runtime)
        except Exception as e:
            print(f"[BehaviorPack] 行为模块 '{path}' 注册失败: {e}")


def activate_behavior_pack(pack_name: str, world_id: str,
                           model: str = MODEL_OLD) -> BehaviorPackInfo:
    """把行为包加载进进程内行为运行时，返回覆盖情况。

    - ``pack_name``：开发副本 ``data/packs/behaviors/<名>``，或任意存在的
      目录 / 单个 ``.py``（走本地加载）；同名时开发目录优先；
    - ``world_id``：已部署世界包 ``data/worlds/<id>``，取其清单声明的行为包
      （与 ``WorldManager.load_active`` 同一条 ``load_pack`` 路径）。
    """
    runtime = get_runtime()
    runtime.reset()

    if world_id:
        installed = installed_dir(data_dir(), world_id)
        manifest_path = os.path.join(installed, WORLD_MANIFEST_NAME)
        if not os.path.isfile(manifest_path):
            raise SystemExit(
                f"未找到世界包 '{world_id}'（缺 {manifest_path}）\n"
                f"    已部署的世界包：{list_installed_worlds() or '（无）'}")
        manifest = load_manifest_file(manifest_path)
        if not manifest.owns("behaviors"):
            raise SystemExit(f"世界包 '{world_id}' 未声明行为包（resources.behaviors 为空）")
        runtime.load_pack(manifest, installed)
        declared = manifest.resources["behaviors"][0]
        label = f"世界包 {world_id} → 行为包 {declared}"
        tag = _pack_tag(f"{world_id}_{declared}")
    else:
        root = behaviors_dir()
        direct = Path(pack_name)
        # 先用「静态包名」解析，再退回路径：只看 pack_name 是否是合法包名，
        # 避免 Windows 上 os.path.join(root, "C:/abs/path") 直接吞掉 root 造成误判。
        source = (resolve_behavior_source(root, pack_name)
                  if is_behavior_pack_name(pack_name) else None)
        if source is not None:
            # 与 WorldManager 同一条加载路径：
            # manifest.resources['behaviors'] + <installed>/behaviors/<名>
            manifest = WorldPackManifest(world_id="evolution_dump",
                                         name=f"evolution_dump_{pack_name}",
                                         resources={"behaviors": [pack_name]})
            runtime.load_pack(manifest, os.path.dirname(root))
            label = f"静态行为包 {pack_name}（{root}）"
            tag = _pack_tag(pack_name)
        elif direct.exists():
            _load_pack_source(str(direct), runtime)
            label = f"行为包目录 {direct}"
            tag = _pack_tag(direct.stem if direct.is_file() else direct.name)
        else:
            raise SystemExit(
                f"未找到行为包 '{pack_name}'：既不是 {root} 下的包名，也不是存在的目录 / 文件\n"
                f"    可用静态包：{list_static_packs() or '（无）'}")

    if model == MODEL_AXES:
        hooks, not_simulated, uncallable = (
            AXIS_SIMULATED_HOOKS, AXIS_NOT_SIMULATED_HOOKS, AXIS_EVOLUTION_UNCALLABLE)
    else:
        hooks, not_simulated, uncallable = (
            SIMULATED_HOOKS, NOT_SIMULATED_HOOKS, EVOLUTION_UNCALLABLE)
    coverage = {key: runtime.resolve(key) is not None for key, _ in hooks}
    return BehaviorPackInfo(label=label, tag=tag, coverage=coverage,
                            hooks=hooks, not_simulated=not_simulated,
                            uncallable=uncallable)


def pack_report_lines(pack: Optional[BehaviorPackInfo]) -> list:
    """报告里的「行为包」小节（未加载时为说明性文字）。"""
    if pack is None:
        return [
            "## 行为包",
            "",
            "- 本次**未加载**行为包，模拟的是核心演化模型（默认实现）。",
            "- 加 `--pack <名>` / `--world <id>` 可加载行为包后模拟：结果写入"
            "`_out/evolution/pack_<名>/`，与基线目录并排对比。",
            "",
        ]
    lines = ["## 行为包", "", f"- 已加载：{pack.label}"]
    affected = pack.affected
    if affected:
        lines.append(f"- 覆盖了 {len(affected)}/{len(pack.hooks)} 个本模拟调用的演化钩子：")
        for key in affected:
            lines.append(f"  - `{key}`")
    else:
        lines.append(f"- ⚠️ **未覆盖**本模拟调用的 {len(pack.hooks)} 个演化钩子中的任何一个，"
                     "结果应与基线一致（该包大概只改了显示层 / 身高）。")
    if pack.untouched:
        lines.append(f"- 仍走默认实现（{len(pack.untouched)} 个）："
                     + "、".join(f"`{k}`" for k in pack.untouched))
    lines.append(f"- 本模拟不调用、覆盖后不体现在结果里的目标：{('；'.join(pack.not_simulated))}")
    lines.append(f"- 不可覆盖：{pack.uncallable}")
    lines.append("")
    return lines


def print_pack_summary(pack: BehaviorPackInfo) -> None:
    print(f"\n[行为包] {pack.label}")
    covered = pack.affected
    if covered:
        print(f"    覆盖了 {len(covered)}/{len(pack.hooks)} 个本模拟调用的演化钩子："
              + "、".join(covered))
    else:
        print(f"    ⚠️ 未覆盖任何本模拟调用的演化钩子（{len(pack.hooks)} 个），"
              f"结果应与基线一致")


def print_available() -> None:
    print("行为包（data/packs/behaviors/）：")
    for name in list_static_packs():
        print(f"    - {name}")
    if not list_static_packs():
        print("    （无）")
    print("已部署世界包（data/worlds/，含 world.json）：")
    for name in list_installed_worlds():
        print(f"    - {name}")
    if not list_installed_worlds():
        print("    （无）")
    print("取材表组（data/packs/materials/）：")
    for name in available_personality_tables():
        print(f"    - {name}")
    if not available_personality_tables():
        print("    （无）")


# ==================== 行为模拟 ====================

def do_report_step(state, rng, profile):
    """报告步进：坐标推进 → 步长扣除并恢复，并消耗行动点。"""
    p = state.personality
    step = rng.choice((1.0, 1.0, 1.0, 2.0, 2.0, 3.0, -1.0))
    intrusion, destruction = StateService.advance_coordinates(
        p, state.intrusion, state.destruction, step,
        state.current_depth_intrusion, state.current_depth_destruction)
    si, sd = StateService.evolve_depths(
        p, state.current_depth_intrusion, state.current_depth_destruction, step,
        intrusion=intrusion, destruction=destruction)
    state.depth_intrusion, state.depth_destruction = si, sd
    state.record_change(step=step, intrusion=intrusion, destruction=destruction,
                        source="report")
    lo, hi = profile["report_cost"]
    StateService.consume_action_points(state, rng.randint(lo, hi))


def do_landmark_switch(state, rng):
    """地标切换（含首次匹配）：unique/common 随机。"""
    p = state.personality
    intrusion, destruction = StateService.apply_landmark_switch(
        p, state.intrusion, state.destruction,
        "unique" if rng.random() < 0.5 else "common")
    if (intrusion, destruction) != (state.intrusion, state.destruction):
        state.record_change(intrusion=intrusion, destruction=destruction,
                            source="landmark_switch")


def do_dungeon_delve(state, rules, rng, profile):
    """副本深入：每次进入都新建 DungeonState（自定义属性不保存不跟踪，
    每次开副本重新计算），逐段演化，每段把坐标与步长写回角色。

    注意：``EvolutionRules.evolve_attributes`` 不是行为钩子，副本路径里只有注入的
    ``StateService.decay_depths`` 会被行为包替换（见报告「行为包」小节）。
    """
    if not StateService.consume_action_points(state, profile["dungeon_cost"]):
        return 0
    dungeon_state = DungeonState(intrusion=state.intrusion,
                                 destruction=state.destruction)
    length = rng.randint(5, 12)
    for _ in range(length):
        text_type = rng.choice(list(DungeonTextType))
        direction = rng.choice((1, 1, 1, -1))
        dungeon_state = rules.evolve_attributes(
            dungeon_state, text_type, direction, state.personality,
            custom_attrs_def=[CUSTOM_ATTR],
            custom_directions={},
            action_points=state.action_points)
        state.depth_intrusion = dungeon_state.depth_intrusion
        state.depth_destruction = dungeon_state.depth_destruction
        state.record_change(step=text_type.step_value,
                            intrusion=dungeon_state.intrusion,
                            destruction=dungeon_state.destruction,
                            source="dungeon")
    return length


def do_offline_block(state, rng):
    """离线块：行动点完全恢复，坐标按较大 fraction 回落。"""
    StateService.receive_action_points(state, 100)
    intrusion, destruction = StateService.decayed_coordinates(
        state.personality, state.intrusion, state.destruction,
        rng.uniform(2.0, 5.0))
    if (intrusion, destruction) != (state.intrusion, state.destruction):
        state.record_change(intrusion=intrusion, destruction=destruction,
                            source="offline")


def simulate(preset: dict, steps: int, seed: int, profile: dict,
             events: Optional[list] = None):
    """返回 history；每步一条 dict。提供 events 列表时逐事件记录
    演化表新增行（坐标、增量、来源），供短步数轨迹检查使用。"""
    rng = random.Random(seed)
    random.seed(seed)   # 副本规则内部（自定义属性噪声等）使用全局 random
    state = make_snapshot(preset)
    rules = EvolutionRules(depth_decay=StateService.decay_depths)
    history = []
    phase = PHASE_REPORT
    for i in range(steps):
        prev_len = len(state.evolution)
        prev_row = state.evolution[-1]
        # 周期性离线块覆盖当步行为
        if i > 0 and i % OFFLINE_INTERVAL < OFFLINE_BLOCK:
            phase = PHASE_OFFLINE
            do_offline_block(state, rng)
        else:
            phase = rng.choices(list(PHASE_WEIGHTS), weights=PHASE_WEIGHTS.values())[0]
            if phase == PHASE_REPORT:
                do_report_step(state, rng, profile)
                if rng.random() < 0.15:
                    do_landmark_switch(state, rng)
            elif phase == PHASE_DUNGEON:
                do_dungeon_delve(state, rules, rng, profile)
            else:
                StateService.recover_action_points(state)
                StateService.apply_step_decay(state, 0.1)
            # 点数适中习惯：每步固定回复（ap_short 无此项）
            if profile["per_step_recovery"]:
                StateService.receive_action_points(state, profile["per_step_recovery"])
        # 负向演化每步自检（AP<50 时触发，内部自带守卫）
        StateService.apply_negative_evolution(state)
        neg_evolved = (len(state.evolution) > prev_len
                       and state.evolution[-1].source == "apply_negative_evolution")
        if events is not None:
            for row in state.evolution[prev_len:]:
                events.append({
                    "step_index": i,
                    "phase": phase,
                    "source": row.source,
                    "step_weight": row.step,
                    "intrusion": row.intrusion,
                    "destruction": row.destruction,
                    "d_intrusion": row.intrusion - prev_row.intrusion,
                    "d_destruction": row.destruction - prev_row.destruction,
                    "depth_intrusion": state.current_depth_intrusion,
                    "depth_destruction": state.current_depth_destruction,
                    "action_points": state.action_points,
                })
                prev_row = row
        history.append({
            "step": i,
            "phase": phase,
            "intrusion": state.intrusion,
            "destruction": state.destruction,
            "depth_intrusion": state.current_depth_intrusion,
            "depth_destruction": state.current_depth_destruction,
            "action_points": state.action_points,
            "strategy": state.personality.strategy_value(state.action_points),
            "neg_evolved": neg_evolved,
        })
    return history


# ==================== 三轴行为模拟（--model axes） ====================

class AxisHistory(list):
    """三轴模拟历史（list 子类，兼容既有调用方）。

    沙盒报告臂会在实例上附带 ``arm`` 与 ``arm_summary``，供报告输出该臂的
    独立审计摘要；旧臂不带摘要，行为与普通 list 一致。
    """

    def __init__(self, rows=(), arm: str = "channel"):
        super().__init__(rows)
        self.arm = arm
        self.arm_summary = None


@dataclass
class AxisSimState:
    """三轴模拟的可变状态：核心 AxisState + 行动点。

    ``action_points`` 让 StateService 的 AP 方法（duck typing）原样复用；
    ``params`` 走影子表校验后的 AxisParams。
    """

    key: str
    params: axis_model.AxisParams
    axis_state: axis_model.AxisState
    action_points: int = 100
    traits: shallow_layer.ShallowTraits = field(
        default_factory=shallow_layer.ShallowTraits.neutral)


AXIS_KEYS = axis_model.AXIS_NAMES
AXIS_LABELS = ("接触", "示人", "俯视")


def _legacy_derived_destruction(contact, regard, gain) -> float:
    """历史对照量：复算旧派生破坏 d=f(接触,俯视,出射增益)，只供本工具的
    轨迹对照图表使用。消费端（伤亡/耐久/门控）已改为三轴直读与 AP 门控，
    内核不再提供 derived_destruction，故在此保留一份只读复算。
    """
    base = (1.0 + (contact - 1.0) * (0.55 + 0.20 * (regard - 1.0))
            + 0.20 * (regard - 1.0))
    amp = max(0.55, 1.0 + 0.15 * gain)
    return max(0.5, min(4.5, 1.0 + (base - 1.0) * amp))


def destruction_parts(coords, params, action_points) -> dict:
    """历史对照：把旧派生破坏拆成接触/俯视两条来源贡献，供对照图表使用。

    门控权重已由 AP 接管（内核 ``gate_weights(action_points)``），本函数
    只保留 d 轨迹的分解作为复标对照；d 本身不再被任何消费端读取。
    """
    c0, _, r0 = coords[0]
    c1, _, r1 = coords[1]
    gain = params.outbound_feedback_gain
    d0 = _legacy_derived_destruction(c0, r0, gain)
    d_c = _legacy_derived_destruction(c1, r0, gain)
    d1 = _legacy_derived_destruction(c1, r1, gain)
    gate_in, gate_out = axis_model.gate_weights(action_points)
    return {
        "d_before": d0, "d_after": d1,
        "dd": d1 - d0,
        "dd_contact": d_c - d0, "dd_regard": d1 - d_c,
        "gate_in": gate_in, "gate_out": gate_out,
    }


def make_axis_sim(preset: dict) -> tuple:
    """由三轴预设构造 (AxisSimState, 参数警告列表)。"""
    params, warnings = axis_params_for(preset)
    traits, trait_warnings = axis_traits_for(preset)
    axis_state = StateService.axis_initial_state(params)
    return AxisSimState(key=preset["key"], params=params,
                        axis_state=axis_state, traits=traits), (
        warnings + trait_warnings)


def _axis_event(sim, rng, rule, events, step_index, phase,
                effect=None, step_size=None, mode=None, force_exclusive=False):
    """执行一次三轴事件步进，可选记录事件行。返回 EventLog。"""
    if effect is None:
        effect, _ = rng.choice(AXIS_EFFECTS)
    if step_size is None:
        step_size = rng.choice(AXIS_STEP_SIZES)
    if mode is None:
        mode = (axis_model.MODE_EXCLUSIVE
                if rng.random() < AXIS_EXCLUSIVE_RATIO
                else axis_model.MODE_NATURAL)
    if force_exclusive:
        mode = axis_model.MODE_EXCLUSIVE
    allowed = (tuple(abs(a) > 1e-12 for a in effect)
               if mode == axis_model.MODE_EXCLUSIVE else None)
    before = sim.axis_state
    result = StateService.axis_event_step(
        before, sim.params, effect, step_size, sim.action_points, mode, allowed)
    sim.axis_state = result.state
    if events is not None:
        log = result.log
        parts = destruction_parts((before.coordinates, result.state.coordinates),
                                  sim.params, sim.action_points)
        events.append({
            "step_index": step_index, "phase": phase, "source": rule,
            "mode": log.mode, "effect": tuple(log.normalized_effect),
            "applied": tuple(log.applied_effect),
            "applied_effect": tuple(log.applied_effect),
            "effect_label": dict(AXIS_EFFECTS).get(effect, ""),
            "step_size": step_size, "rotation_angle": log.rotation_angle,
            "c": before.coordinates[0], "e": before.coordinates[1],
            "r": before.coordinates[2],
            "dc": result.state.coordinates[0] - before.coordinates[0],
            "de": result.state.coordinates[1] - before.coordinates[1],
            "dr": result.state.coordinates[2] - before.coordinates[2],
            "d": parts["d_before"], "dd": parts["dd"],
            "dd_contact": parts["dd_contact"], "dd_regard": parts["dd_regard"],
            "gate_out": parts["gate_out"],
            "action_points": sim.action_points,
        })
    return result.log


def _axis_settle(sim, minutes, ap=None):
    """闲置/离线结算：委托门面，返回本步是否发生了回落。

    传入浅层快照：回落速率按影子表的 sigma（特质锚定）读取。U8 后 AP 不再
    追加额外回落拍，负向演化信号改以「本步是否有回落拍」为准。
    """
    current_ap = sim.action_points if ap is None else ap
    result = StateService.axis_settle_idle(
        sim.axis_state, sim.params, minutes, current_ap, traits=sim.traits)
    sim.axis_state = result.state
    return bool(result.ticks)


def _axis_channel_direction(params, readout, action_points):
    """报告事件通道方向：读出位进入 r_in/r_out 响应，AP 通道乘探索深度。

    返回 ``(归一方向, (drive_in, drive_out, drive_ap))``：
    - 入射读出 ``a_in`` → ``drive_in = -(r_in/3)·a_in``，r_in>0 时压示人/俯视；
    - 出射读出 ``a_out`` → ``drive_out = (r_out/3)·a_out``，r_out>0 时推接触/俯视；
    - AP 通道 ``drive_ap = gain · (AP/100) · explore_depth``，沿三轴对角
      （探索深度正值趋向高坐标、负值趋向低坐标）；俯视取两通道半权 + AP。
    """
    a_in, a_out = readout
    drive_in = -(float(params.inbound_feedback_gain) / 3.0) * a_in
    drive_out = (float(params.outbound_feedback_gain) / 3.0) * a_out
    ap_factor = max(0.0, min(1.0, float(action_points) / 100.0))
    drive_ap = AXIS_AP_CHANNEL_GAIN * ap_factor * float(params.rhc.alpha_a)
    raw = (drive_out + drive_ap,
           drive_in + drive_ap,
           0.5 * (drive_in + drive_out) + drive_ap)
    normalized, _ = axis_model.normalize_effect(raw)
    return normalized, (drive_in, drive_out, drive_ap)


def _axis_apply_direction(state, direction, step_size):
    """按给定方向做一步位移：余量饱和 + 单步上限 + 夹取（与内核同口径）。"""
    before = state.coordinates
    moved = list(before)
    for i, amount in enumerate(direction):
        if abs(amount) < 1e-12:
            continue
        coordinate = before[i]
        if amount > 0:
            margin = min(1.0, max(
                0.0, (axis_model.MAX_COORDINATE - coordinate)
                / axis_model.EDGE_MARGIN))
        else:
            margin = min(1.0, max(
                0.0, (coordinate - axis_model.MIN_COORDINATE)
                / axis_model.EDGE_MARGIN))
        displacement = step_size * amount * margin
        displacement = max(-axis_model.MAX_STEP_DISPLACEMENT,
                           min(axis_model.MAX_STEP_DISPLACEMENT, displacement))
        moved[i] = max(axis_model.MIN_COORDINATE, min(
            axis_model.MAX_COORDINATE, coordinate + displacement))
    return axis_model.AxisState(tuple(moved))


def _axis_channel_step(state, params, readout, step_size, action_points):
    """通道事件位移：读出位经性格增益生成方向，再叠加 AP 通道。"""
    direction, drives = _axis_channel_direction(
        params, readout, action_points)
    return (_axis_apply_direction(state, direction, step_size),
            direction, drives)


def _axis_expectation_direction(params, readout, action_points):
    """庸俗期待方向：事件骨架直接映射固定效果向量，再叠加 AP 通道。

    固定向量按 AXIS_VULGAR_GAIN 缩放后与 AP 通道（同通道臂）相加再归一；
    性格只通过 explore_depth 的 AP 通道与其余事件路径参与，不参与本向量。
    返回 ``(归一方向, (v_contact, v_exposure, v_regard, drive_ap))``。
    """
    _, template = AXIS_VULGAR_EVENTS[tuple(readout)]
    ap_factor = max(0.0, min(1.0, float(action_points) / 100.0))
    drive_ap = AXIS_AP_CHANNEL_GAIN * ap_factor * float(params.rhc.alpha_a)
    scaled = tuple(AXIS_VULGAR_GAIN * float(part) for part in template)
    raw = (scaled[0] + drive_ap, scaled[1] + drive_ap,
           scaled[2] + drive_ap)
    normalized, _ = axis_model.normalize_effect(raw)
    return normalized, (scaled[0], scaled[1], scaled[2], drive_ap)


def _axis_expectation_step(state, params, readout, step_size, action_points):
    """庸俗期待事件位移。"""
    direction, drives = _axis_expectation_direction(
        params, readout, action_points)
    return (_axis_apply_direction(state, direction, step_size),
            direction, drives)


def _do_axis_sandbox_report_step(sim, events, step_index, phase):
    """沙盒报告臂单步：直加事实（simple_add）或原解析 RHC（rhc）。

    两臂共用同一沙盒场景时间线（``timeline.build_world_timeline``），AP 口径
    与其他报告臂一致：进入本函数前已实时扣掉 ``AXIS_REPORT_AP_COST``。
    """
    arm = AXIS_REPORT_ARM
    driver = _sandbox_arm_for_sim(sim, arm)
    before = sim.axis_state
    result = driver.step(sim, None)
    after = sim.axis_state
    allowed = tuple(result.get("allowed_axes", (True, True, True)))
    if arm == "simple_add":
        mode = "simple_add"
    elif result.get("comparison_only"):
        mode = "compare"
    elif all(allowed):
        mode = axis_model.MODE_NATURAL
    else:
        mode = axis_model.MODE_EXCLUSIVE
    effect = tuple(float(v) for v in result.get("effect", (0.0, 0.0, 0.0)))
    applied = tuple(float(v) for v in result.get("applied", (0.0, 0.0, 0.0)))
    rotation_angle = float(result.get("rotation_angle", 0.0) or 0.0)
    step_size = float(result.get("step_size", 0.0) or 0.0)
    effect_label = result.get("effect_label") or arm
    log = {
        "mode": mode, "normalized_effect": effect,
        "applied_effect": applied, "rotation_angle": rotation_angle,
    }
    if events is not None:
        parts = destruction_parts((before.coordinates, after.coordinates),
                                  sim.params, sim.action_points)
        row = {
            "step_index": step_index, "phase": phase, "source": "axis_report",
            "arm": arm, "mode": mode,
            "effect": effect, "applied": applied, "applied_effect": applied,
            "effect_label": effect_label, "step_size": step_size,
            "rotation_angle": rotation_angle,
            "c": before.coordinates[0], "e": before.coordinates[1],
            "r": before.coordinates[2],
            "dc": after.coordinates[0] - before.coordinates[0],
            "de": after.coordinates[1] - before.coordinates[1],
            "dr": after.coordinates[2] - before.coordinates[2],
            "d": parts["d_before"], "dd": parts["dd"],
            "dd_contact": parts["dd_contact"],
            "dd_regard": parts["dd_regard"],
            "gate_out": parts["gate_out"],
            "action_points": sim.action_points,
        }
        for key, value in result.items():
            if key not in ("snapshot", "opportunity", "choice",
                           "outcome", "experience"):
                row[key] = value
        events.append(row)
    return log


def do_axis_report_step(sim, rng, profile, events, step_index, phase):
    """报告步进试跑：每出一条描述先实时扣报告成本，再按当前对照臂推进。

    channel 臂：读出位经 r_in/r_out 生成方向（读出位与步长从同一池抽取）；
    vulgar 臂：同一读出位映射庸俗期待固定向量（见 ``AXIS_VULGAR_EVENTS``）。
    两臂均叠加 AP 通道、不经过 RHC 旋转；``AXIS_REPORT_ARM`` 为
    ``simple_add`` / ``rhc`` 时改由沙盒原型接管报告事件。``profile['report_cost']``
    不再按整份报告预付。返回轻量日志对象（字段与 ``_axis_event`` 返回的 EventLog 对齐）。
    """
    del profile
    StateService.consume_action_points(sim, AXIS_REPORT_AP_COST)
    if AXIS_REPORT_ARM in AXIS_SANDBOX_REPORT_ARMS:
        return _do_axis_sandbox_report_step(sim, events, step_index, phase)
    readout, readout_label = rng.choice(AXIS_REPORT_READOUTS)
    step_size = rng.choice(AXIS_STEP_SIZES)
    before = sim.axis_state
    if AXIS_REPORT_ARM == "vulgar":
        after, direction, drives = _axis_expectation_step(
            before, sim.params, readout, step_size, sim.action_points)
        event_mode = "vulgar"
        readout_label = AXIS_VULGAR_EVENTS[tuple(readout)][0]
    else:
        after, direction, drives = _axis_channel_step(
            before, sim.params, readout, step_size, sim.action_points)
        event_mode = "channel"
    sim.axis_state = after
    log = {
        "mode": event_mode, "normalized_effect": direction,
        "applied_effect": direction, "rotation_angle": 0.0,
    }
    if events is not None:
        parts = destruction_parts((before.coordinates, after.coordinates),
                                  sim.params, sim.action_points)
        events.append({
            "step_index": step_index, "phase": phase, "source": "axis_report",
            "mode": event_mode, "effect": tuple(direction),
            "applied": tuple(direction), "applied_effect": tuple(direction),
            "effect_label": readout_label, "step_size": step_size,
            "rotation_angle": 0.0,
            "c": before.coordinates[0], "e": before.coordinates[1],
            "r": before.coordinates[2],
            "dc": after.coordinates[0] - before.coordinates[0],
            "de": after.coordinates[1] - before.coordinates[1],
            "dr": after.coordinates[2] - before.coordinates[2],
            "d": parts["d_before"], "dd": parts["dd"],
            "dd_contact": parts["dd_contact"], "dd_regard": parts["dd_regard"],
            "gate_out": parts["gate_out"],
            "action_points": sim.action_points,
            "readout": tuple(readout), "channel_drives": drives,
        })
    return log


def do_axis_landmark_switch(sim, rng, events, step_index, phase):
    """地标切换用单轴小位移，锁定未指定轴（exclusive）。"""
    single = [item for item in AXIS_EFFECTS if sum(abs(a) > 1e-12 for a in item[0]) == 1]
    effect, _ = rng.choice(single)
    return _axis_event(sim, rng, "axis_landmark", events, step_index, phase,
                       effect=effect, step_size=0.3, force_exclusive=True)


def do_axis_dungeon_segment(sim, rng, events, step_index, phase):
    """副本单段演化（一段占一个模拟步）。"""
    return _axis_event(sim, rng, "axis_dungeon", events, step_index, phase)


def start_axis_dungeon_delve(sim, rng, profile, events, step_index, phase):
    """开始一次副本深入：扣行动点、抽 5~12 段并执行首段；返回剩余段数。"""
    if not StateService.consume_action_points(sim, profile["dungeon_cost"]):
        return 0
    length = rng.randint(5, 12)
    do_axis_dungeon_segment(sim, rng, events, step_index, phase)
    return length - 1


def simulate_axes(preset: dict, steps: int, seed: int, profile: dict,
                  events: Optional[list] = None):
    """三轴模拟：返回 history；每步一条 dict。与旧 simulate 平级，互不调用。

    时间口径：一个模拟步对应一次推进（报告一条描述 / 副本一段 / 闲置一分钟拍）。
    报告步进按 ``AXIS_PHASE_WEIGHTS`` 占 ``AXIS_REPORT_EVENT_SHARE``（试跑 50%），
    走报告事件（``AXIS_REPORT_ARM`` 选通道臂、庸俗期待臂或沙盒直加/RHC 臂；
    每条实时扣 AP）；副本段与地标切换仍走原向量 + RHC 路径。副本 5~12 段逐段
    跨步执行；回落统一由 settle_idle 的分钟拍承担。随机种子按 ``seed:key`` 派生，
    避免同种子下各预设共用同一条事件序列、把一次抽样偏置放大成全体同向漂移。
    """
    rng = random.Random(f"{seed}:{preset['key']}")
    sim, _ = make_axis_sim(preset)
    driver = None
    if AXIS_REPORT_ARM in AXIS_SANDBOX_REPORT_ARMS:
        history = AxisHistory(arm=AXIS_REPORT_ARM)
        driver = _make_sandbox_arm(preset, AXIS_REPORT_ARM, seed)
        sim.sandbox_driver = driver
    else:
        history = []
    prev_coords = sim.axis_state.coordinates
    dungeon_left = 0
    for i in range(steps):
        if i > 0 and i % OFFLINE_INTERVAL < OFFLINE_BLOCK:
            phase = PHASE_OFFLINE
            dungeon_left = 0   # 离线块打断进行中的副本
            StateService.receive_action_points(sim, 100)
            neg_evolved = _axis_settle(sim, rng.randint(2, 5))
        else:
            neg_evolved = False
            if dungeon_left > 0:
                phase = PHASE_DUNGEON
                do_axis_dungeon_segment(sim, rng, events, i, phase)
                dungeon_left -= 1
            else:
                phase = rng.choices(list(AXIS_PHASE_WEIGHTS),
                                    weights=AXIS_PHASE_WEIGHTS.values())[0]
                if phase == PHASE_REPORT:
                    do_axis_report_step(sim, rng, profile, events, i, phase)
                    if rng.random() < 0.15:
                        do_axis_landmark_switch(sim, rng, events, i, phase)
                elif phase == PHASE_DUNGEON:
                    dungeon_left = start_axis_dungeon_delve(
                        sim, rng, profile, events, i, phase)
                else:
                    neg_evolved = _axis_settle(sim, 1)
            if profile["per_step_recovery"]:
                StateService.receive_action_points(
                    sim, profile["per_step_recovery"])
            # U8 后 AP 不再追加额外回落拍；回落统一由 settle_idle 的分钟拍承担。
        coords = sim.axis_state.coordinates
        parts = destruction_parts((prev_coords, coords), sim.params,
                                  sim.action_points)
        destruction = parts["d_after"]
        history.append({
            "step": i, "phase": phase,
            "contact": coords[0], "exposure": coords[1], "regard": coords[2],
            "destruction": destruction,
            "d_before": parts["d_before"], "dd": parts["dd"],
            "dd_contact": parts["dd_contact"], "dd_regard": parts["dd_regard"],
            "gate_out": parts["gate_out"],
            "action_points": sim.action_points,
            "outbound": sim.params.outbound_feedback_gain,
            "neg_evolved": neg_evolved,
        })
        prev_coords = coords
    if driver is not None:
        history.arm_summary = driver.summary()
    return history


# ==================== 退化检测 ====================

def _onset(flags, min_run=50):
    """返回首次连续满足 flags 达 min_run 步的起始下标；无则 None。"""
    run = 0
    for i, ok in enumerate(flags):
        run = run + 1 if ok else 0
        if run >= min_run:
            return i - min_run + 1
    return None


def _describe(history, idx):
    h = history[idx]
    return f"step {h['step']}（{h['phase']}）"


def detect_degeneracy(history) -> list:
    """返回问题描述列表；标注退化首次发生的位置与阶段。"""
    issues = []
    tail_len = min(200, len(history))

    si = [h["depth_intrusion"] for h in history]
    sd = [h["depth_destruction"] for h in history]
    intr = [h["intrusion"] for h in history]
    destr = [h["destruction"] for h in history]

    def bad(v):
        return v != v or abs(v) == float("inf")

    bads = [h["step"] for h in history
            if any(bad(h[k]) for k in ("intrusion", "destruction",
                                       "depth_intrusion", "depth_destruction"))]
    if bads:
        issues.append(f"出现 NaN/Inf（首次 step {bads[0]}）")

    for label, series, limit in (("介入度步长", si, 50.0), ("破坏性步长", sd, 50.0)):
        peak = max(abs(v) for v in series)
        if peak > limit:
            idx = next(i for i, v in enumerate(series) if abs(v) > limit)
            issues.append(f"{label}发散：|{label}| 峰值 {peak:.1f} > {limit}，"
                          f"始于 {_describe(history, idx)}")

    # 步长坍缩：连续 50 步步长接近 0（性格步长非零时才是异常）
    flags = [abs(a) < 1e-6 and abs(b) < 1e-6
             for a, b in zip(si, sd)]
    idx = _onset(flags)
    if idx is not None:
        issues.append(f"步长坍缩：步长持续为 0，始于 {_describe(history, idx)}")

    # 坐标贴边：连续 50 步贴在同一边界
    for label, series in (("介入度", intr), ("破坏性", destr)):
        for edge in (BOUND_LO, BOUND_HI):
            idx = _onset([abs(v - edge) < 1e-6 for v in series])
            if idx is not None:
                ratio = sum(1 for v in series[-tail_len:]
                            if abs(v - edge) < 1e-6) / tail_len
                issues.append(f"{label}长期贴边 {edge}（末段占比 {ratio:.0%}，"
                              f"始于 {_describe(history, idx)}）")
                break

    # 步长符号振荡：末段步长符号翻转次数
    for label, series in (("介入度步长", si[-tail_len:]), ("破坏性步长", sd[-tail_len:])):
        flips = sum(1 for a, b in zip(series, series[1:])
                    if a * b < 0 and abs(a) > 1e-6 and abs(b) > 1e-6)
        if flips > 60:
            issues.append(f"{label}高频振荡：末段符号翻转 {flips} 次")

    # 坐标静止：连续 50 步坐标完全不变但步长非零
    static = [i > 0 and abs(intr[i] - intr[i - 1]) < 1e-12
              and abs(destr[i] - destr[i - 1]) < 1e-12
              for i in range(len(history))]
    idx = _onset(static)
    if idx is not None:
        alive = max(abs(v) for v in si[idx:idx + 50] + sd[idx:idx + 50])
        if alive > 1e-6:
            issues.append(f"坐标静止：坐标不变但步长非零（|步长|≈{alive:.1f}），"
                          f"始于 {_describe(history, idx)}")
    return issues


def detect_axis_degeneracy(history) -> list:
    """三轴退化检测：对应设计稿 §4.5 五条自限 + 数值异常。

    检查：NaN/Inf、坐标越界、坐标长期贴边、坐标静止、派生破坏可复算。
    """
    issues = []
    tail_len = min(200, len(history))
    if not history:
        return issues

    def bad(v):
        return v != v or abs(v) == float("inf")

    bads = [h["step"] for h in history
            if any(bad(h[k]) for k in ("contact", "exposure", "regard",
                                       "destruction"))]
    if bads:
        issues.append(f"出现 NaN/Inf（首次 step {bads[0]}）")

    # 有界：坐标（门面已夹取，这里反查是否有漏网）
    out = [h["step"] for h in history
           if any(h[k] < axis_model.MIN_COORDINATE - 1e-9
                  or h[k] > axis_model.MAX_COORDINATE + 1e-9
                  for k in ("contact", "exposure", "regard"))]
    if out:
        issues.append(f"坐标越界（首次 step {out[0]}）")

    # 坐标长期贴边（三轴分别查）
    for i, label in enumerate(AXIS_LABELS):
        series = [h[AXIS_KEYS[i]] for h in history]
        for edge in (axis_model.MIN_COORDINATE, axis_model.MAX_COORDINATE):
            onset = _onset([abs(v - edge) < 1e-6 for v in series])
            if onset is not None:
                ratio = sum(1 for v in series[-tail_len:]
                            if abs(v - edge) < 1e-6) / tail_len
                issues.append(f"{label}长期贴边 {edge}（末段占比 {ratio:.0%}，"
                              f"始于 {_describe(history, onset)}）")
                break

    # 坐标静止：连续 50 步三轴完全不动
    static = []
    for i in range(len(history)):
        if i == 0:
            static.append(False)
            continue
        cur, prev = history[i], history[i - 1]
        static.append(all(abs(cur[k] - prev[k]) < 1e-12 for k in AXIS_KEYS))
    onset = _onset(static)
    if onset is not None:
        issues.append(f"坐标静止：连续 50 步三轴不变，"
                      f"始于 {_describe(history, onset)}")

    # 历史对照 d 可复算：每步从坐标与出射增益重算，和历史行对比
    mismatch = [h["step"] for h in history
                if not bad(h["destruction"])
                and abs(h["destruction"] - _legacy_derived_destruction(
                    h["contact"], h["regard"], h["outbound"])) > 1e-9]
    if mismatch:
        issues.append(f"派生破坏不可复算（首次 step {mismatch[0]}）")
    return issues


# ==================== 绘图 ====================

def _preset_ident(preset: dict) -> str:
    """图表 / 打印用的预设标识：key 与 name 相同时不重复。"""
    if preset["key"] == preset["name"]:
        return preset["name"]
    return f"{preset['name']}·{preset['key']}"


def _explore_depth_stats(preset: dict, history: list) -> tuple:
    """探索深度诊断：(角色字段值, 实际 alpha_a, 有符号偏移, 三轴各有符号偏移)。

    有符号偏移 = 轨迹（去前 20% 预热带）相对基线的均值，基线 None 轴取 2.5。
    正值=整体趋向高坐标、负值=趋向低坐标；这是"探索深度"语义的直接观测量。
    """
    row = preset["axis_row"]
    ed_field = float(row.get("explore_depth", 0.0))
    alpha_a = max(-0.5, min(0.5, ed_field))
    base = tuple(2.5 if b is None else float(b) for b in row["baseline"])
    warm = len(history) // 5
    series = ([], [], [])
    for h in history[warm:]:
        for i, key in enumerate(("contact", "exposure", "regard")):
            series[i].append(h[key] - base[i])
    per_axis = tuple(st.mean(s) if s else 0.0 for s in series)
    all_vals = [v for s in series for v in s]
    signed = st.mean(all_vals) if all_vals else 0.0
    return ed_field, alpha_a, signed, per_axis


def _source_tag(preset: dict) -> str:
    return preset.get("source", "")


def _shade_phases(ax, history):
    start = 0
    for i in range(1, len(history) + 1):
        if i == len(history) or history[i]["phase"] != history[start]["phase"]:
            ax.axvspan(history[start]["step"], history[i - 1]["step"],
                       color=PHASE_COLORS.get(history[start]["phase"], "#ffffff"),
                       alpha=0.6, lw=0)
            start = i


def warn_stale_outputs(out_dir: Path, presets: list, trajectory: bool) -> None:
    """提示输出目录里不属于本次预设的历史产物（换过预设集合时会留下）。

    只提示、不删除：`_out/` 是产物目录，但删文件一律交给用户，工具不越界。
    调用方在 `--only` 子集运行时应跳过（那会把本次没跑的预设全报成"历史"）。
    """
    if not out_dir.is_dir():
        return
    prefix = "traj_" if trajectory else "track_"
    expected = {f"{prefix}{p['key']}.png" for p in presets} | {"track_overview.png"}
    stale = sorted(name for name in os.listdir(out_dir)
                   if name.startswith(prefix) and name.endswith(".png")
                   and name not in expected)
    if stale:
        print(f"    提示：{out_dir} 里有 {len(stale)} 张不属于本次预设的历史图片"
              f"（预设集合改过？）——工具不自动删除，可自行清理：")
        print("        " + "、".join(stale))


def _savefig(fig, path: Path) -> Path:
    """保存图片；目标被占用（如看图软件锁定）时退避到带序号的文件名。"""
    for candidate in [path] + [path.with_name(f"{path.stem}_{i}{path.suffix}")
                               for i in range(1, 4)]:
        try:
            fig.savefig(candidate, dpi=130)
            return candidate
        except OSError as e:
            print(f"    写入 {candidate.name} 失败（{e.strerror}），尝试备选文件名")
    raise OSError(f"无法写入图片：{path}")


def plot_character(preset, history, out_dir: Path, profile: dict,
                   pack: Optional[BehaviorPackInfo] = None) -> Path:
    steps = [h["step"] for h in history]
    fig, axes = plt.subplots(3, 1, figsize=(12, 9.5), sharex=True,
                             gridspec_kw={"height_ratios": [3, 2, 1.2]})
    ax1, ax2, ax3 = axes

    _shade_phases(ax1, history)
    ax1.plot(steps, [h["intrusion"] for h in history], color="#c0392b", lw=1.2,
             label="介入度")
    ax1.plot(steps, [h["destruction"] for h in history], color="#2471a3", lw=1.2,
             label="破坏性")
    for bound in (BOUND_LO, BOUND_HI):
        ax1.axhline(bound, color="gray", ls="--", lw=0.8)
    ax1.set_ylim(0, 5)
    ax1.set_ylabel("坐标")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    ax1.set_title(f"{_preset_ident(preset)}（{_source_tag(preset)}｜{profile['label']}"
                  f"{pack_note}）演化轨迹  "
                  f"敏感={preset['sensitivity']} 重力={preset['gravity']} "
                  f"步长=({preset['depth_intrusion']},{preset['depth_destruction']}) "
                  f"个性强度={preset['skip_base_prob']}")
    ax1.legend(loc="upper right", fontsize=9, ncols=2)

    _shade_phases(ax2, history)
    ax2.plot(steps, [h["depth_intrusion"] for h in history], color="#e67e22", lw=1.1,
             label="介入度步长（二阶）")
    ax2.plot(steps, [h["depth_destruction"] for h in history], color="#8e44ad", lw=1.1,
             label="破坏性步长（二阶）")
    ax2.plot(steps, [h["strategy"] for h in history], color="#7f8c8d", lw=1.0,
             ls=":", label="策略值")
    ax2.axhline(0, color="gray", ls="--", lw=0.8)
    ax2.set_ylabel("步长 / 策略值")
    ax2.legend(loc="upper right", fontsize=9, ncols=3)

    _shade_phases(ax3, history)
    ax3.plot(steps, [h["action_points"] for h in history], color="#2c3e50", lw=1.1)
    ax3.axhline(50, color="#c0392b", ls="--", lw=0.8)
    ax3.text(steps[-1], 52, "负向演化阈值 50", ha="right", fontsize=8, color="#c0392b")
    ax3.set_ylabel("行动点")
    ax3.set_xlabel("模拟步")
    ax3.set_ylim(0, max(105, max(h["action_points"] for h in history) + 5))

    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in PHASE_COLORS.values()]
    ax3.legend(handles, list(PHASE_COLORS), loc="upper left", fontsize=8, ncols=4)
    fig.tight_layout()
    out = _savefig(fig, out_dir / f"track_{preset['key']}.png")
    plt.close(fig)
    return out


def plot_overview(results, out_dir: Path, profile: dict,
                  pack: Optional[BehaviorPackInfo] = None, ncols: int = 3) -> Path:
    """各性格坐标轨迹总览。预设变多后按网格排布，避免一张图拉到几十英寸高。"""
    n = len(results)
    ncols = max(1, min(ncols, n))
    nrows = (n + ncols - 1) // ncols
    fig, _ = plt.subplots(nrows, ncols, figsize=(5.0 * ncols, 2.1 * nrows),
                          sharex=True, squeeze=False)
    axes = fig.axes
    for ax, (preset, history, _) in zip(axes, results):
        steps = [h["step"] for h in history]
        ax.plot(steps, [h["intrusion"] for h in history], color="#c0392b", lw=1.0,
                label="介入度")
        ax.plot(steps, [h["destruction"] for h in history], color="#2471a3", lw=1.0,
                label="破坏性")
        ax.set_ylim(0, 5)
        ax.set_title(f"{_preset_ident(preset)}（{_source_tag(preset)}）", fontsize=9)
        for bound in (BOUND_LO, BOUND_HI):
            ax.axhline(bound, color="gray", ls="--", lw=0.6)
    for ax in axes[n:]:      # 末行多余的空位
        ax.axis("off")
    axes[0].legend(loc="upper right", fontsize=8, ncols=2)
    for ax in axes[n - ncols:n]:   # 最后一行的横轴标签
        ax.set_xlabel("模拟步")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    fig.suptitle(f"各性格坐标轨迹总览（{profile['label']}{pack_note}，共 {n} 条）")
    fig.tight_layout()
    out = _savefig(fig, out_dir / "track_overview.png")
    plt.close(fig)
    return out


def _axis_params_title(preset: dict) -> str:
    row = preset["axis_row"]
    base = tuple("未定" if v is None else f"{v:g}" for v in row["baseline"])
    depth = float(row.get("explore_depth", 0.0))
    return (f"基线=({base[0]},{base[1]},{base[2]}) r_in={row['r_in']:g} "
            f"r_out={row['r_out']:g} sigma={row['sigma']:g} "
            f"gamma={row['gamma']:g} 探索深度={depth:+.2f} "
            f"RHC={preset.get('rhc_arm', 'on')}")


def plot_character_axes(preset, history, out_dir: Path, profile: dict,
                        pack: Optional[BehaviorPackInfo] = None) -> Path:
    """三轴角色图：三轴坐标 / 派生破坏 d / Δd 双轴分解 / 行动点。"""
    steps = [h["step"] for h in history]
    fig, axes = plt.subplots(4, 1, figsize=(12, 11.5), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1.4, 2.0, 1.2]})
    a1, a3, a4, a5 = axes
    colors = ("#c0392b", "#2471a3", "#8e44ad")

    _shade_phases(a1, history)
    for i, label in enumerate(AXIS_LABELS):
        a1.plot(steps, [h[AXIS_KEYS[i]] for h in history],
                color=colors[i], lw=1.2, label=label)
    for bound in (axis_model.MIN_COORDINATE, axis_model.MAX_COORDINATE):
        a1.axhline(bound, color="gray", ls="--", lw=0.8)
    a1.set_ylim(0, 5)
    a1.set_ylabel("三轴坐标")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    a1.set_title(f"{_preset_ident(preset)}（{_source_tag(preset)}｜{profile['label']}"
                 f"{pack_note}）三轴演化轨迹  {_axis_params_title(preset)}", fontsize=10)
    a1.legend(loc="upper right", fontsize=9, ncols=3)

    _shade_phases(a3, history)
    a3.plot(steps, [h["destruction"] for h in history], color="#16a085", lw=1.1,
            label="派生破坏 d")
    a3.set_ylim(0, 5)
    a3.set_ylabel("派生破坏 d")
    a3.legend(loc="upper right", fontsize=9)

    # Δd 分解：接触贡献 + 俯视贡献两段堆叠，净 Δd 单独折线（应避免看不清，画在另一 y 轴）
    _shade_phases(a4, history)
    dc = [h["dd_contact"] for h in history]
    dr = [h["dd_regard"] for h in history]
    a4.bar(steps, dc, width=1.0, color="#c0392b", alpha=0.65, label="接触贡献 Δd_c")
    a4.bar(steps, dr, width=1.0, bottom=dc, color="#8e44ad", alpha=0.65,
           label="俯视贡献 Δd_r")
    a4.axhline(0, color="gray", lw=0.8)
    a4.set_ylabel("Δd 分解")
    a4_twin = a4.twinx()
    a4_twin.plot(steps, [h["dd"] for h in history], color="#16a085", lw=1.0,
                 label="净 Δd")
    a4_twin.set_ylabel("净 Δd", color="#16a085")
    a4_twin.tick_params(axis="y", labelcolor="#16a085")
    h1, l1 = a4.get_legend_handles_labels()
    h2, l2 = a4_twin.get_legend_handles_labels()
    a4.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8, ncols=3)

    _shade_phases(a5, history)
    a5.plot(steps, [h["action_points"] for h in history], color="#2c3e50", lw=1.1)
    a5.axhline(AXIS_AP_NEUTRAL, color="#c0392b", ls="--", lw=0.8)
    a5.text(steps[-1], AXIS_AP_NEUTRAL + 2, "低行动点阈值 50", ha="right",
            fontsize=8, color="#c0392b")
    a5.set_ylabel("行动点")
    a5.set_xlabel("模拟步")
    a5.set_ylim(0, max(105, max(h["action_points"] for h in history) + 5))

    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in PHASE_COLORS.values()]
    a5.legend(handles, list(PHASE_COLORS), loc="upper left", fontsize=8, ncols=4)
    fig.tight_layout()
    out = _savefig(fig, out_dir / f"track_{preset['key']}.png")
    plt.close(fig)
    return out


def plot_overview_axes(results, out_dir: Path, profile: dict,
                       pack: Optional[BehaviorPackInfo] = None, ncols: int = 3) -> Path:
    """三轴总览：每条性格一张小图，画三轴坐标。"""
    n = len(results)
    ncols = max(1, min(ncols, n))
    nrows = (n + ncols - 1) // ncols
    fig, _ = plt.subplots(nrows, ncols, figsize=(5.0 * ncols, 2.3 * nrows),
                          sharex=True, squeeze=False)
    axes = fig.axes
    colors = ("#c0392b", "#2471a3", "#8e44ad")
    for ax, (preset, history, _) in zip(axes, results):
        steps = [h["step"] for h in history]
        for i, label in enumerate(AXIS_LABELS):
            ax.plot(steps, [h[AXIS_KEYS[i]] for h in history],
                    color=colors[i], lw=1.0, label=label)
        ax.set_ylim(0, 5)
        ax.set_title(f"{_preset_ident(preset)}（{_source_tag(preset)}）", fontsize=9)
        for bound in (axis_model.MIN_COORDINATE, axis_model.MAX_COORDINATE):
            ax.axhline(bound, color="gray", ls="--", lw=0.6)
    for ax in axes[n:]:
        ax.axis("off")
    axes[0].legend(loc="upper right", fontsize=8, ncols=3)
    for ax in axes[n - ncols:n]:
        ax.set_xlabel("模拟步")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    fig.suptitle(f"各性格三轴坐标总览（{profile['label']}{pack_note}，共 {n} 条）")
    fig.tight_layout()
    out = _savefig(fig, out_dir / "track_overview.png")
    plt.close(fig)
    return out


def _axis_occupancy(history) -> tuple:
    """观测口径（0.5 起、0.5 一格）的 8×8 占用格数与 Shannon 熵（bit）。

    低于巨大娘观测下界 0.5 的样本并入首格。
    """
    bins = 8
    counts = [[0] * bins for _ in range(bins)]
    for h in history:
        i = min(bins - 1, max(0, int((h["contact"] - 0.5) / 0.5)))
        j = min(bins - 1, max(0, int((h["regard"] - 0.5) / 0.5)))
        counts[j][i] += 1
    total = sum(sum(row) for row in counts)
    cells = sum(1 for row in counts for value in row if value > 0)
    entropy = 0.0
    for row in counts:
        for value in row:
            if value:
                p = value / total
                entropy -= p * math.log2(p)
    return cells, entropy


def _axis_tail_positions(history, count: int = 5) -> list:
    """去预热轨迹上的等距代表坐标（供微观反应探针采样场作用）。"""
    tail = history[len(history) // 5:]
    if not tail:
        return []
    count = min(count, len(tail))
    if count == 1:
        indexes = [0]
    else:
        indexes = sorted({round(k * (len(tail) - 1) / (count - 1))
                          for k in range(count)})
    return [tuple(tail[i][axis] for axis in AXIS_KEYS) for i in indexes]


def axis_distribution_summary(preset: dict, history: list) -> dict:
    """单角色长时分布结论（与 evolution_dump 报告同口径）。

    包含去预热三轴均值、相对基线的有符号偏移（总/分轴）、探索深度字段与
    实际 alpha_a、观测占用格与熵、末段贴边率、末段破坏与 Δd 归因、退化检测。
    供性格体检工具直接取用，避免另立一套长时口径。
    """
    steps = len(history)
    if not steps:
        raise ValueError("空轨迹，无法给出长时分布结论")
    warm = steps // 5
    tail = history[warm:] or history[-1:]
    means = {axis: st.mean(h[axis] for h in tail) for axis in AXIS_KEYS}
    ed_field, alpha_a, signed, per_axis = _explore_depth_stats(preset, history)
    cells, entropy = _axis_occupancy(history)
    recent = history[-min(200, steps):]
    edge_hits = sum(
        1 for h in recent
        for key in ("contact", "regard")
        if abs(h[key] - axis_model.MIN_COORDINATE) < 1e-6
        or abs(h[key] - axis_model.MAX_COORDINATE) < 1e-6)
    last = history[-1]
    return {
        "steps": steps,
        "warmup": warm,
        "means": means,
        "signed_offset": signed,
        "per_axis_offset": list(per_axis),
        "explore_depth": ed_field,
        "alpha_a": alpha_a,
        "occupancy_cells": cells,
        "entropy_bits": entropy,
        "edge_ratio": edge_hits / (2 * len(recent)),
        "last": {
            "contact": last["contact"], "exposure": last["exposure"],
            "regard": last["regard"], "destruction": last["destruction"],
            "gate_out": last["gate_out"],
        },
        "destruction": {
            "start": history[0]["d_before"], "end": last["destruction"],
            "net_delta": sum(h["dd"] for h in history),
            "contact_contrib": sum(h["dd_contact"] for h in history),
            "regard_contrib": sum(h["dd_regard"] for h in history),
        },
        "issues": detect_axis_degeneracy(history),
    }


def axis_long_run_distribution(preset: dict, steps: int = 400,
                               seed: int = 20260919,
                               profile_key: str = "ap_moderate") -> dict:
    """按 evolution_dump 口径跑一次长时模拟，返回分布结论与微观探针抽样坐标。

    体检工具只调用本函数取长时结论，不在自己那里另写模拟或口径。
    返回的 ``samples`` 是去预热轨迹上的代表坐标，供微观反应探针复用。
    """
    if profile_key not in AP_PROFILES:
        raise KeyError(f"未知 AP 档：{profile_key}")
    history = simulate_axes(preset, steps, seed, AP_PROFILES[profile_key])
    summary = axis_distribution_summary(preset, history)
    summary["samples"] = _axis_tail_positions(history)
    return summary


def plot_pattern_overview_axes(results, out_dir: Path, profile: dict,
                               pack: Optional[BehaviorPackInfo] = None,
                               ncols: int = 3) -> Path:
    """性格图样总览：接触×俯视散点按示人着色，标注占用格数与熵。

    RHC 的目标不是把同一图样平移，而是让不同角色在相平面里走出不同形状；
    这张图与 report.md 的图样诊断表一起用来肉眼判断该目标是否达成。
    """
    n = len(results)
    ncols = max(1, min(ncols, n))
    nrows = (n + ncols - 1) // ncols
    fig, axes_grid = plt.subplots(nrows, ncols, figsize=(4.6 * ncols, 4.0 * nrows),
                                  squeeze=False)
    axes = list(axes_grid.ravel())
    for ax, (preset, history, _) in zip(axes, results):
        cells, entropy = _axis_occupancy(history)
        sc = ax.scatter([h["contact"] for h in history],
                        [h["regard"] for h in history],
                        c=[h["exposure"] for h in history], cmap="viridis",
                        vmin=0.5, vmax=4.5, s=5, alpha=0.45)
        base = preset["axis_row"]["baseline"]
        bc = 2.5 if base[0] is None else float(base[0])
        br = 2.5 if base[2] is None else float(base[2])
        ax.scatter([bc], [br], marker="*", s=130, color="#e74c3c",
                   edgecolor="white", zorder=3, label="基线锚点")
        ax.set_xlim(0.5, 4.5)
        ax.set_ylim(0.5, 4.5)
        ax.set_aspect("equal")
        ax.set_xticks((0.5, 1.5, 2.5, 3.5, 4.5))
        ax.set_yticks((0.5, 1.5, 2.5, 3.5, 4.5))
        ax.grid(color="#dfe4e6", lw=0.6)
        ax.set_xlabel("接触")
        ax.set_ylabel("俯视")
        ax.set_title(f"{_preset_ident(preset)}｜格 {cells} 熵 {entropy:.2f}bit",
                     fontsize=9)
        ax.legend(loc="upper left", fontsize=7)
    for ax in axes[n:]:
        ax.axis("off")
    if results:
        cax = fig.add_axes([0.925, 0.12, 0.016, 0.74])
        fig.colorbar(sc, cax=cax, label="示人（颜色）")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    arm = results[0][0].get("rhc_arm", "on") if results else "on"
    fig.suptitle(f"性格图样：接触×俯视（RHC={arm}，{profile['label']}{pack_note}）",
                 y=0.995)
    fig.tight_layout(rect=(0.0, 0.0, 0.91, 0.96))
    out = _savefig(fig, out_dir / "pattern_overview.png")
    plt.close(fig)
    return out


def plot_destruction_delta_overview(results, out_dir: Path, profile: dict,
                                    pack: Optional[BehaviorPackInfo] = None,
                                    ncols: int = 3) -> Path:
    """破坏性变化总览：每个性格两条曲线——派生破坏 d（上）与 Δd 双轴贡献（下）。"""
    n = len(results)
    ncols = max(1, min(ncols, n))
    nrows = (n + ncols - 1) // ncols
    fig, axes = plt.subplots(2 * nrows, ncols, figsize=(5.0 * ncols, 3.4 * nrows),
                             sharex=True, squeeze=False)
    for col, (preset, history, _) in enumerate(results):
        row = col // ncols
        a_top, a_bot = axes[2 * row][col % ncols], axes[2 * row + 1][col % ncols]
        steps = [h["step"] for h in history]
        a_top.plot(steps, [h["destruction"] for h in history], color="#16a085", lw=1.0)
        a_top.set_ylabel("d")
        a_top.set_ylim(0, 5)
        for bound in (axis_model.OBSERVATION_MIN_COORDINATE,
                      axis_model.MAX_COORDINATE):
            a_top.axhline(bound, color="gray", ls="--", lw=0.6)
        a_top.set_title(f"{_preset_ident(preset)}（{_source_tag(preset)}）", fontsize=9)

        dc = [h["dd_contact"] for h in history]
        dr = [h["dd_regard"] for h in history]
        a_bot.bar(steps, dc, width=1.0, color="#c0392b", alpha=0.6, label="接触")
        a_bot.bar(steps, dr, width=1.0, bottom=dc, color="#8e44ad", alpha=0.6,
                  label="俯视")
        a_bot.plot(steps, [h["dd"] for h in history], color="#16a085", lw=0.9,
                   label="净 Δd")
        a_bot.axhline(0, color="gray", lw=0.7)
        a_bot.set_ylabel("Δd")
        if col % ncols == 0:
            a_bot.legend(fontsize=7, loc="upper right", ncols=3)
    for ax in axes.ravel():
        if not ax.has_data():
            ax.axis("off")
    for ax in axes[2 * nrows - 1]:
        ax.set_xlabel("模拟步")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    fig.suptitle(f"派生破坏及其双轴变化总览（{profile['label']}{pack_note}，共 {n} 条）")
    fig.tight_layout()
    out = _savefig(fig, out_dir / "destruction_delta_overview.png")
    plt.close(fig)
    return out


# ==================== 报告 ====================

def write_report(results, out_dir: Path, args, profile_key: str,
                 pack: Optional[BehaviorPackInfo] = None) -> Path:
    profile = AP_PROFILES[profile_key]
    by_source = {}
    for preset, _, _ in results:
        by_source[_source_tag(preset)] = by_source.get(_source_tag(preset), 0) + 1
    source_summary = "、".join(f"{k} {v} 条" for k, v in by_source.items())
    lines = ["# 演化模型二阶退化检测报告", "",
             f"- 消耗习惯：{profile['label']}（报告 {profile['report_cost']} 点/次，"
             f"副本 {profile['dungeon_cost']} 点/次，"
             f"每步回复 {profile['per_step_recovery']} 点）",
             f"- 预设构成：{source_summary}，共 {len(results)} 条",
             f"- 模拟步数：{args.steps}，随机种子：{args.seed}",
             f"- 离线块：每 {OFFLINE_INTERVAL} 步插入 {OFFLINE_BLOCK} 步",
             "- 行为构成：报告步进 45%（含 15% 概率地标切换）、副本演化 30%、闲置衰减 25%",
             ""]
    lines += pack_report_lines(pack)
    lines += [
        "| 角色 | 来源 | 末段介入度 | 末段破坏性 | 末段介入度步长 | 末段破坏性步长 | 峰值|步长| | 负向演化触发率 | 结论 |",
        "|---|---|---|---|---|---|---|---|---|"]
    for preset, history, issues in results:
        last = history[-1]
        peak = max(max(abs(h["depth_intrusion"]) for h in history),
                   max(abs(h["depth_destruction"]) for h in history))
        neg_rate = sum(1 for h in history if h["neg_evolved"]) / len(history)
        verdict = "✅ 未检出退化" if not issues else "⚠️ " + "；".join(issues)
        lines.append(
            f"| {_preset_ident(preset)} | {_source_tag(preset)} "
            f"| {last['intrusion']:.2f} | {last['destruction']:.2f} "
            f"| {last['depth_intrusion']:.2f} | {last['depth_destruction']:.2f} "
            f"| {peak:.1f} | {neg_rate:.0%} | {verdict} |")
    lines += ["",
              "> 判定口径：步长发散（|步长|>50）、步长坍缩（末段持续为 0）、",
              "> 坐标长期贴边（末段 60% 以上贴 0.5/4.5）、步长高频振荡（末段符号翻转>60 次）、",
              "> 坐标静止（步长非零但坐标不变）、NaN/Inf。末段 = 最后 200 步。",
              ">",
              "> 注意：某一路径的步长与对应性格值同时为 0 的性格（`疏离` 两步长全 0、",
              "> `适应` 破坏性步长 0、`游戏` 介入度步长 0）会命中「步长坍缩」/「长期贴边」——",
              "> 那是**性格数据本身**决定的静止，不是模型退化。"]
    out = out_dir / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def _counts_text(counts: dict) -> str:
    if not counts:
        return "—"
    return "、".join(
        f"{key} {value}"
        for key, value in sorted(counts.items(),
                                 key=lambda item: (-item[1], str(item[0]))))


def _sandbox_report_arm_lines(results) -> list:
    """沙盒报告臂的独立汇总表；旧臂无摘要时返回空。"""
    if AXIS_REPORT_ARM not in AXIS_SANDBOX_REPORT_ARMS:
        return []
    summaries = [getattr(history, "arm_summary", None)
                 for _, history, _ in results]
    if all(summary is None for summary in summaries):
        return []
    lines = []
    if AXIS_REPORT_ARM == "simple_add":
        lines += ["", "## 沙盒直加臂汇总（报告步进）", "",
                  "> 事实谓词来自共享沙盒场景时间线；增量 = 极性 × 性格增益 × 尺度 × 0.25，"
                  "单轴夹取，禁用轴先屏蔽；不构造 q、不走 RHC。",
                  "",
                  "| 角色 | 事实数 | 谓词分布 | 通道分布 | 三轴累计实际增量 | 屏蔽数 |",
                  "|---|---|---|---|---|---|"]
        for (preset, _, _), summary in zip(results, summaries):
            if not summary:
                continue
            axis = summary.get("axis_applied", (0.0, 0.0, 0.0))
            lines.append(
                f"| {_preset_ident(preset)} | {summary.get('facts', 0)} "
                f"| {_counts_text(summary.get('predicates', {}))} "
                f"| {_counts_text(summary.get('channels', {}))} "
                f"| ({axis[0]:+.2f}/{axis[1]:+.2f}/{axis[2]:+.2f}) "
                f"| {summary.get('masked', 0)} |")
        return lines

    lines += ["", "## 沙盒 RHC 臂汇总（报告步进）", ""]
    first = next((summary for summary in summaries if summary), None)
    if first:
        lines += [
            f"> 规则版本 `{first.get('rule_version', '')}`，内核臂 "
            f"`{first.get('kernel_arm', '')}`，尺度 {first.get('scale', 0):g}，"
            f"重复衰减 {first.get('repeat_decay', 0):g}/下限 "
            f"{first.get('repeat_floor', 0):g}；合法项不足 2 时只比较不行动。",
            ""]
    lines += [
        "| 角色 | 结算 | 仅比较 | 仅比较原因 | 行为分布 | 选择分布 | "
        "直接轴计数(接/示/俯) | 激活(单/双/无) | 重复折减 | 最大转角(°) | "
        "最大场权 | 终局 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (preset, _, _), summary in zip(results, summaries):
        if not summary:
            continue
        direct = summary.get("direct_axes", (0, 0, 0))
        activation = summary.get("activation", {})
        lines.append(
            f"| {_preset_ident(preset)} | {summary.get('settled', 0)} "
            f"| {summary.get('comparison_only', 0)} "
            f"| {_counts_text(summary.get('comparison_reasons', {}))} "
            f"| {_counts_text(summary.get('behaviors', {}))} "
            f"| {_counts_text(summary.get('choices', {}))} "
            f"| ({direct[0]}/{direct[1]}/{direct[2]}) "
            f"| ({activation.get('single', 0)}/"
            f"{activation.get('dual', 0)}/{activation.get('none', 0)}) "
            f"| {summary.get('repeat_decayed', 0)} "
            f"| {summary.get('max_rotation_deg', 0.0):.2f} "
            f"| {summary.get('max_field_weight', 0.0):.2f} "
            f"| {summary.get('endgame_reason') or '—'} |")
    return lines


def write_report_axes(results, out_dir: Path, args, profile_key: str,
                      pack: Optional[BehaviorPackInfo] = None) -> Path:
    profile = AP_PROFILES[profile_key]
    by_source = {}
    for preset, _, _ in results:
        by_source[_source_tag(preset)] = by_source.get(_source_tag(preset), 0) + 1
    source_summary = "、".join(f"{k} {v} 条" for k, v in by_source.items())

    # 参数越界提示：汇总各预设的手改参数警告（含夹取口径）
    warned = []
    for preset, _, _ in results:
        _, warnings = axis_params_for(preset)
        _, trait_warnings = axis_traits_for(preset)
        warnings = warnings + trait_warnings
        if warnings:
            warned.append(f"- {preset['name']}：" + "；".join(warnings))
    warn_block = (["## 参数校验提示", ""] + warned + [""] ) if warned else []

    if AXIS_REPORT_ARM == "simple_add":
        ed_note = ("非报告事件把角色 explore_depth 写入 RHC 轴向分量 alpha_a；"
                   "simple_add 报告臂不经过 RHC 场，探索深度不参与直加位移")
    elif AXIS_REPORT_ARM == "rhc":
        ed_note = ("非报告事件与沙盒 RHC 报告臂把角色 explore_depth 写入 RHC "
                   "轴向分量 alpha_a（螺旋场），报告步的 AP 只进入反馈权重")
    else:
        ed_note = ("非报告事件把角色 explore_depth 写入 RHC 轴向分量 alpha_a；"
                   "报告事件改为 AP 通道 = (AP/100) × explore_depth 沿对角轴乘算")
    if AXIS_REPORT_ARM == "vulgar":
        arm_note = ("- **本轮试跑（庸俗期待臂 vulgar）**：报告步进事件按固定期望"
                    "向量演化，占事件 "
                    f"{AXIS_REPORT_EVENT_SHARE:.0%}；其余副本/地标事件仍走原向量 + RHC")
        event_note = (
            "- 报告事件（庸俗期待演化指令：条件→固定向量，符号不来自性格）："
            + "；".join(
                f"{label}→({vec[0]:+.0f},{vec[1]:+.0f},{vec[2]:+.0f})"
                for _, (label, vec) in AXIS_VULGAR_EVENTS.items())
            + f"；四类均衡抽取，向量×{AXIS_VULGAR_GAIN:g} 后叠加 AP 通道再归一；"
            "不经过 RHC 旋转；每出一条描述先实时扣 "
            f"{AXIS_REPORT_AP_COST} AP 再结算")
        ap_note = (f"- AP 通道：gain={AXIS_AP_CHANNEL_GAIN:g} × (AP/100) × explore_depth，"
                   "沿三轴对角（三轴同加）；"
                   "性格仅经 AP 通道（explore_depth）与非报告事件参与")
    elif AXIS_REPORT_ARM == "simple_add":
        arm_note = ("- **本轮试跑（沙盒直加臂 simple_add）**：报告步进事件由沙盒"
                    "地标事实直加取代，占事件 "
                    f"{AXIS_REPORT_EVENT_SHARE:.0%}；其余副本/地标事件仍走原向量 + RHC")
        event_note = (
            "- 报告事件（沙盒事实 → 直加谓词，不构造 q、不走 RHC、无固定期待向量）："
            "共用沙盒场景时间线 `build_world_timeline`；谓词 `beheld_enter`（被看情境→示人）、"
            "`contact_effect`/`contact_resisted`（接触损坏/被扛住→接触）、"
            "`occupants_above`/`occupied_structure_damaged`（含人地标→俯视）；"
            "增量 = 极性 × 性格增益 × 尺度 × 0.25，单轴夹取、禁用轴先屏蔽；"
            f"每报告步先实时扣 {AXIS_REPORT_AP_COST} AP 再结算")
        ap_note = ("- AP：simple_add 的位移不读取 AP（直加只看事实谓词、性格增益与尺度）；"
                   "AP 仅随报告步进/非报告事件变化，并参与非报告事件的 RHC 路径；"
                   "角色浅层特质由影子表 r_in/r_out/基线/探索深度映射，"
                   "不新增表字段")
    elif AXIS_REPORT_ARM == "rhc":
        arm_note = ("- **本轮试跑（沙盒 RHC 臂 rhc）**：报告步进事件由沙盒比较链"
                    "取代，占事件 "
                    f"{AXIS_REPORT_EVENT_SHARE:.0%}；其余副本/地标事件仍走原向量 + RHC")
        event_note = (
            "- 报告事件（沙盒场景机会 → 选择 → 世界结算一次 → 评价 q → 原解析 RHC）："
            "共用沙盒场景时间线 `build_world_timeline`；机会按 `scene:landmark:kind` "
            "派生并去重，合法项不足 2 时只比较不行动；世界随机流按机会 ID 派生；"
            "重复折减按行为族累计，默认 `ARM_ORIGINAL_RHC`（`abs_torque=False`）；"
            f"每报告步先实时扣 {AXIS_REPORT_AP_COST} AP，再以扣后 AP 送入内核")
        ap_note = (f"- AP：每报告步统一先实时扣 {AXIS_REPORT_AP_COST} AP 报告成本；"
                   "选中动作再按沙盒链扣 `action_ap_cost`（记入事件审计字段），"
                   "扣后 AP 送入 RHC 反馈权重；"
                   "角色浅层特质由影子表 r_in/r_out/基线/探索深度映射，不新增表字段")
    else:
        arm_note = ("- **本轮试跑（描述通道臂 channel）**：报告步进事件按描述通道"
                    f"解释，占事件 {AXIS_REPORT_EVENT_SHARE:.0%}；"
                    "其余副本/地标事件仍走原向量 + RHC")
        event_note = (
            f"- 报告事件：读出 (入射, 出射) 四类均衡（"
            f"{', '.join(label for _, label in AXIS_REPORT_READOUTS)}）；"
            "r_in/r_out 直接按增益生成方向（r_in>0 压示人/俯视、r_out>0 推接触/俯视）；"
            "不经过 RHC 旋转；每出一条描述先实时扣 "
            f"{AXIS_REPORT_AP_COST} AP 再结算")
        ap_note = (f"- AP 通道：gain={AXIS_AP_CHANNEL_GAIN:g} × (AP/100) × explore_depth，"
                   "沿三轴对角；俯视取入射/出射半权 + AP")
    lines = ["# 三轴状态模型影子模拟报告", "",
             arm_note,
             event_note,
             ap_note,
             "- 非报告事件效果：**正负成对占位向量**（零均值；单轴/双轴推拉，非真实语料标注），"
             "`natural`/`exclusive` 按 25% 抽样；不代表真实手感",
             f"- 消耗习惯：{profile['label']}（报告事件 {AXIS_REPORT_AP_COST} 点/条实时扣，"
             f"原报告成本 {profile['report_cost']} 点/次暂不用于报告步进；"
             f"副本 {profile['dungeon_cost']} 点/次，"
             f"每步回复 {profile['per_step_recovery']} 点）",
             f"- 预设构成：{source_summary}，共 {len(results)} 条",
             f"- 模拟步数：{args.steps}，随机种子：{args.seed}",
             f"- 离线块：每 {OFFLINE_INTERVAL} 步插入 {OFFLINE_BLOCK} 步",
             "- 时间口径：一个模拟步 = 一次推进（报告一条描述 / 副本一段 / 闲置一分钟拍），"
             "副本 5~12 段逐段跨步执行",
             "- 行为构成（空闲步抽新动作，离线块除外）："
             f"报告步进 {AXIS_PHASE_WEIGHTS[PHASE_REPORT]:.1%}（含 15% 地标切换）、"
             f"副本演化 {AXIS_PHASE_WEIGHTS[PHASE_DUNGEON]:.1%}、"
             f"闲置衰减 {AXIS_PHASE_WEIGHTS[PHASE_IDLE]:.1%}；"
             "报告事件实时扣 AP / 非报告事件仍按原 AP 规则",
             "- 内核模型（非报告事件）：RHC 采纳配置（唯一口径，无对照臂命令行开关；"
             "off / abs 对照参数仅供内核开发期 Python 引用）",
             f"- 探索深度：{ed_note}",
             "- 性格数据来源：`developer_tools/axis_personalities.py`（影子表，非游戏 CSV），"
             "参数经 `StateService.axis_params_from_personality` 机械迁移后人工微调",
             ""]
    lines += pack_report_lines(pack)
    lines += warn_block
    lines += [
        "| 角色 | 来源 | 末段接触 | 末段示人 | 末段俯视 | 末段破坏d | "
        "Δd净 | 接触贡献 | 俯视贡献 | 出射门控 | 参数 | 结论 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for preset, history, issues in results:
        summary = axis_distribution_summary(preset, history)
        last = summary["last"]
        dest = summary["destruction"]
        verdict = "✅ 未检出退化" if not issues else "⚠️ " + "；".join(issues)
        lines.append(
            f"| {_preset_ident(preset)} | {_source_tag(preset)} "
            f"| {last['contact']:.2f} | {last['exposure']:.2f} | {last['regard']:.2f} "
            f"| {last['destruction']:.2f} "
            f"| {dest['net_delta']:+.2f} | {dest['contact_contrib']:+.2f} "
            f"| {dest['regard_contrib']:+.2f} | {last['gate_out']:.2f} "
            f"| {_axis_params_title(preset)} | {verdict} |")

    lines += _sandbox_report_arm_lines(results)

    # 图样诊断：RHC 的目标是让角色走出不同形状，而不是只平移同一图样
    lines += ["", "## 图样诊断（接触×俯视）", "",
              "| 角色 | 占用格 | 熵(bit) | 末段贴边率 |",
              "|---|---|---|---|"]
    for preset, history, _ in results:
        summary = axis_distribution_summary(preset, history)
        lines.append(
            f"| {_preset_ident(preset)} | {summary['occupancy_cells']} "
            f"| {summary['entropy_bits']:.3f} | {summary['edge_ratio']:.1%} |")

    # 探索深度诊断：坐标相对基线的有符号偏移，正值=趋向高坐标、负值=趋向低坐标
    lines += ["", "## 探索深度诊断（坐标相对基线偏移）", "",
              "> 有符号偏移 = 轨迹（去预热带）减基线的均值；正=越探越高、负=越探越抽离。"
              "角色 explore_depth 写入 RHC 轴向分量 alpha_a。",
              "",
              "| 角色 | 探索深度字段 | 实际alpha_a | 有符号偏移 | 接触偏移 | 示人偏移 | 俯视偏移 |",
              "|---|---|---|---|---|---|---|"]
    for preset, history, _ in results:
        summary = axis_distribution_summary(preset, history)
        per_axis = summary["per_axis_offset"]
        lines.append(
            f"| {_preset_ident(preset)} | {summary['explore_depth']:+.2f} "
            f"| {summary['alpha_a']:+.2f} | {summary['signed_offset']:+.3f} "
            f"| {per_axis[0]:+.3f} | {per_axis[1]:+.3f} "
            f"| {per_axis[2]:+.3f} |")

    # 破坏性变化分解：按阶段归因，看 d 的变化究竟由谁带来、往哪个方向走
    lines += ["", "## 破坏性变化分解（Δd）", "",
              "> d 只由接触、俯视与固定出射增益派生（示人不参与）。"
              "Δd 按「先动接触、再动俯视」精确拆分，两段之和严格等于净 Δd。",
              "> 出射门控 = 破坏门控的 out 权重（d 越高越大），末值列于上表。",
              "",
              "| 角色 | 起始d | 末d | 区间 | 总步数 | 变化步占比 | "
              "正向Δd | 负向Δd | 接触贡献合计 | 俯视贡献合计 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for preset, history, _ in results:
        first = history[0]
        last = history[-1]
        ds = [h["destruction"] for h in history]
        pos = sum(h["dd"] for h in history if h["dd"] > 1e-9)
        neg = sum(h["dd"] for h in history if h["dd"] < -1e-9)
        changed = sum(1 for h in history if abs(h["dd"]) > 1e-9)
        lines.append(
            f"| {_preset_ident(preset)} | {first['d_before']:.2f} "
            f"| {last['destruction']:.2f} | [{min(ds):.2f}, {max(ds):.2f}] "
            f"| {len(history)} | {changed / len(history):.0%} "
            f"| {pos:+.2f} | {neg:+.2f} "
            f"| {sum(h['dd_contact'] for h in history):+.2f} "
            f"| {sum(h['dd_regard'] for h in history):+.2f} |")

    phases = list(PHASE_COLORS)  # 含 PHASE_WEIGHTS 之外的恢复结算块
    lines += ["", "### 按阶段归因（Δd 合计 / 步数）", "",
              "| 角色 | " + " | ".join(phases) + " |",
              "|---|" + "---|" * len(phases)]
    for preset, history, _ in results:
        cells = []
        for phase in phases:
            rows = [h for h in history if h["phase"] == phase]
            total = sum(h["dd"] for h in rows)
            cells.append(f"{total:+.2f} / {len(rows)}")
        lines.append(f"| {_preset_ident(preset)} | " + " | ".join(cells) + " |")

    lines += ["",
              "> 判定口径：NaN/Inf、坐标[0,4.5]越界、"
              "坐标长期贴边（末段占比）、连续 50 步坐标静止、"
              "派生破坏不可复算。末段 = 最后 200 步。",
              ">",
              "> 本工具是机制影子验证：真实手感须待描述/副本 effect 语料迁移后重跑。"]
    out = out_dir / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


SOURCE_COLORS = {
    "init": "#000000",
    "report": "#c0392b",
    "landmark_switch": "#e67e22",
    "dungeon": "#8e44ad",
    "apply_negative_evolution": "#7f8c8d",
    "offline": "#2980b9",
}
SOURCE_LABELS = {
    "init": "初始",
    "report": "报告步进",
    "landmark_switch": "地标切换",
    "dungeon": "副本演化",
    "apply_negative_evolution": "负向演化",
    "offline": "恢复结算",
}


def plot_trajectory(preset, events, out_dir: Path, profile: dict,
                    pack: Optional[BehaviorPackInfo] = None) -> Path:
    """短步数轨迹图：左=相平面（介入度×破坏性移动路径，按来源着色），
    右=每事件坐标增量。"""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5.6),
                                   gridspec_kw={"width_ratios": [1, 1.3]})
    # 相平面路径
    ax1.plot([e["intrusion"] for e in events], [e["destruction"] for e in events],
             color="#bdc3c7", lw=0.8, zorder=1)
    for source in SOURCE_COLORS:
        pts = [(e["intrusion"], e["destruction"]) for e in events
               if e["source"] == source]
        if pts:
            ax1.scatter(*zip(*pts), s=22, color=SOURCE_COLORS[source],
                        label=SOURCE_LABELS.get(source, source), zorder=2,
                        alpha=0.85)
    first, last = events[0], events[-1]
    ax1.scatter([first["intrusion"]], [first["destruction"]], marker="*",
                s=220, color="#2c3e50", zorder=3, label="起点")
    ax1.scatter([last["intrusion"]], [last["destruction"]], marker="X",
                s=110, color="#16a085", zorder=3, label="终点")
    ax1.add_patch(plt.Rectangle((BOUND_LO, BOUND_LO), BOUND_HI - BOUND_LO,
                                BOUND_HI - BOUND_LO, fill=False,
                                ls="--", ec="gray", lw=0.9))
    ax1.set_xlim(0, 5)
    ax1.set_ylim(0, 5)
    ax1.set_xlabel("介入度")
    ax1.set_ylabel("破坏性")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    ax1.set_title(f"{_preset_ident(preset)}（{profile['label']}{pack_note}）坐标移动路径，"
                  f"共 {len(events)} 个事件")
    ax1.legend(fontsize=8, loc="upper left")
    ax1.set_aspect("equal")

    # 每事件增量
    idx = range(1, len(events) + 1)
    ax2.bar(idx, [e["d_intrusion"] for e in events], width=0.75,
            color="#c0392b", alpha=0.75, label="Δ介入度")
    ax2.bar(idx, [e["d_destruction"] for e in events], width=0.4,
            color="#2471a3", alpha=0.75, label="Δ破坏性")
    ax2.axhline(0, color="gray", lw=0.8)
    ax2.set_xlabel("事件序号")
    ax2.set_ylabel("坐标增量")
    ax2.set_title("每事件坐标增量（宽=介入度，窄=破坏性）")
    ax2.legend(fontsize=9)
    fig.tight_layout()
    out = _savefig(fig, out_dir / f"traj_{preset['key']}.png")
    plt.close(fig)
    return out


def write_trajectory_report(results, out_dir: Path, args, profile_key: str,
                            pack: Optional[BehaviorPackInfo] = None) -> Path:
    profile = AP_PROFILES[profile_key]
    lines = ["# 短步数坐标移动轨迹报告", "",
             f"- 消耗习惯：{profile['label']}",
             f"- 预设：{'、'.join(_preset_ident(p) for p, _ in results)}",
             f"- 模拟步数：{args.trajectory}，随机种子：{args.seed}",
             f"- 行为包：{pack.label if pack else '（未加载，走核心默认实现）'}",
             "- 注意：副本演化事件的坐标处于副本自身 0~5 量程（虚线框为角色 0.5~4.5 边界），",
             "",
             "| 事件 | 角色 | 步 | 来源 | 步进权重 | 介入度 | 破坏性 | Δ介入度 | Δ破坏性 | 步长(i/s) | AP |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for preset, events in results:
        for n, e in enumerate(events, 1):
            lines.append(
                f"| {n} | {_preset_ident(preset)} | {e['step_index']} "
                f"| {SOURCE_LABELS.get(e['source'], e['source'])} "
                f"| {e['step_weight']:.2f} | {e['intrusion']:.2f} "
                f"| {e['destruction']:.2f} | {e['d_intrusion']:+.2f} "
                f"| {e['d_destruction']:+.2f} "
                f"| {e['depth_intrusion']:.2f}/{e['depth_destruction']:.2f} "
                f"| {e['action_points']} |")
    out = out_dir / "trajectory.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def plot_trajectory_axes(preset, events, out_dir: Path, profile: dict,
                         pack: Optional[BehaviorPackInfo] = None) -> Path:
    """三轴短步数轨迹：相平面 / 坐标增量 / Δd 分解 / 输入与实际作用效果。"""
    fig, (ax1, ax2, ax3, ax4) = plt.subplots(
        1, 4, figsize=(21, 5.6),
        gridspec_kw={"width_ratios": [1, 1.3, 1.3, 1.4]})
    ax1.plot([e["c"] for e in events], [e["r"] for e in events],
             color="#bdc3c7", lw=0.8, zorder=1)
    for source in SOURCE_COLORS:
        pts = [(e["c"], e["r"]) for e in events if e["source"] == source]
        if pts:
            ax1.scatter(*zip(*pts), s=22, color=SOURCE_COLORS[source],
                        label=SOURCE_LABELS.get(source, source), zorder=2, alpha=0.85)
    first, last = events[0], events[-1]
    ax1.scatter([first["c"]], [first["r"]], marker="*", s=220,
                color="#2c3e50", zorder=3, label="起点")
    ax1.scatter([last["c"]], [last["r"]], marker="X", s=110,
                color="#16a085", zorder=3, label="终点")
    ax1.add_patch(plt.Rectangle(
        (axis_model.MIN_COORDINATE, axis_model.MIN_COORDINATE),
        axis_model.MAX_COORDINATE - axis_model.MIN_COORDINATE,
        axis_model.MAX_COORDINATE - axis_model.MIN_COORDINATE,
        fill=False, ls="--", ec="gray", lw=0.9))
    ax1.set_xlim(0, 5)
    ax1.set_ylim(0, 5)
    ax1.set_xlabel("接触")
    ax1.set_ylabel("俯视")
    pack_note = f"｜行为包 {pack.tag}" if pack else ""
    ax1.set_title(f"{_preset_ident(preset)}（{profile['label']}{pack_note}）"
                  f"接触×俯视路径，共 {len(events)} 个事件", fontsize=10)
    ax1.legend(fontsize=8, loc="upper left")
    ax1.set_aspect("equal")

    idx = range(1, len(events) + 1)
    colors = ("#c0392b", "#2471a3", "#8e44ad")
    for i, (key, label) in enumerate(zip(("dc", "de", "dr"), AXIS_LABELS)):
        ax2.bar(idx, [e[key] for e in events], width=0.9 - 0.25 * i,
                color=colors[i], alpha=0.75, label=f"Δ{label}")
    ax2.axhline(0, color="gray", lw=0.8)
    ax2.set_xlabel("事件序号")
    ax2.set_ylabel("坐标增量")
    ax2.set_title("每事件三轴坐标增量（接触/示人/俯视）")
    ax2.legend(fontsize=9)

    ddc = [e["dd_contact"] for e in events]
    ddr = [e["dd_regard"] for e in events]
    ax3.bar(idx, ddc, width=0.9, color="#c0392b", alpha=0.7, label="接触贡献")
    ax3.bar(idx, ddr, width=0.9, bottom=ddc, color="#8e44ad", alpha=0.7,
            label="俯视贡献")
    ax3.plot(idx, [e["dd"] for e in events], color="#16a085", lw=1.0,
             marker=".", markersize=3, label="净 Δd")
    ax3.axhline(0, color="gray", lw=0.8)
    ax3.set_xlabel("事件序号")
    ax3.set_ylabel("派生破坏变化 Δd")
    ax3.set_title("每事件派生破坏变化（接触/俯视分解）")
    ax3.legend(fontsize=8)

    # 输入 effect（虚线）与 RHC 改写后的实际作用（实线）：看事件是否被角色改写
    for i, label in enumerate(AXIS_LABELS):
        ax4.plot(idx, [e["effect"][i] for e in events], color=colors[i],
                 ls="--", lw=0.9, alpha=0.45)
        ax4.plot(idx, [e["applied"][i] for e in events], color=colors[i],
                 lw=1.4, label=f"{label} 作用")
    ax4.axhline(0, color="gray", lw=0.8)
    ax4.set_xlabel("事件序号")
    ax4.set_ylabel("效果分量")
    ax4.set_title("输入 effect（虚） vs 实际作用（实）")
    ax4.legend(fontsize=8)
    fig.tight_layout()
    out = _savefig(fig, out_dir / f"traj_{preset['key']}.png")
    plt.close(fig)
    return out


def write_trajectory_report_axes(results, out_dir: Path, args, profile_key: str,
                                 pack: Optional[BehaviorPackInfo] = None) -> Path:
    profile = AP_PROFILES[profile_key]
    if AXIS_REPORT_ARM == "simple_add":
        report_note = (
            "- 报告步进事件为沙盒直加臂试跑（地标事实谓词 → 极性×性格增益×尺度，"
            f"单轴直加，每报告步实时扣 {AXIS_REPORT_AP_COST} AP）；"
            "其余事件效果为**正负成对的占位向量**（零均值，非真实语料标注）")
    elif AXIS_REPORT_ARM == "rhc":
        report_note = (
            "- 报告步进事件为沙盒 RHC 臂试跑（沙盒场景机会 → 选择/结算/评价 q → "
            "原解析 RHC，重复折减按行为族；每报告步实时扣 "
            f"{AXIS_REPORT_AP_COST} AP）；"
            "其余事件效果为**正负成对的占位向量**（零均值，非真实语料标注）")
    else:
        report_note = (
            "- 报告步进事件为描述通道试跑（读出位 + AP 通道，每描述实时扣 "
            f"{AXIS_REPORT_AP_COST} AP）；"
            "其余事件效果为**正负成对的占位向量**（零均值，非真实语料标注）")
    lines = ["# 三轴短步数坐标移动轨迹报告", "",
             f"- 消耗习惯：{profile['label']}",
             f"- 预设：{'、'.join(_preset_ident(p) for p, _ in results)}",
             f"- 模拟步数：{args.trajectory}，随机种子：{args.seed}",
             f"- 行为包：{pack.label if pack else '（未加载，走核心默认实现）'}",
             report_note,
             "- 一个模拟步 = 一次推进（副本一段占一步，报告一步一条描述）",
             "",
             "- Δd 按「先动接触、再动俯视」拆分，两段之和严格等于净 Δd；"
             "出射门控取自事件前 d（d 越高 out 权重越大）",
             "",
             "| 事件 | 角色 | 步 | 来源 | 模式 | 步进 | 效果标签 | 输入(c,e,r) | "
             "作用(c,e,r) | 三轴坐标(c,e,r) | Δ(c,e,r) | 破坏d→ | Δd净 | "
             "接触贡献 | 俯视贡献 | 出射门控 | 转角 | AP |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for preset, events in results:
        for n, e in enumerate(events, 1):
            effect = "/".join(f"{v:g}" for v in e["effect"])
            applied = "/".join(f"{v:g}" for v in e["applied"])
            coords = "/".join(f"{e[k]:.2f}" for k in ("c", "e", "r"))
            delta = "/".join(f"{e[k]:+.2f}" for k in ("dc", "de", "dr"))
            lines.append(
                f"| {n} | {_preset_ident(preset)} | {e['step_index']} "
                f"| {SOURCE_LABELS.get(e['source'], e['source'])} "
                f"| {e['mode']} | {e['step_size']:.2f} | {e['effect_label']} | {effect} "
                f"| {applied} | {coords} | {delta} "
                f"| {e['d']:.2f}→{e['d'] + e['dd']:.2f} "
                f"| {e['dd']:+.4f} | {e['dd_contact']:+.4f} | {e['dd_regard']:+.4f} "
                f"| {e['gate_out']:.3f} "
                f"| {e['rotation_angle']:.3f} | {e['action_points']} |")

    lines += ["", "## 事件响应汇总", "",
              "> 转角与 cos 对比输入 effect 与 RHC 改写后的作用向量；"
              "cos 越低说明事件方向被角色/场改写越多（off 下应接近 1）。", "",
              "| 角色 | 事件数 | 平均转角（度） | 最大转角（度） | 转角>1°占比 | "
              "cos(输入,作用)均值 | exclusive占比 |",
              "|---|---|---|---|---|---|---|"]
    for preset, events in results:
        angles = [math.degrees(e["rotation_angle"]) for e in events]
        cosines = []
        for e in events:
            inp, applied = e["effect"], e["applied"]
            norm_in = math.sqrt(sum(a * a for a in inp))
            norm_ap = math.sqrt(sum(a * a for a in applied))
            if norm_in < 1e-12 or norm_ap < 1e-12:
                cosines.append(1.0)
            else:
                cosines.append(
                    sum(a * b for a, b in zip(inp, applied)) / (norm_in * norm_ap))
        lines.append(
            f"| {_preset_ident(preset)} | {len(events)} "
            f"| {sum(angles) / len(angles):.2f} | {max(angles):.2f} "
            f"| {sum(1 for a in angles if a > 1.0) / len(angles):.0%} "
            f"| {sum(cosines) / len(cosines):.3f} "
            f"| {sum(1 for e in events if e['mode'] == 'exclusive') / len(events):.0%} |")

    if AXIS_REPORT_ARM in AXIS_SANDBOX_REPORT_ARMS:
        arm_events = [
            (preset, e) for preset, events in results for e in events
            if e.get("arm") == AXIS_REPORT_ARM]
        if AXIS_REPORT_ARM == "simple_add":
            lines += [
                "", "## 沙盒直加臂逐事件明细", "",
                "| 事件 | 角色 | 步 | 场景 | 地标 | 谓词 | 通道 | 轴 | 极性 | "
                "增益 | 尺度 | 原始增量 | 策略增量 | 实际增量 | 屏蔽 |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            for n, (preset, e) in enumerate(arm_events, 1):
                lines.append(
                    f"| {n} | {_preset_ident(preset)} | {e['step_index']} "
                    f"| {e.get('scene_id') or '—'} "
                    f"| {e.get('landmark_id') or '—'} "
                    f"| {e.get('predicate') or '—'} "
                    f"| {e.get('channel') or '—'} "
                    f"| {e.get('axis_name') or '—'} "
                    f"| {e.get('polarity', 0):+d} "
                    f"| {e.get('gain', 0.0):+.3f} "
                    f"| {e.get('scale', 0.0):.3f} "
                    f"| {e.get('raw_delta', 0.0):+.4f} "
                    f"| {e.get('capped_delta', 0.0):+.4f} "
                    f"| {e.get('applied_delta', 0.0):+.4f} "
                    f"| {'是' if e.get('masked') else '否'} |")
        elif AXIS_REPORT_ARM == "rhc":
            lines += [
                "", "## 沙盒 RHC 臂逐事件明细", "",
                "| 事件 | 角色 | 步 | 场景 | 地标 | 机会 | 约束 | 选择 | q(c,e,r) | "
                "直接轴 | 有效尺度 | 重复(前/因子) | 激活(入/出) | 落地 | "
                "耐久(前→后) | 地标状态 | 终局 |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            for n, (preset, e) in enumerate(arm_events, 1):
                q = "/".join(f"{float(v):+.2f}"
                             for v in e.get("q_direct", (0.0, 0.0, 0.0)))
                direct = "/".join(
                    AXIS_LABELS[i] for i in e.get("direct_axes", ())
                    if 0 <= i < len(AXIS_LABELS)) or "—"
                legal = "/".join(e.get("legal_action_ids", ())) or "—"
                excluded = "；".join(
                    f"{action_id}:{reason}"
                    for action_id, reason in e.get("excluded", ())) or "—"
                if e.get("durability_before") is None:
                    durability = "—"
                else:
                    durability = (f"{e['durability_before']:.2f}→"
                                  f"{e.get('durability_after', 0.0):.2f}")
                state = e.get("action_kind") or e.get("reason") or "—"
                lines.append(
                    f"| {n} | {_preset_ident(preset)} | {e['step_index']} "
                    f"| {e.get('scene_id') or '—'} "
                    f"| {e.get('landmark_id') or '—'} "
                    f"| {e.get('opportunity_id') or '—'} "
                    f"| 合法 {legal}；排除 {excluded} "
                    f"| {e.get('choice_action_id') or '—'} | {q} | {direct} "
                    f"| {e.get('effective_scale', 0.0):.3f} "
                    f"| {e.get('repeat_before', 0)}/"
                    f"{e.get('repeat_factor', 1.0):.2f} "
                    f"| {e.get('activation_in', 0.0):.0f}/"
                    f"{e.get('activation_out', 0.0):.0f} "
                    f"| {e.get('grounding') or '—'} | {durability} "
                    f"| {e.get('landmark_state') or state} "
                    f"| {e.get('endgame_after') or '—'} |")
    out = out_dir / "trajectory.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main():
    global AXIS_REPORT_ARM
    parser = argparse.ArgumentParser(
        description="演化模型退化模拟（三轴 2.x / 旧两轴；默认性格表；可加载行为包）",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", type=str, default=MODEL_AXES,
                        choices=(MODEL_AXES, MODEL_OLD),
                        help="演化模型：axes=三轴影子验证（默认）/ old=旧两轴二阶退化")
    parser.add_argument("--steps", type=int, default=400)
    parser.add_argument("--seed", type=int, default=20260919)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent /
                        "_out" / "evolution")
    parser.add_argument("--only", type=str, default="",
                        help="仅模拟指定性格（逗号分隔；用性格名）")
    parser.add_argument("--table", type=str, default=DEFAULT_MATERIAL_TABLE,
                        help="old 模式取材表组名（data/packs/materials/<名>/personalities.csv）")
    parser.add_argument("--profile", type=str, default="both",
                        choices=list(AP_PROFILES) + ["both"],
                        help="行动点消耗习惯（both=两种都跑并分目录输出）")
    parser.add_argument("--report-arm", type=str, default=AXIS_REPORT_ARM,
                        choices=AXIS_REPORT_ARMS,
                        help="报告事件推进臂：channel=读出位经性格增益 / "
                             "vulgar=庸俗期待固定向量 / "
                             "simple_add=沙盒地标事实简单加算 / "
                             "rhc=沙盒场景机会→选择/结算/评价→原解析 RHC"
                             "（默认 channel）")
    parser.add_argument("--trajectory", type=int, default=0,
                        help="短步数轨迹模式：每角色模拟指定步数，逐事件输出"
                             "坐标移动路径图与逐步数据表（0=关闭）")
    pack_group = parser.add_mutually_exclusive_group()
    pack_group.add_argument("--pack", type=str, default="",
                            help="先加载行为包再模拟：给 data/packs/behaviors/<名> 下的包名，"
                                 "或任意行为包目录 / 单个 .py 的路径")
    pack_group.add_argument("--world", type=str, default="",
                            help="先加载已部署世界包 data/worlds/<id> 声明的行为包再模拟")
    parser.add_argument("--list-packs", action="store_true",
                        help="列出可用的静态行为包 / 世界包 / 性格表后退出")
    parser.add_argument("--list-hooks", action="store_true",
                        help="列出行为包钩子目录（scope / 细度 / 层级 / 签名 /"
                             " 默认值，格式化在 behavior_hooks_report）后退出")
    args = parser.parse_args()

    if args.list_packs:
        print_available()
        return

    if args.list_hooks:
        from behavior_hooks_report import print_catalog
        print_catalog()
        return

    AXIS_REPORT_ARM = args.report_arm
    axes_mode = args.model == MODEL_AXES
    if axes_mode:
        bias = check_axis_effect_pool()
        print(f"[axes] 效果池零均值校验通过，期望向量=({bias[0]:+.3f}, "
              f"{bias[1]:+.3f}, {bias[2]:+.3f})")
        print(f"[axes] 报告事件对照臂：{AXIS_REPORT_ARM}")
        if AXIS_REPORT_ARM in AXIS_SANDBOX_REPORT_ARMS:
            print(f"[axes] 报告步进已切换为沙盒臂 {AXIS_REPORT_ARM}"
                  "（共享 build_world_timeline 场景序列）")
    if axes_mode:
        presets = select_axis_presets(args.only)
        for preset in presets:
            preset["rhc_arm"] = "on"
            preset["rhc"] = RHC_PRESETS["on"]
        print("[axes] 固定走内核采纳配置（RHC + 角色级 explore_depth → alpha_a）")
        simulate_fn, detect_fn = simulate_axes, detect_axis_degeneracy
        plot_fn, overview_fn = plot_character_axes, plot_overview_axes
        traj_fn, traj_report_fn = plot_trajectory_axes, write_trajectory_report_axes
        report_fn = write_report_axes
        delta_overview_fn = plot_destruction_delta_overview
        pattern_overview_fn = plot_pattern_overview_axes
    else:
        presets = select_presets(args.table, args.only)
        simulate_fn, detect_fn = simulate, detect_degeneracy
        plot_fn, overview_fn = plot_character, plot_overview
        traj_fn, traj_report_fn = plot_trajectory, write_trajectory_report
        report_fn = write_report

    pack = None
    if args.pack or args.world:
        pack = activate_behavior_pack(args.pack, args.world, args.model)
        print_pack_summary(pack)

    profile_keys = (list(AP_PROFILES) if args.profile == "both"
                    else [args.profile])
    out_root = args.out / pack.tag if pack else args.out
    if axes_mode:
        out_root = out_root / ("axes" if AXIS_REPORT_ARM == "channel"
                               else f"axes_{AXIS_REPORT_ARM}")

    print(f"\n[{args.model}] 预设 {len(presets)} 条："
          + "、".join(_preset_ident(p) for p in presets))

    # 三轴模式先打印手改参数的范围校验（夹取口径），让人立刻看见越界项
    if axes_mode:
        for preset in presets:
            _, warnings = axis_params_for(preset)
            _, trait_warnings = axis_traits_for(preset)
            warnings = warnings + trait_warnings
            if warnings:
                print(f"[{preset['name']}] 参数越界：" + "；".join(warnings))

    for profile_key in profile_keys:
        profile = AP_PROFILES[profile_key]
        out_dir = out_root / profile_key
        out_dir.mkdir(parents=True, exist_ok=True)

        if args.trajectory:
            print(f"\n===== 短步数轨迹（{profile['label']}，{args.trajectory} 步，"
                  f"输出 {out_dir}）=====")
            results = []
            for preset in presets:
                events = []
                simulate_fn(preset, args.trajectory, args.seed, profile, events)
                img = traj_fn(preset, events, out_dir, profile, pack)
                results.append((preset, events))
                print(f"[{_source_tag(preset)}｜{_preset_ident(preset)}] "
                      f"{len(events)} 个事件，图: {img}")
            report = traj_report_fn(results, out_dir, args, profile_key, pack)
            print(f"\n逐步数据表: {report}")
            if not args.only:
                warn_stale_outputs(out_dir, presets, trajectory=True)
            continue

        print(f"\n===== 消耗习惯：{profile['label']}（输出 {out_dir}）=====")
        results = []
        for preset in presets:
            history = simulate_fn(preset, args.steps, args.seed, profile)
            issues = detect_fn(history)
            img = plot_fn(preset, history, out_dir, profile, pack)
            results.append((preset, history, issues))
            status = "未检出退化" if not issues else "；".join(issues)
            print(f"[{_source_tag(preset)}｜{_preset_ident(preset)}] "
                  f"{'✅ ' + status if not issues else '⚠️ ' + status}")
            if axes_mode:
                d0, d1 = history[0]["d_before"], history[-1]["destruction"]
                dc = sum(h["dd_contact"] for h in history)
                dr = sum(h["dd_regard"] for h in history)
                print(f"    破坏 d: {d0:.2f}→{d1:.2f}（Δd {d1 - d0:+.2f}"
                      f"｜接触 {dc:+.2f}，俯视 {dr:+.2f}"
                      f"｜末出射门控 {history[-1]['gate_out']:.2f}）")
            print(f"    图: {img}")

        overview = overview_fn(results, out_dir, profile, pack)
        report = report_fn(results, out_dir, args, profile_key, pack)
        print(f"\n总览图: {overview}\n报告: {report}")
        if axes_mode:
            delta_overview = delta_overview_fn(results, out_dir, profile, pack)
            print(f"破坏性变化图: {delta_overview}")
            pattern_overview = pattern_overview_fn(results, out_dir, profile, pack)
            print(f"性格图样图: {pattern_overview}")
        if not args.only:
            warn_stale_outputs(out_dir, presets, trajectory=False)


if __name__ == "__main__":
    main()
