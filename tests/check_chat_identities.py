"""身份模型守卫：自定义身份、维度认领、包声明身份与维度解析链。

覆盖设计（user-profile §3/§4）中不依赖界面的部分：
- 身份仓库新形状（claims + custom）：空档即只有默认身份、认领指针原始存取；
- 旧形状（identities / active_identity_id）一次性迁移：id 不变、全部归通用，
  线程键不变；
- 新建/改名（former_labels）/指派维度与每维度、总数上限；
- 身份池按维度合并：默认兜底恒在，包声明条目带包前缀 id，坏条目跳过；
- 认领指针的兜底链（维度认领 → 通用认领 → 默认身份）与非法指向拒绝；
- 包声明维度默认封闭自定义身份，allow_custom_identities 开放，通用与
  未声明维度不受限；
- world_of_character 解析链：position → 出身包声明（恰好一个）→ ""；
- services.chat / dungeon 不 import services.profile（层级红线）。

用法：``python tests/check_chat_identities.py``
"""
from __future__ import annotations

import ast
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import (  # noqa: E402
    DEFAULT_IDENTITY_ID, ChatMessage, CharacterSnapshot, ModelTuning)
from persistence.chat_repo import ChatRepo  # noqa: E402
from persistence.player_identity_repo import (  # noqa: E402
    IDENTITY_PER_WORLD_LIMIT, IDENTITY_TOTAL_LIMIT, PlayerIdentityRepo)
from persistence.world_pack import (  # noqa: E402
    WorldState, load_manifest_file, load_pack_identities)
from services.chat import ChatService  # noqa: E402
from services.profile import world_of_character  # noqa: E402


def _check(problems, name, ok, extra=""):
    if not ok:
        problems.append(name + (f" <{extra}>" if extra else ""))


def _identities_path(root):
    return os.path.join(root, "user", "identities.json")


