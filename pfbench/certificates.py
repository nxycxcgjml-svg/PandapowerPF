# -*- coding: utf-8 -*-
"""求解器证书与 KKT 残差辅助接口。

从 socp.py 抽离出的公共底层函数，供 SOCP/SDP/MISOCP 与证书导出复用。
"""
from __future__ import annotations

import numpy as np

def _solver_bounds(prob):
    """从求解器统计中提取 (primal, dual, gap) 若可用。"""
    try:
        es = getattr(prob.solver_stats, "extra_stats", None)
        info = es.get("info") if isinstance(es, dict) else None
        if isinstance(info, dict):
            return (info.get("pobj"), info.get("dobj"), info.get("gap"))
    except Exception:
        pass
    return (None, None, None)

def _kkt(prob):
    try:
        from .solver_adapter import unified_kkt_certificate
        return unified_kkt_certificate(prob)
    except Exception:
        return None

def _mip_gap(res):
    for attr_ in ("mip_gap", "gap"):
        try:
            v_ = getattr(res, attr_, None)
            if v_ is not None:
                return float(v_)
        except Exception:
            pass
    return None

def _milp_relaxation_cert(c, rows, lb, ub, xlb, xub, milp_obj):
    """主问题连续松弛（LP）的 KKT 证书与积分间隙。"""
    from scipy.optimize import linprog
    A_eq, b_eq, A_ub, b_ub = [], [], [], []
    for r_, l_, u_ in zip(rows, lb, ub):
        r_ = np.asarray(r_, dtype=float)
        if np.isinf(l_) and np.isinf(u_):
            continue
        if (not np.isinf(l_)) and (not np.isinf(u_)) and abs(float(l_) - float(u_)) < 1e-12:
            A_eq.append(r_); b_eq.append(float(l_))
        else:
            if not np.isinf(u_):
                A_ub.append(r_); b_ub.append(float(u_))
            if not np.isinf(l_):
                A_ub.append(-r_); b_ub.append(float(-l_))
    try:
        res = linprog(np.asarray(c, dtype=float),
                      A_ub=(np.array(A_ub) if A_ub else None),
                      b_ub=(np.array(b_ub) if b_ub else None),
                      A_eq=(np.array(A_eq) if A_eq else None),
                      b_eq=(np.array(b_eq) if b_eq else None),
                      bounds=list(zip(xlb, xub)), method="highs")
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "message": str(exc)[:120]}
    if not res.success:
        return {"available": False, "message": str(res.message)[:120]}
    lp_obj = float(res.fun)
    igap = abs(float(milp_obj) - lp_obj) / max(1.0, abs(float(milp_obj)))
    kkt = None
    try:
        y_eq = np.asarray(res.eqlin.marginals) if A_eq else np.zeros(0)
        y_ub = np.asarray(res.ineqlin.marginals) if A_ub else np.zeros(0)
        stat = np.asarray(c, dtype=float).copy()
        # scipy linprog 的边际采用对偶值的相反符号
        if A_eq:
            stat = stat - np.array(A_eq).T @ y_eq
        if A_ub:
            stat = stat - np.array(A_ub).T @ y_ub
        # 变量界（0/1 或连续界）的对偶边际也计入平稳性
        try:
            if getattr(res, "lower", None) is not None and res.lower.marginals is not None:
                stat = stat - np.asarray(res.lower.marginals, dtype=float)
            if getattr(res, "upper", None) is not None and res.upper.marginals is not None:
                stat = stat - np.asarray(res.upper.marginals, dtype=float)
        except Exception:
            pass
        stat_res = float(np.linalg.norm(stat))
        dual_ok = bool(y_ub.size == 0 or float(np.max(y_ub)) <= 1e-6)
        pri_res = 0.0
        if A_eq:
            pri_res = max(pri_res, float(np.max(np.abs(np.array(A_eq) @ res.x - np.array(b_eq)))))
        if A_ub:
            pri_res = max(pri_res, float(np.max(np.array(A_ub) @ res.x - np.array(b_ub))))
        kkt = {"stationarity": stat_res, "primal_residual": pri_res,
               "cone_residual": 0.0, "cone_count": 0, "dual_ok": dual_ok,
               "ok": bool(stat_res < 1e-3 and dual_ok and pri_res < 1e-4)}
    except Exception:
        kkt = None
    return {"available": True, "lp_obj": lp_obj, "milp_obj": float(milp_obj),
            "integrality_gap": igap, "primal_residual": (kkt.get("primal_residual") if kkt else None),
            "cone_residual": 0.0, "kkt": kkt,
            "ok": bool(kkt and kkt.get("ok"))}


def kkt_certificate(prob) -> dict:
    """公共接口：统一 KKT 证书。"""
    return _kkt(prob) or {"available": False}


def milp_relaxation_certificate(c, rows, lb, ub, xlb, xub, milp_obj) -> dict:
    """公共接口：MILP 主问题连续松弛证书。"""
    return _milp_relaxation_cert(c, rows, lb, ub, xlb, xub, milp_obj)


