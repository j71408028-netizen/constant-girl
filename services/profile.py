"""玩家侧的维度解析层。

聊天域（``services.chat``）只接受一个 ``world`` 参数，不认识维度从哪来；
这里负责把角色的各种线索归一成维度名，UI 解析后把结果传给 ChatService
去取对应维度的身份池。``services.chat`` 与 ``dungeon`` 不得 import 本模块
之外的身份模块，也不得 import 本模块（守卫见 ``tests/check_chat_identities.py``）。
"""

from __future__ import annotations

import os

from core.address_model import world_of
from persistence.world_pack import (WORLD_MANIFEST_NAME, installed_dir,
                                    load_manifest_file)


def _data_dir() -> str:
    from paths import data_dir as resolve
    return resolve()


def _origin_pack_worlds(data_dir: str, pack_id: str) -> set:
    """出身世界包声明的维度集合；包不存在或清单无效返回空集。"""
    if not pack_id:
        return set()
    path = os.path.join(installed_dir(data_dir, pack_id), WORLD_MANIFEST_NAME)
    try:
        manifest = load_manifest_file(path)
    except (ValueError, OSError):
        return set()
    return {w for w in getattr(manifest, "worlds", [])
            if isinstance(w, str) and w}


def world_of_character(snapshot, data_dir: str = None) -> str:
    """解析角色当前所在的维度；解析不出来返回 ``""``（通用，不瞎猜）。

    解析链：当前位置（``position``，首次生成报告后才写入）的维度段 →
    出身世界包声明的维度（恰好声明一个才采用，声明多个不猜）→ ``""``。
    """
    if data_dir is None:
        data_dir = _data_dir()
    world = world_of(getattr(snapshot, "position", "") or "")
    if world:
        return world
    # 出身包记录在调制烙印上（services.exploration.export 同款取法）
    tuning = getattr(snapshot, "model_tuning", None)
    origin = getattr(tuning, "origin_world", None)
    pack_id = origin.get("pack_id", "") if isinstance(origin, dict) else ""
    worlds = _origin_pack_worlds(data_dir, str(pack_id).strip())
    return next(iter(worlds)) if len(worlds) == 1 else ""
