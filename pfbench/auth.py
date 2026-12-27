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
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

from .paths import OUTPUT_DIR

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
ROLES = ("admin", "operator", "viewer")
DEFAULT_ITERATIONS = 210_000
_TRUE_VALUES = {"1", "true", "yes", "on"}


class AuthStoreError(ValueError):
    """The user store is unreadable/corrupt; callers must not overwrite it."""


@contextmanager
def _store_lock(path: Path, timeout: float = 5.0):
    """Cross-platform best-effort lock for read-modify-write user updates."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + timeout
    fd = None
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise AuthStoreError("用户库正在被其他进程修改，请稍后重试")
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            lock.unlink()
        except OSError:
            pass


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
    except Exception as exc:
        at = time.strftime("%Y%m%d_%H%M%S")
        backup = path.with_name(f"{path.name}.corrupt-{at}")
        try:
            if not backup.exists():
                shutil.copy2(path, backup)
        except OSError:
            backup = path
        raise AuthStoreError(f"用户库文件损坏；已保留原文件（{backup}）") from exc
    if not isinstance(data, dict):
        raise AuthStoreError("用户库格式无效（根节点必须是对象）")
    return data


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


def _safe_role(record: dict) -> str:
    role = record.get("role", "viewer") if isinstance(record, dict) else "viewer"
    return role if role in ROLES else "viewer"


def session_version(username: str, record: dict) -> str:
    """Revocable session marker; changes on password/role/explicit version update."""
    pw = record.get("password", {}) if isinstance(record, dict) else {}
    raw = "|".join([str(username), _safe_role(record), str(pw.get("hash", "")),
                    str(record.get("session_version", ""))])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def get_user(username: str, path: Path | None = None) -> dict | None:
    rec = load_users(path).get(str(username or ""))
    if not isinstance(rec, dict):
        return None
    return {"username": str(username), "role": _safe_role(rec),
            "session_version": session_version(str(username), rec)}


def create_user(username: str, password: str, role: str = "operator",
                overwrite: bool = False, path: Path | None = None) -> dict:
    username = _validate_username(username)
    _validate_role(role)
    if len(str(password or "")) < 8:
        raise ValueError("密码长度至少为 8")
    path = Path(path) if path else users_path()
    with _store_lock(path):
        users = load_users(path)
        if username in users and not overwrite:
            raise ValueError("用户已存在")
        if username in users and users[username].get("role") == "admin" and role != "admin":
            admins = sum(1 for u in users.values() if u.get("role") == "admin")
            if admins <= 1:
                raise ValueError("至少保留一个 admin 用户")
        users[username] = {"username": username, "role": role,
                           "password": hash_password(password),
                           "session_version": secrets.token_hex(16),
                           "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        save_users(users, path)
    return {"username": username, "role": role}


def set_password(username: str, password: str, path: Path | None = None) -> None:
    path = Path(path) if path else users_path()
    with _store_lock(path):
        users = load_users(path)
        if username not in users:
            raise ValueError("用户不存在")
        if len(str(password or "")) < 8:
            raise ValueError("密码长度至少为 8")
        users[username]["password"] = hash_password(password)
        users[username]["session_version"] = secrets.token_hex(16)
        save_users(users, path)


def set_role(username: str, role: str, path: Path | None = None) -> None:
    _validate_role(role)
    path = Path(path) if path else users_path()
    with _store_lock(path):
        users = load_users(path)
        if username not in users:
            raise ValueError("用户不存在")
        if users[username].get("role") == "admin" and role != "admin":
            admins = sum(1 for u in users.values() if u.get("role") == "admin")
            if admins <= 1:
                raise ValueError("至少保留一个 admin 用户")
        users[username]["role"] = role
        users[username]["session_version"] = secrets.token_hex(16)
        save_users(users, path)


def delete_user(username: str, path: Path | None = None) -> None:
    path = Path(path) if path else users_path()
    with _store_lock(path):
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
    return [{"username": name, "role": _safe_role(rec),
             "created": rec.get("created", "") if isinstance(rec, dict) else ""}
            for name, rec in sorted(load_users(path).items())]


def authenticate(username: str, password: str, path: Path | None = None) -> dict | None:
    rec = load_users(path).get(str(username or ""))
    if not isinstance(rec, dict) or not verify_password(password, rec.get("password", {})):
        return None
    return {"username": str(username), "role": _safe_role(rec),
            "session_version": session_version(str(username), rec)}


__all__ = ["ROLES", "AuthStoreError", "auth_required", "users_path", "hash_password",
           "verify_password", "load_users", "save_users", "create_user", "set_password",
           "set_role", "delete_user", "list_users", "authenticate", "get_user",
           "session_version"]
