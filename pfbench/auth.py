# -*- coding: utf-8 -*-
"""本地多用户认证与角色存储。

默认不启用；设置 PFBENCH_AUTH_REQUIRED=1 后，Streamlit 登录要求
output/users.json 中的用户。密码使用 PBKDF2-HMAC-SHA256 加盐保存，
不保存明文。角色为 admin / operator / viewer。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from .paths import OUTPUT_DIR

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
ROLES = ("admin", "operator", "viewer")
DEFAULT_ITERATIONS = 210_000
_TRUE_VALUES = {"1", "true", "yes", "on"}


def users_path() -> Path:
    return Path(os.environ.get("PFBENCH_USERS_FILE", str(OUTPUT_DIR / "users.json")))


def auth_required() -> bool:
    return os.environ.get("PFBENCH_AUTH_REQUIRED", "").strip().lower() in _TRUE_VALUES


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def hash_password(password: str, salt: bytes | None = None,
                  iterations: int = DEFAULT_ITERATIONS) -> dict:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"),
                                 salt, int(iterations))
    return {"algo": "pbkdf2_sha256", "iterations": int(iterations),
            "salt": _b64(salt), "hash": _b64(digest)}


def verify_password(password: str, record: dict) -> bool:
    try:
        if record.get("algo") != "pbkdf2_sha256":
            return False
        salt = _unb64(record["salt"])
        expected = _unb64(record["hash"])
        digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"),
                                     salt, int(record.get("iterations", DEFAULT_ITERATIONS)))
        return hmac.compare_digest(digest, expected)
    except Exception:
        return False


def _validate_username(username: str) -> str:
    if not USERNAME_RE.fullmatch(str(username or "")):
        raise ValueError("用户名须为 1-64 位字母、数字、点、下划线或连字符")
    return str(username)


def _validate_role(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"无效角色：{role}；可选 {', '.join(ROLES)}")
    return role


def load_users(path: Path | None = None) -> dict:
    path = Path(path) if path else users_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_users_atomic(users: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(users, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def save_users(users: dict, path: Path | None = None) -> None:
    _save_users_atomic(users, Path(path) if path else users_path())


def create_user(username: str, password: str, role: str = "operator",
                overwrite: bool = False, path: Path | None = None) -> dict:
    username = _validate_username(username)
    _validate_role(role)
    if len(str(password or "")) < 8:
        raise ValueError("密码长度至少为 8")
    users = load_users(path)
    if username in users and not overwrite:
        raise ValueError("用户已存在")
    users[username] = {"username": username, "role": role,
                       "password": hash_password(password),
                       "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    save_users(users, path)
    return {"username": username, "role": role}


def set_password(username: str, password: str, path: Path | None = None) -> None:
    users = load_users(path)
    if username not in users:
        raise ValueError("用户不存在")
    if len(str(password or "")) < 8:
        raise ValueError("密码长度至少为 8")
    users[username]["password"] = hash_password(password)
    save_users(users, path)


def set_role(username: str, role: str, path: Path | None = None) -> None:
    _validate_role(role)
    users = load_users(path)
    if username not in users:
        raise ValueError("用户不存在")
    if users[username].get("role") == "admin" and role != "admin":
        admins = sum(1 for u in users.values() if u.get("role") == "admin")
        if admins <= 1:
            raise ValueError("至少保留一个 admin 用户")
    users[username]["role"] = role
    save_users(users, path)


def delete_user(username: str, path: Path | None = None) -> None:
    users = load_users(path)
    if username not in users:
        raise ValueError("用户不存在")
    if users[username].get("role") == "admin":
        admins = sum(1 for u in users.values() if u.get("role") == "admin")
        if admins <= 1:
            raise ValueError("至少保留一个 admin 用户")
    del users[username]
    save_users(users, path)


def list_users(path: Path | None = None) -> list[dict]:
    return [{"username": name, "role": rec.get("role", "viewer"),
             "created": rec.get("created", "")}
            for name, rec in sorted(load_users(path).items())]


def authenticate(username: str, password: str, path: Path | None = None) -> dict | None:
    rec = load_users(path).get(str(username or ""))
    if not rec or not verify_password(password, rec.get("password", {})):
        return None
    return {"username": str(username), "role": rec.get("role", "viewer")}


__all__ = ["ROLES", "auth_required", "users_path", "hash_password", "verify_password",
           "load_users", "save_users", "create_user", "set_password", "set_role",
           "delete_user", "list_users", "authenticate"]
