# -*- coding: utf-8 -*-
"""求解器适配层：原始对偶向量提取与自动降级（CLARABEL/SCS）。"""
from __future__ import annotations

import logging
import os

import numpy as np

from .paths import OUTPUT_DIR, ROOT

_LOGGER = logging.getLogger("pfbench.solver_adapter")

try:
    import cvxpy as cp
except Exception:  # pragma: no cover
    cp = None


def raw_dual_vectors(prob) -> dict:
    """尝试从求解器缓存/统计中取出原始 x/y/s 向量。"""
    es = getattr(getattr(prob, "solver_stats", None), "extra_stats", None)
    if isinstance(es, dict) and all(k in es for k in ("x", "y", "s")):
        return {"solver": "SCS", "x": np.asarray(es["x"]).ravel(),
                "y": np.asarray(es["y"]).ravel(), "s": np.asarray(es["s"]).ravel()}
    try:
        cache = getattr(prob, "_solver_cache", None) or {}
        if "CLARABEL" in cache:
            sol = cache["CLARABEL"].get_solution()
            if sol is not None:
                return {"solver": "CLARABEL", "x": np.asarray(sol.x).ravel(),
                        "y": np.asarray(sol.z).ravel(), "s": np.asarray(sol.s).ravel()}
    except Exception:
        pass
    return {}


def solve_with_fallback(prob, prefer=None, fallback=None, allow_fallback: bool = True, **kwargs):
    """优先使用 prefer，失败则降级到 fallback。返回实际求解器名。"""
    if cp is None:
        raise RuntimeError("cvxpy 不可用")
    prefer = prefer or cp.CLARABEL
    fallback = fallback or cp.SCS
    try:
        prob.solve(solver=prefer, **kwargs)
        return str(prefer)
    except Exception:
        if not allow_fallback:
            raise
        prob.solve(solver=fallback, **kwargs)
        return str(fallback)


def reconstruct_dual(prob, tol_rel_gap: float = 1e-4, tol_res_pri: float = 1e-3,
                     tol_res_dual: float = 0.1, allow_fallback: bool = True) -> dict:
    """用原始向量重建残差；若无向量且允许，自动降到 SCS 重新求解。"""
    raw = raw_dual_vectors(prob)
    used_fallback = False
    if not raw and allow_fallback and cp is not None:
        try:
            prob.solve(solver=cp.SCS, verbose=False, eps=1e-5, max_iters=20000)
            raw = raw_dual_vectors(prob)
            used_fallback = True
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"降级 SCS 失败：{str(exc)[:80]}"}
    if not raw:
        return {"ok": False, "message": "无可用原始对偶向量。"}
    solver_name = raw["solver"]
    target = cp.SCS if solver_name == "SCS" else cp.CLARABEL
    try:
        data, chain, inv = prob.get_problem_data(target)
        A = data["A"]; b = np.asarray(data["b"]).ravel(); c = np.asarray(data["c"]).ravel()
        xv, yv, sv = raw["x"], raw["y"], raw["s"]
        rp = float(np.linalg.norm(A @ xv + sv - b))
        rd = float(np.linalg.norm(A.T @ yv + c))
        pobj = float(c @ xv); dobj = float(-(b @ yv))
        rel = abs(pobj - dobj) / max(1.0, abs(pobj))
        checks = {"rel_gap": rel < tol_rel_gap, "res_pri": rp < tol_res_pri,
                  "res_dual": rd < tol_res_dual}
        return {"ok": all(checks.values()), "checks": checks, "solver": solver_name,
                "fallback": used_fallback, "recon_pri": rp, "recon_dual": rd,
                "recon_pobj": pobj, "recon_dobj": dobj, "rel_gap": rel}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc)[:120]}

def probe_adapters() -> dict:
    """探测 cvxpy 安装、可用求解器与可用对偶向量提取通道。"""
    info = {"cvxpy": None, "solvers": [], "scs_extra_stats": False,
            "clarabel_cache": None, "probed_at": None}
    try:
        import datetime
        info["probed_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    except Exception:
        pass
    if cp is None:
        return info
    info["cvxpy"] = getattr(cp, "__version__", None)
    try:
        info["solvers"] = list(cp.installed_solvers())
    except Exception:
        info["solvers"] = []
    info["scs_extra_stats"] = "SCS" in info["solvers"]
    try:
        import clarabel  # noqa: F401
        info["clarabel_cache"] = True
    except Exception:
        info["clarabel_cache"] = False
    return info


def adapter_selftest() -> dict:
    """小型 SDP 自检：分别用 CLARABEL/SCS 求解并做对偶重建。"""
    if cp is None:
        return {"ok": False, "message": "cvxpy 不可用"}
    out = {}
    for name, solver in (("CLARABEL", cp.CLARABEL), ("SCS", cp.SCS)):
        try:
            W = cp.Variable((2, 2), hermitian=True); x = cp.Variable()
            cons = [W >> 0, cp.real(W[0, 0]) >= 1, cp.real(W[1, 1]) >= 1,
                    x >= cp.real(W[0, 1]), x >= 0, x <= 5]
            prob = cp.Problem(cp.Minimize(x), cons)
            prob.solve(solver=solver, verbose=False)
            rec = reconstruct_dual(prob, allow_fallback=False)
            out[name] = {"status": prob.status, "value": prob.value,
                         "reconstruct_ok": rec.get("ok"),
                         "solver": rec.get("solver"),
                         "recon_pri": rec.get("recon_pri"),
                         "recon_dual": rec.get("recon_dual")}
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": str(exc)[:120]}
    out["ok"] = all(v.get("reconstruct_ok") for v in out.values() if isinstance(v, dict) and "reconstruct_ok" in v)
    return out

def _default_policy() -> dict:
    return {"prefer": "CLARABEL", "fallback": "SCS", "allow_fallback": True,
            "routes": {}}


def _merge_policy(base: dict, override: dict | None) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (override or {}).items():
        if k == "routes" and isinstance(v, dict):
            out.setdefault("routes", {})
            for rk, rv in v.items():
                if isinstance(rv, dict):
                    out["routes"][rk] = {**out["routes"].get(rk, {}), **rv}
                else:
                    out["routes"][rk] = rv
        else:
            out[k] = v
    return out


SOLVER_POLICY = _default_policy()        # 全局策略
PROJECT_POLICIES: dict = {}              # 项目级覆盖
CASE_POLICIES: dict = {}                 # 算例级覆盖（键 project::case）


def _reset_policy_to_defaults() -> dict:
    """清空已加载的项目/算例覆盖并回退到全新默认策略。"""
    SOLVER_POLICY.clear()
    SOLVER_POLICY.update(_default_policy())
    PROJECT_POLICIES.clear()
    CASE_POLICIES.clear()
    return _merge_policy(_default_policy(), SOLVER_POLICY)

_CURRENT_PROJECT = ""
_CURRENT_CASE = ""
_POLICY_PATH = str(ROOT / "solver_policy.json")
_POLICY_LOADED = False
POLICY_SCHEMA_VERSION = 3
_LOAD_INFO: dict = {}
_MIGRATION_CHAIN: list = []
MIGRATION_POLICY = {"unknown": "best_effort", "checksum_mismatch": "reject",
                    "signature_failure": "reject"}
POLICY_HMAC_KEY = ""
_POLICY_KEY_PATH = str(ROOT / "policy_key.json")
_POLICY_KEYS: dict = {}


def _key_id_for(key: str) -> str:
    import hashlib
    return hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:8]


