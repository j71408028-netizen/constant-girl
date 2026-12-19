# -*- coding: utf-8 -*-
"""日常性格角色卡字段与旧档兼容自检（Phase 2）。

用法：``python tests/check_shallow_persistence.py``
只跑字典与 CSV 行解析，不建窗口、不联网、不写 data/。
"""

import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import shallow_layer as sl  # noqa: E402
from core.models import CharacterSnapshot, Personality  # noqa: E402
from core.resource_spec import spec_of  # noqa: E402
from persistence.personality_repo import (  # noqa: E402
    PERSONALITY_COLUMNS, PersonalityRepo,
)

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


# ---------------- 1. 角色模型默认与旧档兼容 ----------------

p = Personality(name="旧档", init_intrusion=2.0, depth_intrusion=0.0,
                init_destruction=3.0, depth_destruction=0.0,
                sensitivity=-1.0)
check("旧性格默认前三格中性、σ 参考点 3.0",
      (p.interpersonal_need, p.tolerance, p.public_restraint,
       p.skip_base_prob) == (0.5, 0.5, 0.5, 3.0))
old_dict = {
    "name": "老角色", "init_intrusion": 1.5, "depth_intrusion": 0.2,
    "init_destruction": 2.0, "depth_destruction": 0.0,
    "sensitivity": 0.5, "gravity": -0.5, "skip_base_prob": 4.0,
    "description": "旧档",
}
loaded = Personality.from_dict(old_dict)
check("旧档字典缺三格字段时按 0.5 补齐、σ 保留",
      (loaded.interpersonal_need, loaded.tolerance,
       loaded.public_restraint, loaded.skip_base_prob) == (0.5, 0.5, 0.5, 4.0))
check("旧档角色卡浅层快照为前三格中性、锚定 4.0",
      sl.traits_from_personality(loaded) == sl.ShallowTraits(
          trait_anchor=4.0))

new_p = Personality(
    name="新角色", init_intrusion=1.5, depth_intrusion=0.2,
    init_destruction=2.0, depth_destruction=0.0, sensitivity=0.5,
    gravity=-0.5, skip_base_prob=2.0, interpersonal_need=0.8,
    tolerance=0.3, public_restraint=0.9, description="新档")
roundtrip = Personality.from_dict(asdict(new_p))
check("新字段随 asdict/from_dict 往返保留",
      (roundtrip.interpersonal_need, roundtrip.tolerance,
       roundtrip.public_restraint, roundtrip.skip_base_prob)
      == (0.8, 0.3, 0.9, 2.0))

snap = CharacterSnapshot.from_dict({
    "giantess_id": "old_1", "name": "旧档角色",
    "personality": old_dict,
})
check("旧快照加载后性格三格默认中性",
      snap.personality is not None
      and (snap.personality.interpersonal_need,
           snap.personality.tolerance,
           snap.personality.public_restraint) == (0.5, 0.5, 0.5))

# ---------------- 2. 性格表列声明与行解析 ----------------

keys = spec_of("materials").member("personalities").field_keys()
check("资源声明包含三格新列且在 skip_base_prob 之前",
      all(key in keys for key in
          ("interpersonal_need", "tolerance", "public_restraint"))
      and keys.index("interpersonal_need") < keys.index("skip_base_prob")
      and all(key in PERSONALITY_COLUMNS for key in
              ("interpersonal_need", "tolerance", "public_restraint")))

old_row = {
    "name": "旧表行", "init_intrusion": "2", "depth_intrusion": "0",
    "init_destruction": "3", "depth_destruction": "0",
    "sensitivity": "-1", "gravity": "1", "skip_base_prob": "4",
    "description": "缺三列",
}
parsed_old = PersonalityRepo._row_to_personality(old_row)
check("旧表头缺三列时按中性 0.5 解析",
      parsed_old is not None
      and (parsed_old.interpersonal_need, parsed_old.tolerance,
           parsed_old.public_restraint, parsed_old.skip_base_prob)
      == (0.5, 0.5, 0.5, 4.0))
new_row = dict(old_row)
new_row.update({
    "interpersonal_need": "0.8", "tolerance": "0.25",
    "public_restraint": "0.9",
})
parsed_new = PersonalityRepo._row_to_personality(new_row)
check("新列存在时按原值解析",
      parsed_new is not None
      and (parsed_new.interpersonal_need, parsed_new.tolerance,
           parsed_new.public_restraint) == (0.8, 0.25, 0.9))
row_out = PersonalityRepo._to_row(parsed_new)
check("行序列化包含三格新列",
      {"interpersonal_need", "tolerance", "public_restraint"} <= set(row_out)
      and str(row_out["interpersonal_need"]).startswith("0.8")
      and str(row_out["tolerance"]).startswith("0.25"))
csv_row = {key: str(value) for key, value in row_out.items()}
back = PersonalityRepo._row_to_personality(csv_row)
check("序列化 → 解析往返保持三格与 σ",
      back is not None
      and (back.interpersonal_need, back.tolerance,
           back.public_restraint, back.skip_base_prob)
      == (parsed_new.interpersonal_need, parsed_new.tolerance,
          parsed_new.public_restraint, parsed_new.skip_base_prob))

print(f"\n日常性格持久化自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "；".join(failures))
    sys.exit(1)
