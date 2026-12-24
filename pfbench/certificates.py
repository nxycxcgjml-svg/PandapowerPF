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


__all__ = ["_solver_bounds", "_kkt", "_mip_gap", "_milp_relaxation_cert",
           "kkt_certificate", "milp_relaxation_certificate"]
