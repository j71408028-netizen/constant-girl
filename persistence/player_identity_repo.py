"""玩家自定义身份与「各维度当前身份」指针的存取（``data/user/identities.json``）。

身份分两种来源：玩家自定义（本文件负责存取）与世界包声明（随包分发，
由 :mod:`persistence.world_pack` 加载，这里只存指向它的认领指针）。对角色
而言每个身份都是不同的人，聊天按 ``(giantess_id, identity_id)`` 拆成互不相
通的线程（见 :class:`ChatRepo`）；包身份 id 在加载时已限定为
``<包id>-<条目id>``，与自定义身份的短 uuid 天然不撞。

文件结构::

    {"claims": {"<world>": "<identity_id>", ...},
     "custom": [{id, label, description, world, tags, former_labels,
                 created_at, updated_at, pack_id: ""}, ...]}

默认身份永远存在（world 为空，作为一切维度的兜底），固定排在自定义列表
第一位。旧形状 ``{identities, active_identity_id}`` 只在缺新形状时读一次：
旧身份全部归为通用自定义、旧当前指针写成 ``claims[""]``，id 不变——线程
键不变，历史聊天一条不丢。写入只写新形状，走原子替换，读损坏时回退
``.bak``。
"""

from __future__ import annotations

import datetime
import os
import uuid

from core.models import (DEFAULT_IDENTITY_ID, PlayerIdentity,
                         normalize_identity_id)
from persistence.json_store import load_json_with_backup, write_json_atomic

# 界面是下拉/菜单，身份数量与文本都设上限，避免出现无法辨认的条目：
# 每个维度最多 12 个自定义（通用身份不占维度名额），全部自定义共 48 个。
IDENTITY_PER_WORLD_LIMIT = 12
IDENTITY_TOTAL_LIMIT = 48
IDENTITY_LABEL_LIMIT = 24
IDENTITY_DESCRIPTION_LIMIT = 200
DEFAULT_LABEL = "默认身份"


