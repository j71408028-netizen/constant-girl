"""玩家侧的维度解析层。

聊天域（``services.chat``）只接受一个 ``world`` 参数，不认识维度从哪来；
这里负责把角色的各种线索归一成维度名，UI 解析后把结果传给 ChatService
去取对应维度的身份池。``services.chat`` 与 ``dungeon`` 不得 import 本模块
之外的身份模块，也不得 import 本模块（守卫见 ``tests/check_chat_identities.py``）。
"""

from __future__ import annotations

import os

from core.address_model import valid_world_id, world_of
from persistence.character_repo import CharacterRepo
from persistence.player_identity_repo import PlayerIdentityRepo
from persistence.world_pack import (WORLD_MANIFEST_NAME, installed_dir,
                                    load_manifest_file, load_pack_identities,
                                    worlds_dir)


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


def identity_index(data_dir: str = None) -> dict:
    """身份 id → :class:`~core.models.PlayerIdentity`，跨玩家自定义与已部署世界包。

    汇总玩家自定义身份（含默认身份）与各已部署包声明的身份条目，供档案导出
    只为拿两样东西：拼脱敏词表、给通讯块标维度。读不到的包与坏条目一律跳过
    （档案宁可少标一个维度，也不该因为一个坏包而导出失败）。
    """
    if data_dir is None:
        data_dir = _data_dir()
    index = {identity.id: identity
             for identity in PlayerIdentityRepo(data_dir).load()}
    root = worlds_dir(data_dir)
    if not os.path.isdir(root):
        return index
    for entry in os.listdir(root):
        path = os.path.join(installed_dir(data_dir, entry),
                            WORLD_MANIFEST_NAME)
        try:
            manifest = load_manifest_file(path)
        except (ValueError, OSError):
            continue
        for identity in load_pack_identities(manifest, data_dir):
            index.setdefault(identity.id, identity)
    return index


def known_dimensions(data_dir: str = None) -> list:
    """设置页的维度候选：包声明 + 角色所在 + 已有身份归属 + 注册表申领。

    汇总去重后按名称排序；通用维度（``""``）不进列表，由调用方单独放在
    第一位。包身份的 ``world`` 是声明 ``worlds`` 的子集（导入期已校验），
    所以扫包清单就覆盖了它们。
    """
    if data_dir is None:
        data_dir = _data_dir()
    worlds = set()
    # 已部署世界包声明的维度
    root = worlds_dir(data_dir)
    if os.path.isdir(root):
        for entry in os.listdir(root):
            path = os.path.join(installed_dir(data_dir, entry),
                                WORLD_MANIFEST_NAME)
            try:
                manifest = load_manifest_file(path)
            except (ValueError, OSError):
                continue
            worlds.update(w for w in getattr(manifest, "worlds", [])
                          if isinstance(w, str) and w)
    # 角色当前所在维度（首次生成报告后才锚定）
    repo = CharacterRepo(data_dir)
    for giantess_id in repo.list_ids():
        state = repo.load(giantess_id)
        if state is not None:
            world = world_of(getattr(state, "position", "") or "")
            if world:
                worlds.add(world)
    # 已有身份的归属与认领过的维度
    identity_repo = PlayerIdentityRepo(data_dir)
    for identity in identity_repo.load():
        if identity.world:
            worlds.add(identity.world)
    worlds.update(w for w in identity_repo.claims() if w)
    # 地址注册表已申领的维度（离线缓存；拿不到就跳过，不影响其余候选）
    try:
        from services.worlds import address_registry
        cache = address_registry.load_cache()
        node = cache.get("worlds") if isinstance(cache, dict) else None
        if isinstance(node, dict):
            worlds.update(w for w in node if valid_world_id(w))
    except Exception:
        pass
    return sorted(worlds)
