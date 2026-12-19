import csv
import os
from typing import List, Optional

from core.models import Personality
from core.resource_spec import (
    AXIS_BASELINE_RANGE, AXIS_BASELINE_SENTINEL, AXIS_EXPLORE_DEPTH_RANGE,
    AXIS_GAMMA_RANGE, AXIS_GAIN_RANGE, spec_of,
)
from persistence.material_tables import (
    DEFAULT_MATERIAL_TABLE,
    group_dir,
    list_groups,
    member_path,
)
from persistence.static_table import format_float_parameter, parse_float_parameter

MATERIAL_TYPE = "materials"
MEMBER_KEY = "personalities"

# 列清单取自资源声明（顺序即写出的表头顺序）
PERSONALITY_COLUMNS = [
    key for key in spec_of(MATERIAL_TYPE).member(MEMBER_KEY).field_keys()
    if key != "weight"]
PERSONALITY_COLUMNS_WITH_WEIGHT = ["weight", *PERSONALITY_COLUMNS]


def _baseline_text(value) -> str:
    """基线序列化：未定写显式哨兵，已定写数值（0 是合法基线）。"""
    if value is None:
        return AXIS_BASELINE_SENTINEL
    return format_float_parameter(value, 0.0)


class PersonalityRepo:
    """性格表读取器：管理取材表组内的 ``personalities.csv``，无内部管理器。"""

    def __init__(self, group: Optional[str] = None, world_state=None):
        self._world_state = world_state
        self._group = group or DEFAULT_MATERIAL_TABLE
        self._cache: Optional[List[Personality]] = None

    def _read_dir(self) -> str:
        return group_dir(self._group, world_state=self._world_state)

    def get_groups(self) -> List[str]:
        """返回可用取材表组名。"""
        return list_groups(world_state=self._world_state)

    def resolve(self, group: Optional[str] = None) -> str:
        """返回指定组内性格表的完整路径（缺席时已回落到内置组）。"""
        return member_path(group or self._group, MEMBER_KEY,
                           world_state=self._world_state)

    def set_group(self, group: Optional[str]):
        self._group = group or DEFAULT_MATERIAL_TABLE
        self._cache = None

    def load(self, group: Optional[str] = None) -> List[Personality]:
        """加载性格表，返回 Personality 列表；坏行跳过并打印警告。

        group 为 None 时使用当前激活组（含缓存），显式传入组名时直读不缓存。
        """
        if group is None:
            if self._cache is not None:
                return self._cache
            group = self._group
            cache = True
        else:
            cache = False
        path = self.resolve(group)
        items: List[Personality] = []
        if not os.path.isfile(path):
            self._cache = items if cache else self._cache
            return items
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for line_no, raw in enumerate(reader, start=2):
                    item = self._row_to_personality(raw)
                    if item is not None:
                        items.append(item)
                    else:
                        print(f"性格表 {group} 第 {line_no} 行被跳过: 数据无效")
        except Exception as e:
            print(f"加载性格表 {group} 失败: {e}")
        if cache:
            self._cache = items
        return items

    # ---------- 行解析 / 序列化 ----------

    @staticmethod
    def _clamp(value: float, lo: float, hi: float, default: float) -> float:
        return default if not (lo <= value <= hi) else value

    @staticmethod
    def _axis_baseline(text) -> Optional[float]:
        """三轴基线：``none`` / 空 = 作者未定；数值夹到 [0, 4.5]。"""
        raw = (text or "").strip()
        if not raw or raw.lower() == AXIS_BASELINE_SENTINEL:
            return None
        parsed = parse_float_parameter(raw)
        if parsed is None:
            return None
        lo, hi = AXIS_BASELINE_RANGE
        return max(lo, min(hi, parsed[0]))

    @staticmethod
    def _axis_number(text, bounds) -> float:
        """三轴增益 / gamma / explore_depth：缺列或坏值按 0（中性）。"""
        parsed = parse_float_parameter((text or "").strip())
        if parsed is None:
            return 0.0
        lo, hi = bounds
        return max(lo, min(hi, parsed[0]))

    @classmethod
    def _row_to_personality(cls, row) -> Optional[Personality]:
        name = (row.get("name") or "").strip()
        if not name:
            return None
        raw = {
            "init_intrusion": row.get("init_intrusion"),
            "depth_intrusion": row.get("depth_intrusion"),
            "init_destruction": row.get("init_destruction"),
            "depth_destruction": row.get("depth_destruction"),
            "sensitivity": row.get("sensitivity"),
            "gravity": row.get("gravity"),
            "interpersonal_need": row.get("interpersonal_need"),
            "tolerance": row.get("tolerance"),
            "public_restraint": row.get("public_restraint"),
            "skip_base_prob": row.get("skip_base_prob"),
            "baseline_c": row.get("baseline_c"), "baseline_e": row.get("baseline_e"),
            "baseline_r": row.get("baseline_r"),
            "r_in": row.get("r_in"), "r_out": row.get("r_out"),
            "gamma": row.get("gamma"), "explore_depth": row.get("explore_depth"),
        }
        fields = {
            "init_intrusion": (0.0, 4.0, 1.0),
            "depth_intrusion": (-5.0, 5.0, 0.5),
            "init_destruction": (0.0, 4.0, 1.0),
            "depth_destruction": (-5.0, 5.0, 0.5),
            "sensitivity": (-5.0, 5.0, 1.0),
            "gravity": (-5.0, 5.0, 0.0),
            "interpersonal_need": (0.0, 1.0, 0.5),
            "tolerance": (0.0, 1.0, 0.5),
            "public_restraint": (0.0, 1.0, 0.5),
            "skip_base_prob": (0.0, 5.0, 3.0),
        }
        # 后加列：旧表缺列时按默认值处理，不拒绝整行。
        optional_fields = {
            "gravity", "interpersonal_need", "tolerance", "public_restraint",
        }
        values = {}
        ranges = {}
        for field, (lo, hi, default) in fields.items():
            text = (raw.get(field) or "").strip()
            if text == "":
                if field in optional_fields:
                    values[field] = default
                    ranges[field] = 0.0
                    continue
                return None
            parsed = parse_float_parameter(text)
            if parsed is None:
                return None
            value, spread = parsed
            values[field] = cls._clamp(value, lo, hi, default)
            ranges[field] = spread
        weight = parse_float_parameter(row.get("weight", row.get("权重", "1")))
        weight_value = 1.0 if weight is None or weight[0] < 0 else weight[0]
        # 三轴列不进 parameter_ranges：它们不是玩家可调的随机范围，重新导出时
        # 逐列原样写回；旧表缺列时基线未定、其余取中性 0。
        values.update({
            "baseline_c": cls._axis_baseline(raw["baseline_c"]),
            "baseline_e": cls._axis_baseline(raw["baseline_e"]),
            "baseline_r": cls._axis_baseline(raw["baseline_r"]),
            "r_in": cls._axis_number(raw["r_in"], AXIS_GAIN_RANGE),
            "r_out": cls._axis_number(raw["r_out"], AXIS_GAIN_RANGE),
            "gamma": cls._axis_number(raw["gamma"], AXIS_GAMMA_RANGE),
            "explore_depth": cls._axis_number(
                raw["explore_depth"], AXIS_EXPLORE_DEPTH_RANGE),
        })
        item = Personality(name=name, **values,
                           description=(row.get("description") or "").strip(),
                           weight=weight_value, parameter_ranges=ranges)
        return item

    @staticmethod
    def _to_row(item: Personality) -> dict:
        ranges = item.parameter_ranges
        return {
            "weight": item.weight,
            "name": item.name,
            "init_intrusion": format_float_parameter(
                item.init_intrusion, ranges.get("init_intrusion", 0.0)),
            "depth_intrusion": format_float_parameter(
                item.depth_intrusion, ranges.get("depth_intrusion", 0.0)),
            "init_destruction": format_float_parameter(
                item.init_destruction, ranges.get("init_destruction", 0.0)),
            "depth_destruction": format_float_parameter(
                item.depth_destruction, ranges.get("depth_destruction", 0.0)),
            "sensitivity": format_float_parameter(
                item.sensitivity, ranges.get("sensitivity", 0.0)),
            "gravity": format_float_parameter(
                item.gravity, ranges.get("gravity", 0.0)),
            "interpersonal_need": format_float_parameter(
                item.interpersonal_need, ranges.get("interpersonal_need", 0.0)),
            "tolerance": format_float_parameter(
                item.tolerance, ranges.get("tolerance", 0.0)),
            "public_restraint": format_float_parameter(
                item.public_restraint, ranges.get("public_restraint", 0.0)),
            "skip_base_prob": format_float_parameter(
                item.skip_base_prob, ranges.get("skip_base_prob", 0.0)),
            "baseline_c": _baseline_text(item.baseline_c),
            "baseline_e": _baseline_text(item.baseline_e),
            "baseline_r": _baseline_text(item.baseline_r),
            "r_in": item.r_in, "r_out": item.r_out,
            "gamma": item.gamma, "explore_depth": item.explore_depth,
            "description": item.description,
        }

    @classmethod
    def write_csv(cls, path: str, items: List[Personality]) -> None:
        """把性格列表写为 CSV 表（utf-8-sig，便于 Excel 直接编辑）。"""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=PERSONALITY_COLUMNS_WITH_WEIGHT)
            writer.writeheader()
            for item in items:
                writer.writerow(cls._to_row(item))
