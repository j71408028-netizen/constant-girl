"""本地账号标识（``data/user/account.json``）。

档案里的通讯对象化名由 ``blake2b(account_id + identity_id)`` 派生：账号标识是
本地私有盐，缺失时账号可枚举身份 id 也无法反查化名，不同玩家认领同一个世界
包身份也不会撞号。首次读取时生成并落盘，此后终生不变；将来接入服务器时换成
真账号 id，派生规则不变。

文件结构::

    {"account_id": "<32 位十六进制>"}

文件损坏、不可写一律不阻断调用方：读到坏值就重生成，写不进去就本次会话内
沿用新值（化名在下次启动时可能变一次，这比让档案导出失败更可接受）。
"""

from __future__ import annotations

import os
import uuid

from persistence.json_store import load_json_with_backup, write_json_atomic

ACCOUNT_ID_MIN_LENGTH = 8


class AccountRepo:
    """本地账号标识的读写；``account_id()`` 永远返回非空串。"""

    def __init__(self, data_dir: str = "data"):
        self._file = os.path.join(data_dir, "user", "account.json")
        self._cached = ""

    def account_id(self) -> str:
        if self._cached:
            return self._cached
        value = self._read()
        if not value:
            value = uuid.uuid4().hex
            self._write(value)
        self._cached = value
        return value

    def _read(self) -> str:
        data = load_json_with_backup(self._file)
        value = data.get("account_id") if isinstance(data, dict) else None
        if not isinstance(value, str):
            return ""
        value = value.strip()
        return value if len(value) >= ACCOUNT_ID_MIN_LENGTH else ""

    def _write(self, value: str) -> None:
        try:
            write_json_atomic(self._file, {"account_id": value}, backup=False)
        except OSError as e:
            print(f"[AccountRepo] 账号标识写入失败（本次会话沿用内存值）: {e}")
