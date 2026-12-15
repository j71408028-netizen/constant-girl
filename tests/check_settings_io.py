# -*- coding: utf-8 -*-
"""设置 / API 配置落盘自检（N2）：原子写、.bak 回退、失败不清空、不回显密钥。

用法：``python tests/check_settings_io.py``
只碰系统临时目录，不读写真实 data/。
"""

import contextlib
import io
import json
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_report_path = os.path.join(tempfile.mkdtemp(prefix="settings_io_check_"), "report.txt")
_log = open(_report_path, "w", encoding="utf-8")
sys.stdout = _log
sys.stderr = _log

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


from persistence.json_store import write_json_atomic  # noqa: E402
from persistence.settings_repo import AiKeysRepo, SettingsRepo  # noqa: E402

# ---------------- 1. 正常写：原子写 + .bak ----------------
tmp = tempfile.mkdtemp(prefix="settings_io_")
os.makedirs(os.path.join(tmp, "user"), exist_ok=True)
settings_path = os.path.join(tmp, "user", "settings.json")
keys_path = os.path.join(tmp, "user", "api_keys.json")
repo = SettingsRepo(data_dir=tmp)

repo.save({"seed": 1, "ai_configs": {"openai": {"api_key": "sk-OLD"}}})
check("首次保存内容正确", json.load(open(settings_path, encoding="utf-8"))["seed"] == 1)
repo.save({"seed": 2, "ai_configs": {"openai": {"api_key": "sk-NEW"}}})
check("再次保存主文件是新值", json.load(open(settings_path, encoding="utf-8"))["seed"] == 2)
check("再次保存 .bak 是旧值",
      json.load(open(settings_path + ".bak", encoding="utf-8"))["seed"] == 1)
check("API 配置主文件是新密钥",
      json.load(open(keys_path, encoding="utf-8"))["openai"]["api_key"] == "sk-NEW")
check("API 配置 .bak 是旧密钥",
      json.load(open(keys_path + ".bak", encoding="utf-8"))["openai"]["api_key"] == "sk-OLD")
check("无残留 .tmp",
      not os.path.exists(settings_path + ".tmp") and not os.path.exists(keys_path + ".tmp"))

# ---------------- 2. 主文件损坏：回退 .bak ----------------
with open(settings_path, "w", encoding="utf-8") as f:
    f.write("{半截坏文件")
with open(keys_path, "w", encoding="utf-8") as f:
    f.write("{半截坏文件")
loaded = repo.load()
check("settings 损坏时回退 .bak", loaded.get("seed") == 1, loaded.get("seed"))
check("API 配置损坏时回退 .bak（旧密钥仍在）",
      loaded["ai_configs"]["openai"]["api_key"] == "sk-OLD",
      loaded["ai_configs"])

# ---------------- 3. 失败路径：不清空主文件、不回显密钥 ----------------
fail_dir = tempfile.mkdtemp(prefix="settings_io_fail_")
os.makedirs(os.path.join(fail_dir, "user"), exist_ok=True)
fsettings = os.path.join(fail_dir, "user", "settings.json")
fkeys = os.path.join(fail_dir, "user", "api_keys.json")
write_json_atomic(fsettings, {"seed": 7})
write_json_atomic(fkeys, {"openai": {"api_key": "sk-KEEP"}})

buf = io.StringIO()
with patch("persistence.json_store.os.replace", side_effect=OSError("占位写入失败")):
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            AiKeysRepo(data_dir=fail_dir).save({"openai": {"api_key": "sk-SECRET-N2"}})
        except OSError:
            pass
check("API 配置写入失败时主文件保持旧密钥",
      json.load(open(fkeys, encoding="utf-8"))["openai"]["api_key"] == "sk-KEEP")
check("API 配置失败输出不回显密钥",
      "sk-SECRET-N2" not in buf.getvalue(), buf.getvalue())

buf = io.StringIO()
# 第一次 replace（api_keys）成功，第二次（settings）失败
with patch("persistence.json_store.os.replace",
           side_effect=[None, OSError("占位写入失败")]):
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            SettingsRepo(data_dir=fail_dir).save(
                {"seed": 9, "ai_configs": {"openai": {"api_key": "sk-SECRET-N2"}}})
        except OSError:
            pass
check("settings 写入失败时主文件保持旧值",
      json.load(open(fsettings, encoding="utf-8")) == {"seed": 7})
check("settings 失败输出不回显密钥",
      "sk-SECRET-N2" not in buf.getvalue(), buf.getvalue())

# ---------------- 结论 ----------------
_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_settings_io] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_settings_io] PASSED {total}/{total}")
print(f"[check_settings_io] report: {_report_path}")
sys.exit(1 if failures else 0)
