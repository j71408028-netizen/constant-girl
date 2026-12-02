"""世界包解锁自检：锁定遮罩摘掉的子控件必须按 pack 依赖顺序恢复。

用法：``python tests/check_world_pack_unlock_ui.py``

**为什么需要**：``CardManager._mask_world_locked`` 会把 ``scope_box`` 与
``head_right`` 都从 ``top_row`` 的 pack 管理器摘掉。若解锁时先执行
``scope_box.pack(before=head_right)``，Tk 会因为参照控件尚未 pack 而抛
``TclError: window ... isn't packed``，表现为资源中心加载世界包后点「停用」报错、
遮罩和右栏再也回不来。

本守卫不开 GUI：用桩控件模拟 pack / pack_forget / destroy 及 ``before`` 约束，
跑完整的 set_world_locked(True/False) 轮次，覆盖普通视图与类型视图。
退出码：0 = 通过；1 = 存在违规。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


class TclErrorStub(Exception):
    pass


class FakeWidget:
    """只实现本守卫涉及的 pack 语义：before 的参照必须已被 pack。"""

    def __init__(self, parent=None, **kwargs):
        self.name = kwargs.pop("name", "widget")
        self.parent = parent
        self.packed = False
        self.destroyed = False
        self.order = []
        self.children = []
        if parent is not None:
            parent.children.append(self)

    def pack(self, **kwargs):
        before = kwargs.get("before")
        if before is not None:
            if before.parent is not self.parent:
                raise TclErrorStub(f"{before.name} is not a sibling")
            if not before.packed:
                raise TclErrorStub(f"window {before.name} isn't packed")
        self.packed = True
        if self in self.parent.order:
            self.parent.order.remove(self)
        if before is None:
            self.parent.order.append(self)
        else:
            self.parent.order.insert(self.parent.order.index(before), self)

    def pack_forget(self):
        self.packed = False
        if self.parent is not None and self in self.parent.order:
            self.parent.order.remove(self)

    def destroy(self):
        self.pack_forget()
        self.destroyed = True

    def slaves(self):
        return [child for child in self.order if child.packed]


from ui.ctk import managers as managers_mod  # noqa: E402


class FakeManager(FakeWidget):
    set_world_locked = managers_mod.CardManager.set_world_locked
    _mask_world_locked = managers_mod.CardManager._mask_world_locked
    _unmask_world_locked = managers_mod.CardManager._unmask_world_locked
    _show_workspace = managers_mod.CardManager._show_workspace
    _hide_workspace = managers_mod.CardManager._hide_workspace

    def __init__(self, *, type_view_active=False):
        super().__init__(name="manager")
        self.item_name = "地标"
        self._world_locked = False
        self._lock_overlay = None
        self.top_row = FakeWidget(self, name="top_row")
        self.scope_box = FakeWidget(self.top_row, name="scope_box")
        self.head_right = FakeWidget(self.top_row, name="head_right")
        self.scope_box.pack(side="left")
        self.head_right.pack(side="right")
        self.rail = FakeWidget(self, name="rail")
        self.pane = FakeWidget(self, name="pane")
        self._show_workspace()
        self.type_view_active = type_view_active
        self.type_view = FakeWidget(self, name="type_view") if type_view_active else None


# 锁定遮罩用 CTkFrame / CTkLabel 构造，这里临时换成桩，避免依赖显示环境。
_orig_frame = managers_mod.ctk.CTkFrame
_orig_label = managers_mod.ctk.CTkLabel
managers_mod.ctk.CTkFrame = FakeWidget
managers_mod.ctk.CTkLabel = FakeWidget
try:
    for type_view_active in (False, True):
        mode = "类型视图" if type_view_active else "卡片视图"
        mgr = FakeManager(type_view_active=type_view_active)

        try:
            mgr.set_world_locked(True)
            locked_ok = (mgr.scope_box.packed is False
                         and mgr.head_right.packed is False
                         and mgr.rail.packed is False
                         and mgr.pane.packed is False
                         and mgr._lock_overlay is not None
                         and mgr._lock_overlay.packed)
            if type_view_active:
                locked_ok = locked_ok and not mgr.type_view.packed
        except Exception as exc:
            locked_ok = False
            exc_info = repr(exc)
        else:
            exc_info = ""
        check(f"{mode}：激活世界包后遮罩生效", locked_ok, exc_info)

        try:
            mgr.set_world_locked(False)
            unlocked_ok = (mgr._lock_overlay is None
                           and mgr.scope_box.packed
                           and mgr.head_right.packed
                           and mgr.top_row.slaves().index(mgr.scope_box)
                           < mgr.top_row.slaves().index(mgr.head_right))
            if type_view_active:
                unlocked_ok = (unlocked_ok and mgr.type_view.packed
                               and not mgr.rail.packed and not mgr.pane.packed)
            else:
                unlocked_ok = unlocked_ok and mgr.rail.packed and mgr.pane.packed
        except Exception as exc:
            unlocked_ok = False
            exc_info = repr(exc)
        else:
            exc_info = ""
        check(f"{mode}：停用世界包后原视图完整恢复", unlocked_ok, exc_info)

        try:
            for _ in range(2):
                mgr.set_world_locked(True)
                mgr.set_world_locked(False)
            repeated_ok = (mgr.scope_box.packed and mgr.head_right.packed
                           and mgr._lock_overlay is None)
        except Exception as exc:
            repeated_ok = False
            exc_info = repr(exc)
        else:
            exc_info = ""
        check(f"{mode}：反复装卸不累积遮罩、不丢控件", repeated_ok, exc_info)

    # 守卫敏感性：回到「先 pack scope_box，before 指向未 pack 的 head_right」的旧写法，
    # 桩必须能复现 TclError；否则上面的通过结果没有意义。
    mgr = FakeManager()
    mgr.scope_box.pack_forget()
    mgr.head_right.pack_forget()
    try:
        mgr.scope_box.pack(side="left", before=mgr.head_right)
    except TclErrorStub:
        reproduced = True
    else:
        reproduced = False
    check("桩能复现 before 参照未 pack 的 TclError", reproduced)
finally:
    managers_mod.ctk.CTkFrame = _orig_frame
    managers_mod.ctk.CTkLabel = _orig_label

print(f"\n{len(failures)} failures / {total} checks")
sys.exit(1 if failures else 0)