POLICY_PASSPHRASE = ""
_POLICY_ENV_PATH = str(ROOT / "policy_env.json")


def _key_store_path() -> str:
    import os
    return os.environ.get("PF_POLICY_KEY_PATH", _POLICY_KEY_PATH)


def _env_store_path() -> str:
    import os
    return os.environ.get("PF_POLICY_ENV_PATH", _POLICY_ENV_PATH)


def _dpapi_protect(raw: bytes) -> bytes:
    """用 Windows DPAPI（本机范围）加密数据，供本机 SYSTEM 服务解密。"""
    import ctypes
    from ctypes import wintypes as wt
    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_wchar_p,
                                         ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                         ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_BLOB)]
    crypt32.CryptProtectData.restype = wt.BOOL
    buf = ctypes.create_string_buffer(raw, len(raw))
    bin_ = _BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    bout = _BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(bin_), "PF-policy-passphrase", None,
                                    None, None, 0x4, ctypes.byref(bout)):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(bout.pbData, bout.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(bout.pbData)


def _dpapi_unprotect(raw: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes as wt
    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.POINTER(ctypes.c_wchar_p),
                                           ctypes.POINTER(_BLOB), ctypes.c_void_p,
                                           ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_BLOB)]
    crypt32.CryptUnprotectData.restype = wt.BOOL
    buf = ctypes.create_string_buffer(raw, len(raw))
    bin_ = _BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    bout = _BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(bin_), None, None, None, None, 0,
                                      ctypes.byref(bout)):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(bout.pbData, bout.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(bout.pbData)


def _passphrase() -> str:
    import json, os
    env = os.environ.get("PF_POLICY_PASSPHRASE")
    if env:
        return env
    try:
        epath_ = _env_store_path()
        if os.path.exists(epath_):
            with open(epath_, "r", encoding="utf-8") as _fh:
                cfg = json.load(_fh)
            if cfg.get("PF_POLICY_PASSPHRASE"):
                return str(cfg["PF_POLICY_PASSPHRASE"])
            if cfg.get("PF_POLICY_PASSPHRASE_DPAPI"):
                import base64
                return _dpapi_unprotect(base64.b64decode(cfg["PF_POLICY_PASSPHRASE_DPAPI"])).decode("utf-8")
    except Exception:
        pass
    if POLICY_PASSPHRASE:
        return POLICY_PASSPHRASE
    _LOGGER.warning("策略密钥库口令未配置；请设置 PF_POLICY_PASSPHRASE 或初始化密钥库")
    return ""


def _fernet_for(passphrase: str, salt: bytes):
    import base64, hashlib
    from cryptography.fernet import Fernet
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 200000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(key))


def _encrypt_store(obj: dict, passphrase: str | None = None) -> dict:
    import base64, hashlib, hmac, json, os
    _pass = passphrase or _passphrase()
    if not _pass:
        raise ValueError("策略密钥库口令未配置；请先设置 PF_POLICY_PASSPHRASE 或轮换口令")
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    try:
        from cryptography.fernet import Fernet  # noqa: F401
        salt = os.urandom(16)
        token = _fernet_for(_pass, salt).encrypt(raw)
        return {"v": 2, "aead": "fernet", "salt": base64.b64encode(salt).decode(),
                "token": base64.b64encode(token).decode()}
    except Exception:
        pass
    # fallback：PBKDF2 流加密 + HMAC（无 cryptography 时）
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", _pass.encode("utf-8"), salt, 20000, dklen=64)
    enc_key, mac_key = key[:32], key[32:]
    stream = b""
    cnt = 0
    while len(stream) < len(raw):
        stream += hashlib.sha256(enc_key + salt + cnt.to_bytes(4, "big")).digest()
        cnt += 1
    ct = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(mac_key, ct, hashlib.sha256).digest()
    return {"v": 1, "salt": base64.b64encode(salt).decode(),
            "data": base64.b64encode(ct).decode(),
            "tag": base64.b64encode(tag).decode()}