def reconstruct_dual_check(prob, tol_rel_gap: float = 1e-4, tol_res_pri: float = 1e-3,
                           tol_res_dual: float = 0.1) -> dict:
    """对偶重建（委托 solver_adapter，支持 CLARABEL/SCS 并自动降级）。"""
    try:
        from .solver_adapter import reconstruct_dual
        return reconstruct_dual(prob, tol_rel_gap=tol_rel_gap, tol_res_pri=tol_res_pri,
                                tol_res_dual=tol_res_dual)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc)[:120]}


def sdp_dual_certificate(prob) -> dict:
    """提取 SDP 求解证书：原/对偶目标、间隙、残差与对偶可行性判定。"""
    pv_, dv_, gv_ = _solver_bounds(prob)
    cert = {"primal": pv_, "dual": dv_, "gap": gv_, "certified": False}
    es = getattr(prob.solver_stats, "extra_stats", None)
    info = es.get("info") if isinstance(es, dict) else None
    if isinstance(info, dict):
        rp = info.get("res_pri"); rd = info.get("res_dual")
        cert["res_pri"] = rp; cert["res_dual"] = rd
    try:
        n_dual = sum(1 for c in prob.constraints if getattr(c, "dual_value", None) is not None)
        cert["dual_constraints"] = n_dual
    except Exception:
        cert["dual_constraints"] = None
    cert["explicit"] = reconstruct_dual_check(prob)
    ex = cert["explicit"]
    if ex.get("ok") or ex.get("recon_pobj") is not None:
        cert["primal"] = ex.get("recon_pobj", cert.get("primal"))
        cert["dual"] = ex.get("recon_dobj", cert.get("dual"))
        cert["rel_gap"] = ex.get("rel_gap", cert.get("rel_gap"))
        cert["res_pri"] = ex.get("recon_pri", cert.get("res_pri"))
        cert["res_dual"] = ex.get("recon_dual", cert.get("res_dual"))
        cert["solver"] = ex.get("solver")
        cert["certified"] = bool(ex.get("ok"))
    cert["status"] = prob.status
    try:
        cert["kkt"] = _kkt(prob)
        if cert.get("kkt") is not None:
            cert["gap_ok"] = bool(cert["kkt"].get("ok"))
            cert["full_kkt"] = cert["kkt"].get("full_kkt")
            if cert.get("gap") is None:
                cert["gap"] = cert["kkt"].get("rel_gap")
    except Exception:
        pass
    return cert


def export_dual_certificate(prob, out_path: str, cert: dict | None = None,
                            stats: dict | None = None) -> dict:
    """导出对偶证书：目标/残差 + 各约束对偶变量，写入 JSON。"""
    import json, datetime
    cert = cert or sdp_dual_certificate(prob)
    cons = []
    try:
        for i, c in enumerate(prob.constraints):
            dv = getattr(c, "dual_value", None)
            if dv is None:
                continue
            try:
                arr_ = np.asarray(dv)
                if np.iscomplexobj(arr_):
                    arr_ = np.real(arr_)
                arr = arr_.astype(float).ravel().tolist()
            except Exception:
                arr = []
            cons.append({"index": i, "type": type(c).__name__, "dual": arr})
    except Exception:
        cons = []
    data = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
            "certificate": cert, "stats": stats or {},
            "dual_constraints": cons}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    data["path"] = out_path
    return data


def verify_certificate_file(path: str, tol_rel_gap: float = 1e-4,
                            tol_res_pri: float = 1e-3,
                            tol_res_dual: float = 0.1) -> dict:
    """独立复核证书文件：重算相对间隙并检查残差阈值。"""
    import json
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    cert = data.get("certificate", {})
    pv = cert.get("primal"); dv = cert.get("dual")
    rp = cert.get("res_pri"); rd = cert.get("res_dual")
    rel_gap = None
    if pv is not None and dv is not None:
        rel_gap = abs(float(pv) - float(dv)) / max(1.0, abs(float(pv)))
    checks = {
        "rel_gap": bool(rel_gap is not None and rel_gap < tol_rel_gap),
        "res_pri": bool(rp is not None and abs(float(rp)) < tol_res_pri),
        "res_dual": bool(rd is not None and abs(float(rd)) < tol_res_dual),
        "dual_constraints": bool(data.get("dual_constraints")),
    }
    return {"ok": all(checks.values()), "checks": checks, "rel_gap": rel_gap,
            "primal": pv, "dual": dv, "res_pri": rp, "res_dual": rd,
            "dual_constraints": len(data.get("dual_constraints", []))}


__all__ = ["_solver_bounds", "_kkt", "_mip_gap", "_milp_relaxation_cert",
           "kkt_certificate", "milp_relaxation_certificate",
           "reconstruct_dual_check", "sdp_dual_certificate",
           "export_dual_certificate", "verify_certificate_file"]
