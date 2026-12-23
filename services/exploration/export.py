# -*- coding: utf-8 -*-
"""角色卡导出数据（阶段 3.1 / S1 从 ``core/context.py`` 抽出）。

这两个函数原本是 ``ExplorationContext`` 的方法，只用到 ``core.imaging``
与 ``services.creation_service``，与探索上下文的其余状态无关，因此抽成模块级
函数而不是再建一个类。

被搬动的方法名（``build_export_card_data`` / ``build_export_card_from_state``）
在薄外观 ``ExplorationContext`` 上原样保留，ui 调用点不必改。
"""

import os
from dataclasses import asdict

from core.models import CharacterSnapshot
from persistence.character_repo import make_id

FULL_SAVE_FORMAT = "full_save"
FULL_SAVE_VERSION = "1.0"


def build_export_card_data(name: str, nick: str, original_height: float,
                           personality_obj, preset_obj,
                           intro_hidden: str, intro_visible: str,
                           selected_tags: list, birthday: str,
                           uploaded_image_path: str,
                           appellation: str = "") -> dict:
    """构建角色卡导出数据字典"""
    from core import imaging
    image_b64 = imaging.file_to_base64(uploaded_image_path) or None
    return {
        "version": "2.0",
        "name": name,
        "nick": nick,
        "appellation": appellation,
        "original_height": original_height,
        "personality_data": asdict(personality_obj),
        "preset_data": asdict(preset_obj),
        "intro_hidden": intro_hidden,
        "intro_visible": intro_visible,
        "tags": selected_tags,
        "birthday": birthday,
        "image_b64": image_b64
    }


def build_export_card_from_state(state: CharacterSnapshot,
                                 character_repo,
                                 world_history_enabled: bool = True) -> dict:
    """从已加载角色还原性格/身材并构建角色卡数据。

    ``character_repo`` 用来取头像的绝对路径——这是本函数唯一的外部状态，
    因此作为参数显式注入而不是再造一个类。出身世界包（``origin_world``）
    始终导出；世界履历（``world_history``）只在 ``world_history_enabled``
    开启时导出——履历始终记录，开关只控制读取 / 展示。
    """
    from services.creation_service import CreationService
    if state is None or state.personality is None:
        raise ValueError("角色没有性格数据，无法导出角色卡")
    height = state.height or state.original_height or 0
    preset_obj = CreationService.preset_from_body_parts(
        state.body_parts, height,
        name=f"{state.name}的身材" if state.name else "还原身材")
    if preset_obj is None:
        raise ValueError("角色没有身材数据，无法导出角色卡")
    avatar = character_repo.get_avatar_abspath(
        state.giantess_id, state.avatar_path) or ""
    card = build_export_card_data(
        name=state.name,
        nick=state.nick,
        appellation=state.appellation,
        original_height=state.original_height,
        personality_obj=state.personality,
        preset_obj=preset_obj,
        intro_hidden=state.intro_hidden or "",
        intro_visible=state.intro_visible or "",
        selected_tags=state.selected_tags or [],
        birthday=state.birthday or "",
        uploaded_image_path=avatar,
    )
    card["origin_world"] = getattr(state.model_tuning, "origin_world", None)
    if world_history_enabled and state.world_history:
        card["world_history"] = [dict(e) for e in state.world_history]
    return card


def build_full_save_data(state: CharacterSnapshot, character_repo) -> dict:
    """完整存档导出：角色档案全字段与头像，用于接续同一件事。

    与角色卡分开：角色卡只带性格/身材/身份，完整存档保留三轴运行态、现场、
    位置、示人锁所依赖的事件日志、地标耐久、部位解锁与演化表。
    """
    from core import imaging
    avatar = character_repo.get_avatar_abspath(
        state.giantess_id, state.avatar_path) or ""
    return {
        "format": FULL_SAVE_FORMAT,
        "version": FULL_SAVE_VERSION,
        "character": asdict(state),
        "image_b64": imaging.file_to_base64(avatar) or None,
    }


def restore_full_save(data: dict, character_repo, *, taken_ids=None) -> CharacterSnapshot:
    """从完整存档还原角色：校验格式、避开 id 冲突、恢复头像并落盘。"""
    if not isinstance(data, dict) or data.get("format") != FULL_SAVE_FORMAT:
        raise ValueError("不是完整存档文件")
    raw = data.get("character")
    if not isinstance(raw, dict) or not raw.get("name"):
        raise ValueError("完整存档缺少角色数据")
    taken = set(taken_ids if taken_ids is not None else character_repo.list_ids())
    state = CharacterSnapshot.from_dict(raw)
    if not state.giantess_id or state.giantess_id in taken:
        state.giantess_id = make_id(state.name, taken=taken)
    state.avatar_path = ""
    from core import imaging
    temp_image = imaging.base64_to_tempfile(data.get("image_b64") or "")
    try:
        if temp_image:
            state.avatar_path = character_repo.save_avatar(
                state.giantess_id, temp_image,
                low_resolution=False)
    finally:
        if temp_image:
            try:
                os.remove(temp_image)
            except OSError:
                pass
    character_repo.save(state)
    return state