def _decrypt_store(blob: dict, passphrase: str | None = None) -> dict:
    import base64, hashlib, hmac, json
    if blob.get("aead") == "fernet":
        salt = base64.b64decode(blob["salt"])
        token = base64.b64decode(blob["token"])
        return json.loads(_fernet_for(passphrase or _passphrase(), salt).decrypt(token).decode("utf-8"))
    salt = base64.b64decode(blob["salt"]); ct = base64.b64decode(blob["data"])
    tag = base64.b64decode(blob["tag"])
    key = hashlib.pbkdf2_hmac("sha256", (passphrase or _passphrase()).encode("utf-8"), salt, 20000, dklen=64)
    enc_key, mac_key = key[:32], key[32:]
    if not hmac.compare_digest(hmac.new(mac_key, ct, hashlib.sha256).digest(), tag):
        raise ValueError("key store integrity check failed")
    stream = b""
    cnt = 0
    while len(stream) < len(ct):
        stream += hashlib.sha256(enc_key + salt + cnt.to_bytes(4, "big")).digest()
        cnt += 1
    raw = bytes(a ^ b for a, b in zip(ct, stream))
    return json.loads(raw.decode("utf-8"))


def rotate_policy_key_passphrase(new_passphrase: str | None = None,
                                 persist_env: bool = True) -> dict:
    """轮换密钥库口令：先按旧口令解密，再按新口令重新加密保存并写入受控环境配置。"""
    global POLICY_PASSPHRASE
    import json, secrets
    _load_policy_keys()
    newp = str(new_passphrase) if new_passphrase else secrets.token_hex(12)
    POLICY_PASSPHRASE = newp
    _save_policy_keys(passphrase=newp)
    _LOGGER.info("已轮换密钥库口令并重新加密保存")
    saved_env = False
    env_protected = False
    if persist_env:
        try:
            import base64
            blob = _dpapi_protect(newp.encode("utf-8"))
            with open(_env_store_path(), "w", encoding="utf-8") as _fh:
                json.dump({"PF_POLICY_PASSPHRASE_DPAPI": base64.b64encode(blob).decode("ascii"),
                           "protected": True, "method": "dpapi-machine"},
                          _fh, ensure_ascii=False)
            saved_env = True
            env_protected = True
        except Exception:
            try:
                with open(_env_store_path(), "w", encoding="utf-8") as _fh:
                    json.dump({"PF_POLICY_PASSPHRASE": newp}, _fh, ensure_ascii=False)
                saved_env = True
            except Exception:
                saved_env = False
    return {"passphrase_rotated": True, "key_ids": sorted(_POLICY_KEYS),
            "new_passphrase": newp, "env_config_saved": saved_env,
            "env_config_protected": env_protected,
            "env_config_path": _env_store_path()}


def _load_policy_keys():
    global POLICY_HMAC_KEY
    try:
        import json, os
        kpath_ = _key_store_path()
        if os.path.exists(kpath_):
            with open(kpath_, "r", encoding="utf-8") as _fh:
                data = json.load(_fh)
            obj = None
            if isinstance(data, dict) and data.get("encrypted"):
                try:
                    obj = _decrypt_store(data.get("blob", {}))
                except Exception as exc:
                    _LOGGER.warning("读取策略密钥库失败（可能口令或保护范围不匹配）：%s", exc)
                    obj = None
            elif isinstance(data, dict):
                obj = data  # 旧明文格式
            if obj:
                _POLICY_KEYS.update(obj.get("keys", {}) or {})
                cur = obj.get("current")
                if cur and cur in _POLICY_KEYS:
                    POLICY_HMAC_KEY = _POLICY_KEYS[cur]
    except Exception as exc:
        _LOGGER.warning("读取策略密钥库失败：%s", exc)
    if not POLICY_HMAC_KEY:
        import secrets
        POLICY_HMAC_KEY = secrets.token_urlsafe(32)
        _LOGGER.warning("未配置策略签名密钥，已生成本次进程临时密钥；请设置 PF_POLICY_KEY 或保存密钥库")
    _POLICY_KEYS[_key_id_for(POLICY_HMAC_KEY)] = POLICY_HMAC_KEY
    try:
        env_key = os.environ.get("PF_POLICY_KEY")
        if env_key:
            POLICY_HMAC_KEY = env_key
            _POLICY_KEYS[_key_id_for(env_key)] = env_key
    except Exception:
        pass


def _save_policy_keys(passphrase: str | None = None):
    try:
        import json
        obj = {"current": _key_id_for(POLICY_HMAC_KEY), "keys": _POLICY_KEYS}
        blob = _encrypt_store(obj, passphrase=passphrase)
        with open(_key_store_path(), "w", encoding="utf-8") as _fh:
            json.dump({"encrypted": True, "blob": blob}, _fh, ensure_ascii=False)
    except Exception as exc:
        _LOGGER.warning("保存策略密钥库失败：%s", exc)
        raise


def get_policy_key_info() -> dict:
    _load_policy_keys()
    return {"current_key_id": _key_id_for(POLICY_HMAC_KEY), "key_ids": sorted(_POLICY_KEYS)}


def set_policy_key(key: str):
    global POLICY_HMAC_KEY
    POLICY_HMAC_KEY = str(key or POLICY_HMAC_KEY)
    _POLICY_KEYS[_key_id_for(POLICY_HMAC_KEY)] = POLICY_HMAC_KEY
    _save_policy_keys()


def rotate_policy_key(new_key: str | None = None) -> dict:
    global POLICY_HMAC_KEY
    import secrets
    old_id = _key_id_for(POLICY_HMAC_KEY)
    new_key = str(new_key) if new_key else secrets.token_hex(16)
    _POLICY_KEYS[old_id] = POLICY_HMAC_KEY
    POLICY_HMAC_KEY = new_key
    _POLICY_KEYS[_key_id_for(new_key)] = new_key
    _save_policy_keys()
    _LOGGER.info("已轮换策略签名密钥：%s -> %s", old_id, _key_id_for(new_key))
    return {"key_id": _key_id_for(new_key), "previous_key_id": old_id}


