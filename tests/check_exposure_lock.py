# -*- coding: utf-8 -*-
"""示人观测重映射与示人锁纯函数自检（阶段 0）。

用法：``python tests/check_exposure_lock.py``
只跑纯数值、登记表与条目夹具，不建窗口、不联网、不写 data/。

覆盖：正常身高逐位恒等、体型观测锚点与单调夹取、非法输入兜底、
解锁概率公式与夹取、事件类型标记归一、判据不读取 rating。
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol


# ---------------- 1. 正常身高逐位恒等 ----------------

_identity_cases = (0.0, 0.123456789, 1.25, 2.5, 3.0, 4.1, 4.5)
check("h=1.6 时观测示人与内在示人逐位相等",
      all(sl.exposure_observed(e, 1.6) == e for e in _identity_cases))
check("h<1.6 时观测示人与内在示人逐位相等",
      all(sl.exposure_observed(e, h) == e
          for e in _identity_cases for h in (0.0, 0.5, 1.0, 1.599999)))
check("负身高与非法身高按 1.6 兜底",
      all(sl.exposure_observed(e, h) == e
          for e in _identity_cases for h in (-3.0, None, "bad")))
check("内在示人越界时先夹到 [0, 4.5]",
      sl.exposure_observed(-2.0, 1.6) == 0.0
      and sl.exposure_observed(9.0, 1.6) == am.MAX_COORDINATE)

# ---------------- 2. 锚点、封顶与单调夹取 ----------------

_L_1000 = sl.exposure_observed(0.0, 1000.0)
_L_150000 = sl.exposure_observed(0.0, 150000.0)
_L_2p2e7 = sl.exposure_observed(0.0, 2.2e7)
check("L(1000)≈0.9786", close(_L_1000, 0.9785580060704263))
check("L(150000)≈1.7402", close(_L_150000, 1.7401899467399147))
check("2.2e7 已接近但未到封顶 2.5",
      _L_2p2e7 < 2.5 and close(_L_2p2e7, 2.4984059443581983))
check("超过封顶身高后 L 恒为 2.5",
      sl.exposure_observed(0.0, 1e8) == 2.5
      and sl.exposure_observed(0.0, 1e30) == 2.5
      and sl.exposure_observed(100.0, 1e8) == 4.5)
check("e=0 时观测示人等于 L，e=4.5 时恒为 4.5",
      all(close(sl.exposure_observed(0.0, h),
                min(2.5, 0.35 * math.log10(max(h, 1.6) / 1.6)))
          for h in (2.0, 1000.0, 1e8))
      and sl.exposure_observed(0.0, 1.6) == 0.0
      and all(sl.exposure_observed(4.5, h) == 4.5
              for h in (1.6, 2.0, 1000.0, 1e8)))

_heights = (1.6, 1.7, 2.0, 10.0, 1000.0, 150000.0, 2.2e7, 1e8)
_lifts = [sl.exposure_observed(0.0, h) for h in _heights]
check("L 随身高单调不减",
      all(b >= a for a, b in zip(_lifts, _lifts[1:])))
_es = tuple(x * 0.25 for x in range(0, 19))
for h in (1.6, 2.0, 1000.0, 1e8):
    obs_values = [sl.exposure_observed(e, h) for e in _es]
    bounded = all(0.0 <= v <= am.MAX_COORDINATE for v in obs_values)
    monotonic = all(b >= a for a, b in zip(obs_values, obs_values[1:]))
    check(f"h={h} 时 e_obs 单调不减且落在 [0, 4.5]",
          bounded and monotonic)
check("体型抬升会让同一内在示人到达更高观测档",
      am.axis_level(sl.exposure_observed(2.0, 1.6)) == 2
      and am.axis_level(sl.exposure_observed(2.0, 1e8))
      >= am.axis_level(sl.exposure_observed(2.0, 1.6)))
check("封顶身高下 e=0 就达到高档 3（观测 2.5）",
      am.axis_level(sl.exposure_observed(0.0, 1e8))
      >= sl.EXPOSURE_HIGH_MIN_LEVEL)
check("e=2.5 在正常身高下仍为高档 3",
      am.axis_level(sl.exposure_observed(2.5, 1.6))
      >= sl.EXPOSURE_HIGH_MIN_LEVEL)
check("非有限输入不炸且结果仍落区间",
      all(0.0 <= sl.exposure_observed(e, h) <= am.MAX_COORDINATE
          for e, h in ((float("nan"), 2.0), (float("inf"), 2.0),
                       (float("-inf"), 2.0), (2.0, float("nan")),
                       (2.0, float("inf")), ("bad", 2.0), (2.0, "bad"))))

# ---------------- 3. 解锁概率 ----------------

check("restraint=0 时首试必中（f=1）",
      sl.exposure_unlock_prob(0.0, 0) == 1.0)
check("restraint=0.25 时 f=0.5，与旧 greed=50/100 等值",
      sl.exposure_unlock_prob(0.25, 0) == 0.5
      and sl.exposure_unlock_prob(0.25, 0)
      == min(1.0, (50.0 / 100.0) * (0 + 1)))
check("restraint=0.5/0.75/1.0 时概率恒为 0",
      all(sl.exposure_unlock_prob(r, n) == 0.0
          for r in (0.5, 0.75, 1.0) for n in (0, 1, 10, 1000)))
check("固定约束下 attempts 逐次抬升并夹到 1",
      close(sl.exposure_unlock_prob(0.35, 0), 0.3)
      and close(sl.exposure_unlock_prob(0.35, 1), 0.6)
      and close(sl.exposure_unlock_prob(0.35, 2), 0.9)
      and sl.exposure_unlock_prob(0.35, 3) == 1.0
      and sl.exposure_unlock_prob(0.35, 100) == 1.0)
check("scale 参与乘法并受 [0, 1] 夹取",
      close(sl.exposure_unlock_prob(0.25, 0, scale=0.5), 0.25)
      and close(sl.exposure_unlock_prob(0.25, 1, scale=0.5), 0.5)
      and sl.exposure_unlock_prob(0.0, 0, scale=2.0) == 1.0
      and sl.exposure_unlock_prob(0.0, 0, scale=0.0) == 0.0)
check("restraint 与 attempts 越界/非法时回退",
      sl.exposure_unlock_prob(-1.0, 0) == 1.0
      and sl.exposure_unlock_prob(2.0, 0) == 0.0
      and sl.exposure_unlock_prob(0.25, -5) == 0.5
      and sl.exposure_unlock_prob(float("nan"), 0) == 0.0
      and sl.exposure_unlock_prob(0.25, "bad") == 0.5
      and sl.exposure_unlock_prob(0.0, 0, scale=-1.0) == 0.0
      and sl.exposure_unlock_prob(0.0, 0, scale=float("nan")) == 0.0)
check("exposure_unlock_prob 签名不含 rating 参数",
      "rating" not in sl.exposure_unlock_prob.__code__.co_varnames
      and "rating" not in sl.exposure_observed.__code__.co_varnames)

# ---------------- 4. 事件类型登记 ----------------

check("示人锁标记默认关闭且非布尔值归一",
      sl.EventTypeSpec("probe", "探针", (0.0, 0.0, 0.0)).requires_exposure_unlock
      is False
      and sl.EventTypeSpec(
          "probe", "探针", (0.0, 0.0, 0.0),
          requires_exposure_unlock=1).requires_exposure_unlock is True
      and sl.EventTypeSpec(
          "probe", "探针", (0.0, 0.0, 0.0),
          requires_exposure_unlock=None).requires_exposure_unlock is False)
check("首版仅 exposure.reveal 标记为示人高档族",
      sl.EVENT_TYPES["exposure.reveal"].requires_exposure_unlock is True
      and all(spec.requires_exposure_unlock is False
              for type_id, spec in sl.EVENT_TYPES.items()
              if type_id != "exposure.reveal"))
check("按旧位置参数构造事件类型不受新字段影响",
      sl.EVENT_TYPES["contact.advance"].base_effect == (1.0, 0.0, 0.0)
      and sl.EVENT_TYPES["general"].requires_exposure_unlock is False)

# ---------------- 5. 判据输入与 rating 正交 ----------------

_adult_quip = {"type": "exposure.reveal", "rating": "adult", "text": "a"}
_general_quip = {"type": "exposure.reveal", "rating": "general", "text": "g"}
check("夹具条目类型相同、仅 rating 不同",
      _adult_quip["type"] == _general_quip["type"]
      and _adult_quip["rating"] != _general_quip["rating"])
check("锁相关纯函数不接收条目 rating",
      "rating" not in sl.exposure_observed.__code__.co_varnames
      and "rating" not in sl.exposure_unlock_prob.__code__.co_varnames)

print(f"\n示人锁纯函数自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "、".join(failures))
    sys.exit(1)