class PlayerIdentityRepo:
    """自定义身份列表与各维度认领指针的读写；默认身份固定排第一。"""

    def __init__(self, data_dir: str = "data"):
        self._file = os.path.join(data_dir, "user", "identities.json")

    # ---------- 读 ----------
    def load(self) -> list:
        """全部自定义身份（默认身份恒在，排第一）；包身份不在此列。"""
        return self._parse(self._read_payload())[0]

    def claims(self) -> dict:
        """各维度的当前身份指针（原始值；不校验指向是否存在）。"""
        return self._parse(self._read_payload())[1]

    def active_id(self, world: str = "") -> str:
        """某维度存下的当前身份 id；未设置返回空串，由上层做兜底链。"""
        return self._parse(self._read_payload())[1].get(
            self._clean_world(world), "")

    def get(self, identity_id: str):
        """按 id 取自定义身份；不存在（含包身份）返回 None。"""
        target = normalize_identity_id(identity_id)
        return next((item for item in self.load() if item.id == target), None)

    def _read_payload(self) -> dict:
        data = load_json_with_backup(self._file)
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _clean_world(world) -> str:
        return world.strip() if isinstance(world, str) else ""

    def _parse(self, payload: dict):
        """把原始 JSON 归一为 (自定义身份列表, 认领指针表)，坏条目静默跳过。

        旧形状（identities / active_identity_id）就地映射为通用自定义与
        ``claims[""]``，本次读出后由下一次写盘落成新形状。
        """
        identities = []
        seen = set()
        raw = payload.get("custom")
        if not isinstance(raw, list):
            # 旧形状迁移：id 不变，全部归为通用（world=""）
            raw = payload.get("identities")
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            identity = PlayerIdentity.from_dict(item)
            if identity.pack_id or identity.id in seen:
                continue
            seen.add(identity.id)
            identities.append(identity)
        if DEFAULT_IDENTITY_ID in seen:
            identities.sort(key=lambda item: item.id != DEFAULT_IDENTITY_ID)
        else:
            identities.insert(0, PlayerIdentity())
        claims = {}
        raw_claims = payload.get("claims")
        if isinstance(raw_claims, dict):
            for world, identity_id in raw_claims.items():
                if not isinstance(identity_id, str) or not identity_id.strip():
                    continue
                claims[self._clean_world(world)] = normalize_identity_id(
                    identity_id)
        elif isinstance(payload.get("active_identity_id"), str):
            claims[""] = normalize_identity_id(payload["active_identity_id"])
        return identities, claims

    # ---------- 写 ----------
    def set_active(self, world: str, identity_id: str) -> str:
        """把某维度的认领指针指向 ``identity_id`` 并落盘（指向存在性由上层校验）。"""
        world = self._clean_world(world)
        target = normalize_identity_id(identity_id)
        identities, claims = self._parse(self._read_payload())
        if claims.get(world) != target:
            claims[world] = target
            self._write(identities, claims)
        return target

    def create(self, label: str, world: str = "", tags=None,
               description: str = ""):
        """新建自定义身份并把它设为该维度的当前身份（新建后通常就要以它开聊）。

        该维度自定义已达 ``IDENTITY_PER_WORLD_LIMIT``、总数达
        ``IDENTITY_TOTAL_LIMIT`` 或名字全空白时返回 None，由界面提示。
        """
        world = self._clean_world(world)
        identities, claims = self._parse(self._read_payload())
        if len(identities) >= IDENTITY_TOTAL_LIMIT:
            return None
        if world and sum(1 for item in identities
                         if item.world == world) >= IDENTITY_PER_WORLD_LIMIT:
            return None
        label = self._clean_label(label)
        if not label:
            return None
        identity = PlayerIdentity(
            id=self._new_id(identities), label=label,
            description=self._clean_description(description),
            world=world, tags=list(tags) if isinstance(tags, list) else [])
        identities.append(identity)
        claims[world] = identity.id
        self._write(identities, claims)
        return identity

    def rename(self, identity_id: str, label: str) -> bool:
        """改自定义身份的显示名（默认身份也可以改，id 不变）；旧名追加进
        ``former_labels`` 供档案导出脱敏。包身份不归本文件管，一律返回 False。"""
        target = normalize_identity_id(identity_id)
        label = self._clean_label(label)
        if not label:
            return False
        identities, claims = self._parse(self._read_payload())
        identity = next((item for item in identities if item.id == target), None)
        if identity is None or identity.label == label:
            return False
        identity.former_labels.append(identity.label)
        identity.label = label
        identity.updated_at = datetime.datetime.now().isoformat()
        self._write(identities, claims)
        return True

    def assign_world(self, identity_id: str, world: str) -> bool:
        """把自定义身份指派到某个维度（或指回通用），id 与线程跟着走。

        默认身份固定通用（它是一切维度的兜底）；目标维度自定义已满时拒绝。
        """
        target = normalize_identity_id(identity_id)
        world = self._clean_world(world)
        identities, claims = self._parse(self._read_payload())
        identity = next((item for item in identities if item.id == target), None)
        if identity is None or identity.id == DEFAULT_IDENTITY_ID:
            return False
        if identity.world == world:
            return True
        if world and sum(1 for item in identities
                         if item.world == world) >= IDENTITY_PER_WORLD_LIMIT:
            return False
        identity.world = world
        identity.updated_at = datetime.datetime.now().isoformat()
        self._write(identities, claims)
        return True

    def _write(self, identities: list, claims: dict):
        write_json_atomic(self._file, {
            "claims": dict(claims),
            "custom": [item.__dict__ for item in identities],
        })

    # ---------- 内部 ----------
    @staticmethod
    def _new_id(identities: list) -> str:
        """稳定的线程键：短 uuid，避开默认 id 与既有键。"""
        used = {item.id for item in identities}
        while True:
            candidate = uuid.uuid4().hex[:10]
            if candidate != DEFAULT_IDENTITY_ID and candidate not in used:
                return candidate

    @staticmethod
    def _clean_label(label) -> str:
        if not isinstance(label, str):
            return ""
        return " ".join(label.split())[:IDENTITY_LABEL_LIMIT]

    @staticmethod
    def _clean_description(description) -> str:
        if not isinstance(description, str):
            return ""
        return " ".join(description.split())[:IDENTITY_DESCRIPTION_LIMIT]
