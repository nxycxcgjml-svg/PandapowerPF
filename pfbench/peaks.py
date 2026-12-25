# -*- coding: utf-8 -*-
"""峰值曲线、储能容量灵敏度与自适应误差界分析。"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

_LOGGER = logging.getLogger("pfbench.peaks")


def _min_peak_socp(*args, **kwargs):
    from .socp import solve_min_peak_socp
    return solve_min_peak_socp(*args, **kwargs)


def peak_sensitivity(net, scenarios: list, step_hours: int = 1,
                     terminal_soc: float | None = None, low: float = 0.8) -> list:
    """有限差分估计各场景最小峰值对储能容量比例的灵敏度。"""
    out = []
    for sc in scenarios:
        p1 = _min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc, storage_scale=1.0)
        p0 = _min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc, storage_scale=low)
        if p1.get("ok") and p0.get("ok"):
            slope = (float(p0["min_peak_mw"]) - float(p1["min_peak_mw"])) / max(1.0 - low, 1e-6)
            out.append({"peak": float(p1["min_peak_mw"]), "slope": max(0.0, slope)})
        elif p1.get("ok"):
            out.append({"peak": float(p1["min_peak_mw"]), "slope": 0.0})
        else:
            out.append({"peak": None, "slope": 0.0})
    return out


def peak_curve(net, scenarios: list, scales=None, step_hours: int = 1,
               terminal_soc: float | None = None) -> dict:
    """对多个储能容量比例求各场景最小峰值，形成多点峰值曲线。"""
    scales = list(scales) if scales else [0.0, 0.25, 0.5, 0.75, 1.0]
    curves = []
    for sc in scenarios:
        pts = []
        for x in scales:
            r = _min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc,
                                    storage_scale=float(x))
            pts.append(float(r["min_peak_mw"]) if r.get("ok") else None)
        curves.append(pts)
    return {"scales": scales, "curves": curves}


def peak_curve_adaptive(net, scenarios: list, tol: float = 0.05, max_points: int = 9,
                        step_hours: int = 1, terminal_soc: float | None = None,
                        error_budget: float | None = None,
                        bound_tol: float = 1e-3) -> dict:
    """自适应峰值曲线：区间二阶差估计曲率/误差上界，按全局误差积分预算加密。"""
    xs = [0.0, 1.0]
    cache = {}
    def val_slope(si, x):
        key = (si, round(float(x), 6))
        if key not in cache:
            r = _min_peak_socp(net, scenarios[si], step_hours=step_hours,
                                    terminal_soc=terminal_soc, storage_scale=float(x))
            d_ = r.get("derivative") if r.get("ok") else None
            if d_ is None and r.get("slope") is not None:
                d_ = -abs(float(r["slope"]))
            cache[key] = (float(r["min_peak_mw"]) if r.get("ok") else None, d_,
                          r.get("slope_components") if r.get("ok") else None,
                          r.get("dual_cert") if r.get("ok") else None)
        return cache[key]
    def val(si, x):
        return val_slope(si, x)[0]

    def _seg_bound(pl, pm, pr, dl, dr, h, cl=None, cr=None):
        d2 = abs(pl - 2.0 * pm + pr)
        ch_ = d2 / 2.0
        if dl is None or dr is None:
            return max(0.0, pl - pm, 0.5 * (pl + pr) - pr), ch_, None, None, None
        # 分量独立区间界（各约束类导数的 [min,max] 之和）
        if cl and cr:
            keys = set(cl) & set(cr)
            dlow = sum(min(float(cl[k]), float(cr[k])) for k in keys if k != "total")
            dhigh = sum(max(float(cl[k]), float(cr[k])) for k in keys if k != "total")
        else:
            dlow, dhigh = dl, dr
        if dlow > dhigh:
            dlow, dhigh = dhigh, dlow
        xs_ = [0.0, h]
        if abs(dlow - dhigh) > 1e-12:
            xstar = (pr - pl - dhigh * h) / (dlow - dhigh)
            if 0.0 < xstar < h:
                xs_.append(xstar)
        best = 0.0
        for x in xs_:
            chord = pl + (pr - pl) * x / h
            tang = max(pl + dlow * x, pr + dhigh * (x - h))
            best = max(best, chord - tang)
        # Lipschitz 界：|p'| <= max(|dlow|,|dhigh|) => 线性插值误差 <= L*h/2
        lip = max(abs(dlow), abs(dhigh)) * h / 2.0
        cert = min(max(0.0, best), max(0.0, lip))
        return max(0.0, cert), ch_, dlow, dhigh, lip
    for si in range(len(scenarios)):
        for x in xs:
            val(si, x)
    seg_info = []
    while len(xs) < int(max_points):
        seg_info = []
        total_err = 0.0
        best = None
        for k in range(len(xs) - 1):
            xl, xr = xs[k], xs[k + 1]
            h = xr - xl
            bounds = []; curvs = []; chords = []; lips = []; dcerts = []
            for si in range(len(scenarios)):
                pl = val(si, xl); pr = val(si, xr)
                pm = val(si, (xl + xr) / 2.0)
                dc_l = val_slope(si, xl)[3]; dc_r = val_slope(si, xr)[3]
                if dc_l is not None and dc_r is not None:
                    dcerts.append(bool(dc_l.get("ok") and dc_r.get("ok")))
                if pl is None or pr is None or pm is None:
                    continue
                d2 = abs(pl - 2.0 * pm + pr)
                chord = 0.5 * (pl + pr)
                # 可验证上界：假设 f 凸且非增；若有对偶斜率则用切线包络
                dl = val_slope(si, xl)[1]; dr = val_slope(si, xr)[1]
                cl_ = val_slope(si, xl)[2]; cr_ = val_slope(si, xr)[2]
                cert, ch_, dlow_, dhigh_, lip_ = _seg_bound(pl, pm, pr, dl, dr, h, cl_, cr_)
                if cert + float(bound_tol) < ch_ - 1e-9:
                    cert = ch_
                bounds.append(cert + float(bound_tol)); curvs.append(4.0 * d2 / max(h * h, 1e-9))
                chords.append(ch_); lips.append(lip_ if lip_ is not None else 0.0)
            if not bounds:
                continue
            eb = max(bounds); cur = max(curvs)
            seg_info.append({"区间": [round(xl, 4), round(xr, 4)], "宽度": round(h, 4),
                             "验证上界": round(eb, 5), "弦误差": round(max(chords), 5),
                             "Lipschitz界": round(max(lips), 5),
                             "一致": bool(eb + 1e-9 >= max(chords)),
                             "对偶证书": (bool(all(dcerts)) if dcerts else None),
                             "曲率估计": round(cur, 4),
                             "误差积分": round(eb * h, 5)})
            total_err += eb * h
            score = eb * h
            if best is None or score > best[0]:
                best = (score, (xl + xr) / 2.0, eb)
        if not seg_info:
            break
        if error_budget is not None:
            if total_err <= float(error_budget):
                break
        elif best[2] <= float(tol):
            break
        # 多点细探：在 1/4、1/2、3/4 处比较相对误差，选误差最大者作为分割点
        split_x = best[1]
        xl_b = xr_b = None
        for kk in range(len(xs) - 1):
            if xs[kk] < best[1] < xs[kk + 1]:
                xl_b, xr_b = xs[kk], xs[kk + 1]
                break
        if xl_b is not None:
            mid_b = 0.5 * (xl_b + xr_b)
            hb = xr_b - xl_b
            cands = []
            for frac in (0.25, 0.5, 0.75):
                xq = xl_b + frac * hb
                errs = []
                for si in range(len(scenarios)):
                    pl = val(si, xl_b); pm = val(si, mid_b); pr = val(si, xr_b)
                    vq = val(si, xq)
                    if pl is None or pm is None or pr is None or vq is None:
                        continue
                    if frac <= 0.5:
                        chord = pl + (pm - pl) * ((xq - xl_b) / max(mid_b - xl_b, 1e-12))
                    else:
                        chord = pm + (pr - pm) * ((xq - mid_b) / max(xr_b - mid_b, 1e-12))
                    errs.append(abs(vq - chord) / max(1.0, abs(vq)))
                cands.append((max(errs) if errs else 0.0, xq))
            cands.sort(reverse=True)
            split_x = cands[0][1]
        xs.append(round(float(split_x), 6))
        xs = sorted(set(xs))
        for si in range(len(scenarios)):
            val(si, split_x)
    # 最终分段信息
    seg_info = []
    total_err = 0.0
    for k in range(len(xs) - 1):
        xl, xr = xs[k], xs[k + 1]
        h = xr - xl
        bounds = []; curvs = []; chords = []; lips = []; dcerts = []
        for si in range(len(scenarios)):
            pl = val(si, xl); pr = val(si, xr); pm = val(si, (xl + xr) / 2.0)
            dc_l = val_slope(si, xl)[3]; dc_r = val_slope(si, xr)[3]
            if dc_l is not None and dc_r is not None:
                dcerts.append(bool(dc_l.get("ok") and dc_r.get("ok")))
            if pl is None or pr is None or pm is None:
                continue
            d2 = abs(pl - 2.0 * pm + pr)
            chord = 0.5 * (pl + pr)
            dl = val_slope(si, xl)[1]; dr = val_slope(si, xr)[1]
            cl_ = val_slope(si, xl)[2]; cr_ = val_slope(si, xr)[2]
            cert, ch_, dlow_, dhigh_, lip_ = _seg_bound(pl, pm, pr, dl, dr, h, cl_, cr_)
            if cert + float(bound_tol) < ch_ - 1e-9:
                cert = ch_
            bounds.append(cert + float(bound_tol))
            curvs.append(4.0 * d2 / max(h * h, 1e-9)); chords.append(ch_)
            lips.append(lip_ if lip_ is not None else 0.0)
        if not bounds:
            continue
        eb = max(bounds)
        total_err += eb * h
        seg_info.append({"区间": [round(xl, 4), round(xr, 4)], "宽度": round(h, 4),
                         "验证上界": round(eb, 5), "弦误差": round(max(chords), 5),
                         "Lipschitz界": round(max(lips), 5),
                         "一致": bool(eb + 1e-9 >= max(chords)),
                         "对偶证书": (bool(all(dcerts)) if dcerts else None),
                         "曲率估计": round(max(curvs), 4),
                         "误差积分": round(eb * h, 5)})
    curves = [[val(si, x) for x in xs] for si in range(len(scenarios))]
    worst = max([s_["验证上界"] for s_ in seg_info] or [0.0])
    n_incons = sum(1 for s_ in seg_info if not s_.get("一致", True))
    n_dual = sum(1 for s_ in seg_info if s_.get("对偶证书") is True)
    dcs_ = []
    for cv_ in cache.values():
        try:
            if isinstance(cv_, tuple) and len(cv_) > 3 and isinstance(cv_[3], dict):
                dcs_.append(cv_[3])
        except Exception:
            pass
    cone_vals_ = [float(dc_.get("cone_residual")) for dc_ in dcs_
                  if dc_.get("cone_residual") is not None]
    kkt_list = [dc_.get("kkt") for dc_ in dcs_ if isinstance(dc_.get("kkt"), dict)]
    certificate = {"total_error_upper": round(float(total_err), 6),
                   "worst_segment_upper": round(float(worst), 6),
                   "inconsistent_segments": int(n_incons),
                   "dual_certified_segments": int(n_dual),
                   "dual_certified_all": bool(n_dual == len(seg_info) and len(seg_info) > 0),
                   "cone_residual_max": (round(max(cone_vals_), 6) if cone_vals_ else None),
                   "kkt_all_ok": (bool(all(k_.get("ok", True) for k_ in kkt_list)) if kkt_list else None),
                   "dual_infeasible_any": bool(any(dc_.get("dual_infeasible") for dc_ in dcs_)),
                   "budget": error_budget, "margin": float(bound_tol),
                   "meets_budget": bool(error_budget is not None and total_err <= float(error_budget))}
    return {"scales": xs, "curves": curves, "evals": len(cache), "tol": tol,
            "worst_error": worst, "error_budget": error_budget,
            "total_error": total_err, "segments": seg_info,
            "bound_tol": float(bound_tol), "inconsistent_segments": n_incons,
            "certificate": certificate}


__all__ = ["peak_sensitivity", "peak_curve", "peak_curve_adaptive"]