def _raw(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _make_pack(root, pack_id="townlife", worlds=("TH",),
               allow_custom=False, identities=None):
    """在临时数据目录里部署一个最小世界包，返回其清单。"""
    pack_root = os.path.join(root, "worlds", pack_id)
    os.makedirs(pack_root, exist_ok=True)
    manifest_data = {"world_id": pack_id, "name": "小镇", "worlds": list(worlds)}
    if allow_custom:
        manifest_data["allow_custom_identities"] = True
    with open(os.path.join(pack_root, "world.json"), "w",
              encoding="utf-8") as handle:
        json.dump(manifest_data, handle, ensure_ascii=False)
    if identities is not None:
        with open(os.path.join(pack_root, "identities.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(identities, handle, ensure_ascii=False)
    return load_manifest_file(os.path.join(pack_root, "world.json"))


def check_repo_defaults() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_repo_")
    repo = PlayerIdentityRepo(root)
    identities = repo.load()
    _check(problems, "空档应只有一个默认身份",
           [item.id for item in identities] == ["default"],
           [item.id for item in identities])
    _check(problems, "空档的通用认领应为空（由服务层兜底到默认身份）",
           repo.active_id() == "", repo.active_id())
    _check(problems, "只读不应写盘", not os.path.exists(_identities_path(root)))

    created = repo.create("  调查员  ")
    _check(problems, "新建身份应去空白并落盘",
           created is not None and created.label == "调查员", created)
    _check(problems, "新建后通用认领指向新身份",
           repo.active_id() == created.id, repo.active_id())
    payload = _raw(_identities_path(root))
    _check(problems, "落盘应为 claims + custom 新形状",
           isinstance(payload.get("claims"), dict)
           and len(payload.get("custom", [])) == 2
           and payload["claims"].get("") == created.id, payload)
    _check(problems, "新身份应归为通用（world 为空）",
           all(item["world"] == "" for item in payload["custom"]), payload)

    reloaded = PlayerIdentityRepo(root)
    _check(problems, "重新打开应保留新建的身份与认领指针",
           [item.label for item in reloaded.load()] == ["默认身份", "调查员"]
           and reloaded.active_id() == created.id,
           reloaded.active_id())

    _check(problems, "空白名字应被拒绝", repo.create("   ") is None)
    return problems


def check_legacy_migration() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_legacy_")
    os.makedirs(os.path.join(root, "user"), exist_ok=True)
    with open(_identities_path(root), "w", encoding="utf-8") as handle:
        json.dump({"identities": [
            {"id": "default", "label": "默认身份", "description": ""},
            {"id": "f776e7bd4d", "label": "137", "description": "旧备注"},
        ], "active_identity_id": "f776e7bd4d"}, handle, ensure_ascii=False)

    repo = PlayerIdentityRepo(root)
    identities = repo.load()
    _check(problems, "旧档迁移后仍是两个身份且 id 不变",
           [item.id for item in identities] == ["default", "f776e7bd4d"],
           [item.id for item in identities])
    _check(problems, "旧身份应全部归为通用（线程键不变）",
           all(item.world == "" for item in identities),
           [item.world for item in identities])
    _check(problems, "旧当前指针应成为通用认领",
           repo.active_id() == "f776e7bd4d", repo.active_id())

    # 触发一次写盘后文件应落成新形状
    repo.set_active("", "default")
    payload = _raw(_identities_path(root))
    _check(problems, "一次写入后旧形状应被新形状替换",
           "identities" not in payload and "active_identity_id" not in payload
           and payload["claims"].get("") == "default", payload)
    return problems


def check_repo_edges() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_edge_")
    repo = PlayerIdentityRepo(root)
    created = repo.create("调查员")
    _check(problems, "改名应成功", repo.rename(created.id, "旧调查员"))
    renamed = next(item for item in repo.load() if item.id == created.id)
    _check(problems, "改名只改显示名、id 不变", renamed.label == "旧调查员",
           renamed.label)
    _check(problems, "改名应把旧名追加进 former_labels",
           renamed.former_labels == ["调查员"], renamed.former_labels)
    _check(problems, "空名字改名应被拒绝", not repo.rename(created.id, "  "))

    # 每维度上限：往 TH 塞满
    while True:
        th_count = sum(1 for item in repo.load() if item.world == "TH")
        if th_count >= IDENTITY_PER_WORLD_LIMIT:
            break
        if repo.create(f"身份{th_count}", "TH") is None:
            break
    _check(problems, "TH 自定义达到每维度上限后应拒绝新建",
           sum(1 for item in repo.load() if item.world == "TH")
           == IDENTITY_PER_WORLD_LIMIT
           and repo.create("再一个", "TH") is None,
           sum(1 for item in repo.load() if item.world == "TH"))
    _check(problems, "通用不占维度名额：满维度后通用仍可新建",
           repo.create("通用人") is not None)
    _check(problems, "指派进满维度应被拒绝",
           not repo.assign_world(next(item.id for item in repo.load()
                                      if item.world == ""), "TH"))

    # 指派与默认身份保护
    movable = repo.create("流浪", "")
    _check(problems, "指派到未满维度应成功",
           repo.assign_world(movable.id, "RW")
           and next(item for item in repo.load()
                    if item.id == movable.id).world == "RW")
    _check(problems, "指派回通用应成功", repo.assign_world(movable.id, ""))
    _check(problems, "默认身份不可指派",
           not repo.assign_world(DEFAULT_IDENTITY_ID, "TH"))
    _check(problems, "包身份不在仓库里，rename 应返回 False",
           not repo.rename("townlife-nightshift", "改名"))

    # 总数上限
    while len(repo.load()) < IDENTITY_TOTAL_LIMIT:
        if repo.create(f" filler{len(repo.load())}") is None:
            break
    _check(problems, "自定义总数达到上限后应拒绝新建",
           len(repo.load()) == IDENTITY_TOTAL_LIMIT
           and repo.create("超了") is None, len(repo.load()))

    # 坏档
    broken = tempfile.mkdtemp(prefix="ident_broken_")
    os.makedirs(os.path.join(broken, "user"), exist_ok=True)
    with open(_identities_path(broken), "w", encoding="utf-8") as handle:
        handle.write("{ not json")
    _check(problems, "坏档应回退默认身份而不崩",
           [item.id for item in PlayerIdentityRepo(broken).load()] == ["default"])
    return problems


def check_thread_ids() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_threads_")
    repo = ChatRepo(root)
    _check(problems, "没有存档时线程列表应为空", repo.thread_ids("g1") == [])

    # 旧 chat.json → 默认身份
    legacy = os.path.join(root, "archives", "g1", "chat.json")
    os.makedirs(os.path.dirname(legacy), exist_ok=True)
    with open(legacy, "w", encoding="utf-8") as handle:
        handle.write("{}")
    _check(problems, "旧 chat.json 应计为默认身份线程",
           repo.thread_ids("g1") == ["default"], repo.thread_ids("g1"))

    # 新布局线程，默认身份排第一；包前缀 id 与普通线程并列
    threads = os.path.join(root, "archives", "g1", "chats")
    os.makedirs(threads, exist_ok=True)
    for name in ("abc123", "townlife-nightshift"):
        with open(os.path.join(threads, name + ".json"), "w",
                  encoding="utf-8") as h:
            h.write("{}")
    _check(problems, "默认身份应排在其它线程之前且包前缀 id 照常枚举",
           repo.thread_ids("g1") == ["default", "abc123", "townlife-nightshift"],
           repo.thread_ids("g1"))
    return problems


def check_pack_identities() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_pack_")
    manifest = _make_pack(root, identities={"identities": [
        {"id": "nightshift", "world": "TH", "label": "夜班的我",
         "tags": ["夜班"], "description": "第三区的夜班调度员"},
        {"id": "Bad Id", "world": "TH", "label": "坏 id"},
        {"id": "elsewhere", "world": "RW", "label": "未声明维度"},
        {"id": "nightshift", "world": "TH", "label": "重复 id"},
    ]})
    loaded = load_pack_identities(manifest, root)
    _check(problems, "合法条目应加载且 id 带包前缀",
           [item.id for item in loaded] == ["townlife-nightshift"],
           [item.id for item in loaded])
    _check(problems, "包条目应记录来源包与归属维度",
           loaded[0].pack_id == "townlife" and loaded[0].world == "TH",
           loaded[0])

    ws = WorldState(root, manifest)
    service = ChatService(data_dir=root, world_state=ws,
                          world_stance_provider=lambda: "coexist")
    _check(problems, "TH 身份池 = 默认 + 包声明",
           [item.id for item in service.identities("TH")]
           == ["default", "townlife-nightshift"],
           [item.id for item in service.identities("TH")])
    _check(problems, "通用身份池应只有默认身份（无自定义时）",
           [item.id for item in service.identities("")] == ["default"],
           [item.id for item in service.identities("")])

    # 认领与兜底链
    _check(problems, "TH 无认领时兜底默认身份",
           service.active_identity_id("TH") == "default")
    _check(problems, "认领包身份应生效",
           service.set_active_identity("TH", "townlife-nightshift")
           == "townlife-nightshift"
           and service.active_identity_id("TH") == "townlife-nightshift")
    _check(problems, "非法指向应保持原值",
           service.set_active_identity("TH", "ghost") == "townlife-nightshift")

    generic = service.create_identity("通用人")
    _check(problems, "通用认领应作为其他维度的兜底",
           service.active_identity_id("RW") == generic.id,
           service.active_identity_id("RW"))
    _check(problems, "TH 的认领不受通用认领影响",
           service.active_identity_id("TH") == "townlife-nightshift")

    # 包声明维度默认封闭；通用与未声明维度不受限
    _check(problems, "包声明维度默认拒绝新建自定义身份",
           service.create_identity("闯入者", "TH") is None)
    _check(problems, "通用维度不受包开关约束",
           service.create_identity("再来一人", "") is not None)
    _check(problems, "未声明维度不受包开关约束",
           service.create_identity("自由人", "RW") is not None)

    open_manifest = _make_pack(root, allow_custom=True)
    open_service = ChatService(data_dir=root,
                               world_state=WorldState(root, open_manifest),
                               world_stance_provider=lambda: "coexist")
    _check(problems, "allow_custom_identities 开放后包维度可新建",
           open_service.create_identity("住户", "TH") is not None)
    return problems


def _snap(**kwargs):
    """构造带出身包记录的快照（origin_world 记在调制烙印上）。"""
    origin = kwargs.pop("origin_pack", None)
    tuning = ModelTuning(origin_world=origin)
    return CharacterSnapshot(giantess_id="g", name="她",
                             model_tuning=tuning, **kwargs)


def check_world_of_character() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_world_")
    _make_pack(root, pack_id="single", worlds=("TH",))
    _make_pack(root, pack_id="multi", worlds=("TH", "RW"))

    _check(problems, "position 的维度段最可靠",
           world_of_character(_snap(position="TH"), data_dir=root) == "TH")
    _check(problems, "无 position 时出身包恰好声明一个维度才采用",
           world_of_character(_snap(origin_pack={"pack_id": "single",
                                                 "name": "单", "version": "1"}),
                              data_dir=root) == "TH")
    _check(problems, "出身包声明多个维度时不猜",
           world_of_character(_snap(origin_pack={"pack_id": "multi",
                                                 "name": "多", "version": "1"}),
                              data_dir=root) == "")
    _check(problems, "出身包不存在时回退通用",
           world_of_character(_snap(origin_pack={"pack_id": "ghost",
                                                 "name": "失", "version": "1"}),
                              data_dir=root) == "")
    _check(problems, "毫无线索时返回通用",
           world_of_character(_snap(), data_dir=root) == "")
    return problems


def check_import_redlines() -> list:
    """services.chat 与 dungeon 不得 import services.profile（R1/R2 守卫）。"""
    problems = []

    def _imported_names(node):
        if isinstance(node, ast.Import):
            return [alias.name for alias in node.names]
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            return [f"{node.module}.{alias.name}" for alias in node.names]
        return []

    for root_dir in ("services/chat", "dungeon"):
        for path in (ROOT / root_dir).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                for name in _imported_names(node):
                    if name == "services.profile" or name.startswith(
                            "services.profile."):
                        problems.append(f"{path.name} 越界 import {name}")
    return problems


def check_unread_aggregation() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_unread_")
    service = ChatService(data_dir=root,
                          world_stance_provider=lambda: "coexist")
    second = service.create_identity("调查员")

    for identity_id, char_count, user_count in (
            ("default", 2, 1), (second.id, 1, 0)):
        thread = service.chat_repo.load("g1", identity_id)
        for _ in range(char_count):
            thread.messages.append(ChatMessage(role="char", text="回复",
                                               status="delivered"))
        for _ in range(user_count):
            thread.messages.append(ChatMessage(role="user", text="我说"))
        service.chat_repo.save(thread)

    counts = service.unread_by_identity("g1")
    _check(problems, "未读应按线程分别统计且只算已投递角色消息",
           counts == {"default": 2, second.id: 1}, counts)
    _check(problems, "总量应为各线程之和", service.unread_total("g1") == 3)

    # 读掉一条线程后，另一条不受影响
    service.mark_char_messages_read("g1", identity_id=second.id)
    _check(problems, "标记已读只作用于指定线程",
           service.unread_total("g1") == 2
           and service.unread_by_identity("g1") == {"default": 2},
           service.unread_by_identity("g1"))

    # 没落盘的身份不产生未读
    third = service.create_identity("邻居")
    _check(problems, "没有存档的身份不应出现在未读里",
           third.id not in service.unread_by_identity("g1"))
    return problems


def check_identity_in_thread() -> list:
    problems = []
    root = tempfile.mkdtemp(prefix="ident_persist_")
    service = ChatService(data_dir=root,
                          world_stance_provider=lambda: "coexist")
    other = service.create_identity("邻居")
    thread = service.chat_repo.load("g1", other.id)
    thread.attitude = 30
    thread.messages.append(ChatMessage(role="char", text="你好",
                                       status="delivered"))
    service.chat_repo.save(thread)

    payload = _raw(os.path.join(root, "archives", "g1", "chats",
                                other.id + ".json"))
    _check(problems, "线程存档应记录 identity_id",
           payload.get("identity_id") == other.id, payload.get("identity_id"))
    _check(problems, "默认身份线程不受影响",
           service.chat_repo.load("g1", "default").attitude == 0)
    return problems


def main() -> int:
    problems = (check_repo_defaults() + check_legacy_migration()
                + check_repo_edges() + check_thread_ids()
                + check_pack_identities() + check_world_of_character()
                + check_import_redlines()
                + check_unread_aggregation() + check_identity_in_thread())
    if problems:
        print("[check_chat_identities] FAILED")
        for item in problems:
            print("  - " + item)
        return 1
    print("[check_chat_identities] PASSED：身份模型、维度认领与包声明身份符合预期")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