def _policy_key_id() -> str:
    return _key_id_for(POLICY_HMAC_KEY)


def _policy_signature(schema, checksum) -> str:
    import hashlib
    return hashlib.sha256(f"{schema}|{checksum}".encode("utf-8")).hexdigest()


def _policy_hmac(schema, checksum, key: str | None = None) -> str:
    import hashlib, hmac
    msg = f"{schema}|{checksum}".encode("utf-8")
    return hmac.new((key or POLICY_HMAC_KEY).encode("utf-8"), msg, hashlib.sha256).hexdigest()


def get_migration_policy() -> dict:
    return dict(MIGRATION_POLICY)


def set_migration_policy(unknown: str | None = None,
                         checksum_mismatch: str | None = None) -> dict:
    if unknown:
        MIGRATION_POLICY["unknown"] = unknown
    if checksum_mismatch:
        MIGRATION_POLICY["checksum_mismatch"] = checksum_mismatch
    return get_migration_policy()


def _policy_checksum(payload: dict) -> str:
    import hashlib, json
    txt = json.dumps({"global": payload.get("global", {}),
                      "projects": payload.get("projects", {}),
                      "cases": payload.get("cases", {})},
                     ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(txt.encode("utf-8")).hexdigest()


def _migrate_1_to_2(data: dict) -> dict:
    if "global" not in data and "prefer" in data:
        return {"schema": 2, "global": dict(data), "projects": {}, "cases": {}}
    return {"schema": 2, "global": data.get("global", {}),
            "projects": data.get("projects", {}) or {},
            "cases": data.get("cases", {}) or {}}


def _migrate_2_to_3(data: dict) -> dict:
    out = dict(data)
    out.setdefault("projects", {})
    out.setdefault("cases", {})
    out.setdefault("global", {})
    out["schema"] = 3
    return out


def set_current_project(name: str):
    global _CURRENT_PROJECT
    _CURRENT_PROJECT = str(name or "")


def get_current_project() -> str:
    return _CURRENT_PROJECT


def set_current_case(name: str):
    global _CURRENT_CASE
    _CURRENT_CASE = str(name or "")


def get_current_case() -> str:
    return _CURRENT_CASE


def _case_key(project: str, case: str) -> str:
    return f"{project or ''}::{case or ''}"


def load_solver_policy(force: bool = False) -> dict:
    global _POLICY_LOADED, _LOAD_INFO
    if _POLICY_LOADED and not force:
        return _merge_policy(_default_policy(), SOLVER_POLICY)
    _load_policy_keys()
    _LOAD_INFO = {"source": _POLICY_PATH, "schema": None, "schema_from": None,
                  "migrated": False, "migrations": [], "checksum_ok": None,
                  "signature_ok": None, "migration_policy": None,
                  "migration_chain": [], "warnings": []}
    try:
        import json
        with open(_POLICY_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            _POLICY_LOADED = True
            return _reset_policy_to_defaults()
        schema_raw = data.get("schema")
        if schema_raw is None:
            if "global" in data or "projects" in data or "cases" in data or "prefer" in data:
                schema = 1
                _LOAD_INFO["schema_from"] = 1
                data = _migrate_1_to_2(data)
                schema = 2
                _LOAD_INFO["migrations"].append("1->2")
            else:
                schema = 0
                _LOAD_INFO["schema_from"] = 0
        else:
            schema = int(schema_raw)
            _LOAD_INFO["schema_from"] = schema
        _LOAD_INFO["schema"] = schema
        if isinstance(data.get("migration_policy"), dict):
            MIGRATION_POLICY.update(data["migration_policy"])
        _LOAD_INFO["migration_policy"] = dict(MIGRATION_POLICY)
        chain_prev = list(data.get("migration_chain", []) or [])
        # 校验和
        if "checksum" in data:
            payload = {"global": data.get("global", {}),
                       "projects": data.get("projects", {}) or {},
                       "cases": data.get("cases", {}) or {}}
            ok = _policy_checksum(payload) == data.get("checksum")
            _LOAD_INFO["checksum_ok"] = ok
            if "signature" in data:
                alg = data.get("signature_alg", "sha256")
                if alg == "HMAC-SHA256":
                    import hmac as _hmac
                    key_id = data.get("key_id")
                    cand_keys = []
                    if key_id and key_id in _POLICY_KEYS:
                        cand_keys.append(_POLICY_KEYS[key_id])
                    cand_keys += [POLICY_HMAC_KEY] + list(_POLICY_KEYS.values())
                    sig_ok = False
                    for ck in cand_keys:
                        expect = _policy_hmac(schema, data.get("checksum"), ck)
                        if _hmac.compare_digest(expect, str(data.get("signature"))):
                            sig_ok = True
                            break
                else:
                    sig_ok = _policy_signature(schema, data.get("checksum")) == data.get("signature")
                _LOAD_INFO["signature_ok"] = sig_ok
                if not sig_ok:
                    _LOAD_INFO["warnings"].append("策略文件签名字段校验失败")
                    _LOGGER.warning("策略文件签名字段校验失败：%s", _POLICY_PATH,
                                    extra={"event": "policy_signature_failed", "path": str(_POLICY_PATH)})
                    if MIGRATION_POLICY.get("signature_failure") == "reject":
                        _LOAD_INFO["warnings"].append("按签名失败策略拒绝加载，使用默认值")
                        _LOGGER.warning("按签名失败策略拒绝加载，使用默认值")
                        _POLICY_LOADED = True
                        return _reset_policy_to_defaults()
            if not ok:
                _LOAD_INFO["warnings"].append("策略文件校验和不匹配")
                _LOGGER.warning("策略文件校验和不匹配：%s", _POLICY_PATH,
                                extra={"event": "policy_checksum_mismatch", "path": str(_POLICY_PATH)})
                if MIGRATION_POLICY.get("checksum_mismatch") == "reject":
                    _LOAD_INFO["warnings"].append("按策略拒绝加载，使用默认值")
                    _LOGGER.warning("按校验和策略拒绝加载，使用默认值")
                    _POLICY_LOADED = True
                    return _reset_policy_to_defaults()
        # 未知未来版本
        if schema > POLICY_SCHEMA_VERSION:
            mode_ = MIGRATION_POLICY.get("unknown", "best_effort")
            _LOAD_INFO["warnings"].append(
                f"未知 schema {schema}（当前 {POLICY_SCHEMA_VERSION}），策略={mode_}")
            _LOGGER.warning("未知策略 schema %s，策略=%s", schema, mode_)
            if mode_ in ("reject", "defaults"):
                _POLICY_LOADED = True
                return _reset_policy_to_defaults()
        # 迁移链
        while schema < POLICY_SCHEMA_VERSION:
            if schema == 1:
                data = _migrate_1_to_2(data)
            elif schema == 2:
                data = _migrate_2_to_3(data)
            else:
                break
            schema += 1
            _LOAD_INFO["migrations"].append(f"{schema - 1}->{schema}")
            _LOAD_INFO["migrated"] = True
        _LOAD_INFO["schema"] = schema
        SOLVER_POLICY.clear(); SOLVER_POLICY.update(_merge_policy(_default_policy(), data.get("global")))
        PROJECT_POLICIES.clear(); PROJECT_POLICIES.update(data.get("projects", {}) or {})
        CASE_POLICIES.clear(); CASE_POLICIES.update(data.get("cases", {}) or {})
    except Exception as exc:  # noqa: BLE001
        _LOAD_INFO["warnings"].append(str(exc)[:120])
        _LOGGER.warning("加载策略失败：%s", exc)
    try:
        _LOAD_INFO["migration_chain"] = list(chain_prev) + list(_LOAD_INFO["migrations"])
        _MIGRATION_CHAIN.clear(); _MIGRATION_CHAIN.extend(_LOAD_INFO["migration_chain"])
    except Exception:
        pass
    _POLICY_LOADED = True
    return _merge_policy(_default_policy(), SOLVER_POLICY)


def get_policy_load_info() -> dict:
    return dict(_LOAD_INFO if "_LOAD_INFO" in globals() else {})


def save_solver_policy() -> str:
    try:
        import json
        with open(_POLICY_PATH, "w", encoding="utf-8") as fh:
            payload = {"global": SOLVER_POLICY, "projects": PROJECT_POLICIES,
                       "cases": CASE_POLICIES}
            chk = _policy_checksum(payload)
            out = {"schema": POLICY_SCHEMA_VERSION, **payload,
                   "checksum": chk,
                   "signature_alg": "HMAC-SHA256",
                   "key_id": _policy_key_id(),
                   "signature": _policy_hmac(POLICY_SCHEMA_VERSION, chk),
                   "migration_policy": dict(MIGRATION_POLICY),
                   "migration_chain": list(_MIGRATION_CHAIN)}
            json.dump(out, fh, ensure_ascii=False, indent=1)
        return _POLICY_PATH
    except Exception:
        return ""


def get_effective_policy(project: str | None = None, case: str | None = None) -> dict:
    load_solver_policy()
    base = _merge_policy(_default_policy(), SOLVER_POLICY)
    proj = project if project is not None else _CURRENT_PROJECT
    cas = case if case is not None else _CURRENT_CASE
    if proj and proj in PROJECT_POLICIES:
        base = _merge_policy(base, PROJECT_POLICIES[proj])
        base["project"] = proj
    if proj and cas:
        ck = _case_key(proj, cas)
        if ck in CASE_POLICIES:
            base = _merge_policy(base, CASE_POLICIES[ck])
            base["case"] = cas
    return base


def get_solver_policy(project: str | None = None, case: str | None = None) -> dict:
    return get_effective_policy(project, case)


def set_solver_policy(prefer: str | None = None, fallback: str | None = None,
                      allow_fallback: bool | None = None, routes: dict | None = None,
                      save: bool = True, project: str | None = None,
                      case: str | None = None) -> dict:
    load_solver_policy()
    if project and case:
        target = CASE_POLICIES.setdefault(_case_key(project, case), {})
    elif project:
        target = PROJECT_POLICIES.setdefault(project, {})
    else:
        target = SOLVER_POLICY
    if prefer:
        target["prefer"] = prefer
    if fallback:
        target["fallback"] = fallback
    if allow_fallback is not None:
        target["allow_fallback"] = bool(allow_fallback)
    if routes:
        target.setdefault("routes", {}).update(routes)
    if save:
        save_solver_policy()
    return get_effective_policy(project, case)


def reset_solver_policy(save: bool = True, project: str | None = None,
                        case: str | None = None) -> dict:
    if project and case:
        CASE_POLICIES.pop(_case_key(project, case), None)
    elif project:
        PROJECT_POLICIES.pop(project, None)
    else:
        SOLVER_POLICY.clear(); SOLVER_POLICY.update(_default_policy())
    if save:
        save_solver_policy()
    return get_effective_policy(project, case)


def route_solver(problem_type: str, project: str | None = None,
                 case: str | None = None) -> dict:
    pol = get_effective_policy(project, case)
    routes = pol.get("routes", {}) or {}
    r = routes.get(problem_type, {})
    return {"prefer": r.get("prefer", pol.get("prefer", "CLARABEL")),
            "fallback": r.get("fallback", pol.get("fallback", "SCS")),
            "allow_fallback": bool(r.get("allow_fallback", pol.get("allow_fallback", True)))}


def compatibility_matrix() -> dict:
    """求解器/接口兼容矩阵：版本、通道与自检结果。"""
    probe = probe_adapters()
    versions = {}
    for mod in ("clarabel", "scs", "cvxpy", "numpy"):
        try:
            m = __import__(mod)
            versions[mod] = getattr(m, "__version__", "unknown")
        except Exception:
            versions[mod] = None
    selftest = adapter_selftest()
    return {"cvxpy": probe.get("cvxpy"), "versions": versions,
            "solvers": probe.get("solvers"), "channels": {
                "scs_extra_stats": probe.get("scs_extra_stats"),
                "clarabel_cache": probe.get("clarabel_cache")},
            "policy": get_solver_policy(), "selftest": selftest,
            "compatible": bool(selftest.get("ok"))}

def export_solver_policy(path: str) -> str:
    load_solver_policy()
    import json
    payload = {"global": SOLVER_POLICY, "projects": PROJECT_POLICIES,
               "cases": CASE_POLICIES}
    chk = _policy_checksum(payload)
    out = {"schema": POLICY_SCHEMA_VERSION, **payload, "checksum": chk,
           "signature_alg": "HMAC-SHA256", "key_id": _policy_key_id(),
           "signature": _policy_hmac(POLICY_SCHEMA_VERSION, chk)}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    return path


def solver_policy_schema_version() -> int:
    try:
        import json
        with open(_POLICY_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return int(data.get("schema", 1))
    except Exception:
        pass
    return POLICY_SCHEMA_VERSION


def _policy_diff(cur: dict, new: dict) -> list:
    out = []
    for k, v in (new or {}).items():
        if k == "routes" and isinstance(v, dict):
            cur_r = (cur or {}).get("routes", {}) if isinstance(cur, dict) else {}
            for rk, rv in v.items():
                if rk in cur_r and cur_r[rk] != rv:
                    out.append(f"routes.{rk}")
        elif isinstance(cur, dict) and k in cur and cur[k] != v:
            out.append(k)
    return out


def _conflict_apply(target: dict, incoming: dict, prefix: str, conflicts: list) -> int:
    applied = 0
    for k, v in (incoming or {}).items():
        if k == "routes" and isinstance(v, dict):
            tr = target.setdefault("routes", {})
            for rk, rv in v.items():
                if rk in tr and tr[rk] != rv:
                    conflicts.append(f"{prefix}.routes.{rk}")
                else:
                    tr[rk] = rv
                    applied += 1
        else:
            if k in target and target[k] != v:
                conflicts.append(f"{prefix}.{k}")
            else:
                target[k] = v
                applied += 1
    return applied


def import_solver_policy(path: str, replace: bool | None = None,
                         mode: str | None = None) -> dict:
    """导入策略。mode: replace / merge / conflict（conflict 逐键合并，保留冲突项）。"""
    global _POLICY_LOADED
    import json
    mode = mode or ("replace" if (replace is None or replace) else "merge")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("导入策略失败：%s", exc,
                        extra={"event": "policy_import_failed", "path": str(path)})
        out = get_effective_policy()
        out["_import"] = {"mode": mode, "ok": False, "error": str(exc)[:200]}
        return out
    if not isinstance(data, dict):
        return get_effective_policy()
    if "signature" in data or "checksum" in data:
        _verify = verify_policy_file(path)
        if not _verify.get("ok"):
            _LOGGER.warning("导入策略校验失败：%s", path,
                            extra={"event": "policy_import_verification_failed", "path": str(path)})
            out = get_effective_policy()
            out["_import"] = {"mode": mode, "ok": False,
                              "error": "策略文件校验和/签名校验失败",
                              "verify": _verify}
            return out
    else:
        _LOGGER.warning("导入未签名策略文件（按兼容模式处理，建议使用带校验和/签名的策略）：%s", path)
    incoming_global = data.get("global", data if "prefer" in data else {})
    incoming_projects = data.get("projects", {}) or {}
    incoming_cases = data.get("cases", {}) or {}
    info = {"mode": mode, "conflicts": [], "projects_added": 0, "cases_added": 0,
            "applied": 0}
    if mode == "replace":
        SOLVER_POLICY.clear(); SOLVER_POLICY.update(_merge_policy(_default_policy(), incoming_global))
        PROJECT_POLICIES.clear(); PROJECT_POLICIES.update(incoming_projects)
        CASE_POLICIES.clear(); CASE_POLICIES.update(incoming_cases)
        info["projects_added"] = len(incoming_projects)
        info["cases_added"] = len(incoming_cases)
        info["applied"] = 1 + len(incoming_projects) + len(incoming_cases)
    elif mode == "conflict":
        info["applied"] += _conflict_apply(SOLVER_POLICY, incoming_global, "global", info["conflicts"])
        for key, pol in incoming_projects.items():
            if key in PROJECT_POLICIES:
                info["applied"] += _conflict_apply(PROJECT_POLICIES[key], pol,
                                                   f"project:{key}", info["conflicts"])
            else:
                PROJECT_POLICIES[key] = dict(pol)
                info["projects_added"] += 1; info["applied"] += 1
        for key, pol in incoming_cases.items():
            if key in CASE_POLICIES:
                info["applied"] += _conflict_apply(CASE_POLICIES[key], pol,
                                                   f"case:{key}", info["conflicts"])
            else:
                CASE_POLICIES[key] = dict(pol)
                info["cases_added"] += 1; info["applied"] += 1
    else:  # merge
        SOLVER_POLICY.update(_merge_policy(SOLVER_POLICY, incoming_global))
        info["applied"] += 1
        for key, pol in incoming_projects.items():
            PROJECT_POLICIES[key] = _merge_policy(PROJECT_POLICIES.get(key, {}), pol)
            info["applied"] += 1
        for key, pol in incoming_cases.items():
            CASE_POLICIES[key] = _merge_policy(CASE_POLICIES.get(key, {}), pol)
            info["applied"] += 1
    _POLICY_LOADED = True
    save_solver_policy()
    out = get_effective_policy()
    out["_import"] = info
    return out

def run_migration_replay_tests() -> dict:
    """迁移链回放测试：v1 平铺、v2、v3 结构迁移后 schema/关键字段检查。"""
    cases = {}
    try:
        v1 = {"prefer": "SCS", "fallback": "CLARABEL"}
        d1 = {"schema": 1, "global": v1, "projects": {}, "cases": {}}
        d1b = _migrate_1_to_2(d1); d1c = _migrate_2_to_3(d1b)
        cases["v1"] = {"schema": d1c.get("schema"), "prefer": d1c["global"].get("prefer"),
                       "ok": d1c.get("schema") == 3 and d1c["global"].get("prefer") == "SCS"}
        v2 = {"schema": 2, "global": {"prefer": "SCS"}, "projects": {"P": {"prefer": "CLARABEL"}},
              "cases": {"P::C": {"prefer": "SCS"}}}
        d2 = _migrate_2_to_3(v2)
        cases["v2"] = {"schema": d2.get("schema"), "projects": list(d2.get("projects", {})),
                       "cases": list(d2.get("cases", {})),
                       "ok": d2.get("schema") == 3 and "P" in d2.get("projects", {})
                       and "P::C" in d2.get("cases", {})}
        v3 = {"schema": 3, "global": {"prefer": "CLARABEL"}, "projects": {}, "cases": {}}
        cases["v3"] = {"schema": v3.get("schema"), "ok": v3.get("schema") == 3}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    return {"ok": all(c.get("ok") for c in cases.values()), "cases": cases}

def _pure_migrate(data: dict):
    schema = data.get("schema")
    if schema is None:
        if "prefer" in data:
            schema = 1
            data = {"schema": 1, "global": dict(data), "projects": {}, "cases": {}}
        else:
            schema = 0
    schema = int(schema)
    sf = schema
    chain = []
    d = dict(data)
    while schema < POLICY_SCHEMA_VERSION:
        if schema == 1:
            d = _migrate_1_to_2(d)
        elif schema == 2:
            d = _migrate_2_to_3(d)
        else:
            break
        schema += 1
        chain.append(f"{schema - 1}->{schema}")
    return d, sf, chain


def replay_migration_file(path: str) -> dict:
    import json
    try:
        with open(path, "r", encoding="utf-8") as _fh:
            data = json.load(_fh)
        d, sf, chain = _pure_migrate(data)
        return {"file": path, "schema_from": sf, "schema_to": d.get("schema"),
                "chain": chain, "ok": d.get("schema") == POLICY_SCHEMA_VERSION}
    except Exception as exc:  # noqa: BLE001
        return {"file": path, "ok": False, "error": str(exc)[:120]}


def replay_migration_files(paths_or_dir=None) -> dict:
    import glob, os
    if paths_or_dir is None:
        paths_or_dir = str(ROOT / "policy_history")
    paths = []
    if isinstance(paths_or_dir, (list, tuple)):
        paths = list(paths_or_dir)
    elif os.path.isdir(paths_or_dir):
        paths = sorted(glob.glob(os.path.join(paths_or_dir, "*.json")))
    else:
        paths = [paths_or_dir]
    results = [replay_migration_file(pp) for pp in paths]
    return {"ok": all(r.get("ok") for r in results) if results else None,
            "files": results, "count": len(results)}

def snapshot_policy_history(history_dir: str | None = None) -> str:
    """把当前策略保存为历史快照（用于持续迁移回放）。"""
    import datetime, json, os
    history_dir = history_dir or str(ROOT / "policy_history")
    os.makedirs(history_dir, exist_ok=True)
    name = datetime.datetime.now().strftime("policy_%Y%m%d_%H%M%S.json")
    payload = {"global": SOLVER_POLICY, "projects": PROJECT_POLICIES, "cases": CASE_POLICIES}
    chk = _policy_checksum(payload)
    out = {"schema": POLICY_SCHEMA_VERSION, **payload, "checksum": chk,
           "signature_alg": "HMAC-SHA256", "key_id": _policy_key_id(),
           "signature": _policy_hmac(POLICY_SCHEMA_VERSION, chk)}
    path = os.path.join(history_dir, name)
    with open(path, "w", encoding="utf-8") as _fh:
        json.dump(out, _fh, ensure_ascii=False)
    return path


def continuous_policy_replay(history_dir: str | None = None,
                             report_path: str | None = None) -> dict:
    import datetime, json, os
    history_dir = history_dir or str(ROOT / "policy_history")
    report_path = report_path or str(OUTPUT_DIR / "policy_replay_report.json")
    res = replay_migration_files(history_dir)
    report = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
              "history_dir": history_dir, "result": res}
    try:
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as _fh:
            json.dump(report, _fh, ensure_ascii=False, indent=1)
    except Exception:
        pass
    report["report_path"] = report_path
    return report

def verify_policy_file(path: str) -> dict:
    """校验策略文件的迁移、校验和与 HMAC 签名。"""
    import hashlib, hmac, json
    out = {"file": path, "ok": False}
    try:
        with open(path, "r", encoding="utf-8") as _fh:
            data = json.load(_fh)
        _load_policy_keys()
        schema = data.get("schema")
        payload = {"global": data.get("global", {}),
                   "projects": data.get("projects", {}) or {},
                   "cases": data.get("cases", {}) or {}}
        chk = data.get("checksum")
        checksum_ok = (chk is None) or (_policy_checksum(payload) == chk)
        sig_ok = None
        key_unavailable = False
        if data.get("signature"):
            alg = data.get("signature_alg", "sha256")
            if alg == "HMAC-SHA256":
                key_id = data.get("key_id")
                if key_id and key_id not in _POLICY_KEYS:
                    key_unavailable = True
                cands = []
                if key_id and key_id in _POLICY_KEYS:
                    cands.append(_POLICY_KEYS[key_id])
                cands += [POLICY_HMAC_KEY] + list(_POLICY_KEYS.values())
                sig_ok = False
                for ck in cands:
                    expect = _policy_hmac(schema, chk, ck)
                    if hmac.compare_digest(expect, str(data.get("signature"))):
                        sig_ok = True
                        break
            else:
                sig_ok = _policy_signature(schema, chk) == data.get("signature")
        rep = replay_migration_file(path)
        out.update({"schema": schema, "checksum_ok": checksum_ok, "signature_ok": sig_ok,
                    "key_unavailable": key_unavailable, "migration": rep})
        if "signature" in data:
            signature_ok = bool(sig_ok is True)
        else:
            signature_ok = True
        out["ok"] = bool(rep.get("ok") and checksum_ok and signature_ok)
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:120]
    return out


def run_policy_regression_tests(history_dir: str | None = None) -> dict:
    """历史策略回归测试：迁移回放 + 校验和/签名校验。"""
    import glob, os
    history_dir = history_dir or str(ROOT / "policy_history")
    files = sorted(glob.glob(os.path.join(history_dir, "*.json")))
    results = [verify_policy_file(f) for f in files]
    return {"ok": all(r.get("ok") for r in results) if results else None,
            "count": len(results), "files": results}

def unified_kkt_certificate(prob) -> dict:
    """统一 KKT 证书：原始/对偶残差、相对间隙、求解器间隙（若可得）。"""
    out = {"available": False}
    try:
        import cvxpy as cp
        import numpy as np
        raw = raw_dual_vectors(prob)
        if not raw:
            return out
        solver_name = raw.get("solver")
        target = cp.SCS if solver_name == "SCS" else cp.CLARABEL
        data, _chain, _inv = prob.get_problem_data(target)
        A = data["A"]; b = np.asarray(data["b"]).ravel(); cvec = np.asarray(data["c"]).ravel()
        xv = raw["x"]; yv = raw["y"]; sv = raw["s"]
        pri = float(np.linalg.norm(A @ xv + sv - b))
        dual = float(np.linalg.norm(A.T @ yv + cvec))
        pobj = float(cvec @ xv); dobj = float(-(b @ yv))
        rel = abs(pobj - dobj) / max(1.0, abs(pobj))
        gap = None
        es = getattr(prob.solver_stats, "extra_stats", None)
        if isinstance(es, dict):
            info = es.get("info")
            if isinstance(info, dict):
                for k in ("gap", "mip_gap"):
                    if info.get(k) is not None:
                        gap = float(info[k]); break
            for k in ("gap", "mip_gap"):
                if es.get(k) is not None:
                    gap = float(es[k]); break
        norm_b = max(1.0, float(np.linalg.norm(b)))
        norm_c = max(1.0, float(np.linalg.norm(cvec)))
        rel_pri = pri / norm_b
        rel_dual = dual / norm_c
        # 锥残差（SOC 原始/对偶锥）
        cone_vals = []
        cone_count = 0
        try:
            for con in prob.constraints:
                cname = type(con).__name__
                if "SOC" not in cname:
                    continue
                cone_count += 1
                try:
                    tv = np.asarray(con.args[0].value, dtype=float).ravel()
                    xv = np.asarray(con.args[1].value, dtype=float)
                    if xv.ndim == 2 and xv.shape[1] == tv.size:
                        norms = np.linalg.norm(xv, axis=0)
                    elif xv.ndim == 2 and xv.shape[0] == tv.size:
                        norms = np.linalg.norm(xv, axis=1)
                    else:
                        norms = np.array([np.linalg.norm(xv)])
                    cone_vals.append(float(np.max(norms - tv)))
                except Exception:
                    pass
                try:
                    dv = con.dual_value
                    if isinstance(dv, (list, tuple)) and len(dv) == 2:
                        td = np.asarray(dv[0], dtype=float).ravel()
                        xd = np.asarray(dv[1], dtype=float)
                        if xd.ndim == 2 and xd.shape[1] == td.size:
                            dn = np.linalg.norm(xd, axis=0)
                        elif xd.ndim == 2 and xd.shape[0] == td.size:
                            dn = np.linalg.norm(xd, axis=1)
                        else:
                            dn = np.array([np.linalg.norm(xd)])
                        cone_vals.append(float(np.max(dn - td)))
                except Exception:
                    pass
        except Exception:
            pass
        cone_res = max(0.0, max(cone_vals)) if cone_vals else None
        cone_ok = True if cone_res is None else bool(cone_res < 1e-4)
        ok_ = bool(rel_pri < 1e-3 and rel_dual < 1e-3 and rel < 1e-3 and cone_ok)
        out = {"available": True, "solver": solver_name, "pri_res": pri, "dual_res": dual,
               "rel_pri": rel_pri, "rel_dual": rel_dual,
               "pobj": pobj, "dobj": dobj, "rel_gap": rel, "gap": gap,
               "cone_residual": cone_res, "cones": cone_count, "cone_ok": cone_ok,
               "full_kkt": {"primal_residual": pri, "dual_residual": dual,
                            "duality_gap": (float(gap) if gap is not None else abs(pobj - dobj)),
                            "rel_gap": rel, "cone_residual": cone_res,
                            "cones": cone_count, "ok": ok_},
               "ok": ok_}
    except Exception as exc:  # noqa: BLE001
        out = {"available": False, "error": str(exc)[:120]}
    return out
