# -*- coding: utf-8 -*-
"""储能优化的价格、新能源出力和场景生成/削减工具。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .timeseries import _classify_sgen


def tou_prices(index: pd.DatetimeIndex, peak: float = 1.0, flat: float = 0.6,
               valley: float = 0.3) -> np.ndarray:
    h = index.hour.values
    p = np.full(len(h), flat, dtype=float)
    p[(h >= 17) & (h <= 21)] = peak
    p[(h <= 7) | (h >= 23)] = valley
    return p


def _sgen_profile(net, profiles: pd.DataFrame, idx) -> np.ndarray:
    """按光伏/风电/其他系数计算新能源出力时间序列（MW）。"""
    pv, wind, other = _classify_sgen(net)
    out = np.zeros(len(idx))
    for j in pv:
        out += float(net.sgen.at[j, "p_mw"]) * profiles["光伏系数"].values[idx]
    for j in wind:
        out += float(net.sgen.at[j, "p_mw"]) * profiles["风电系数"].values[idx]
    for j in other:
        out += float(net.sgen.at[j, "p_mw"]) * profiles["负荷系数"].values[idx]
    return out


def make_scenarios(profiles: pd.DataFrame, n: int = 20, load_sigma: float = 0.05,
                   pv_sigma: float = 0.10, wind_sigma: float = 0.12,
                   seed: int = 11) -> list[pd.DataFrame]:
    """生成负荷/光伏/风电预测误差场景（AR(1) 乘性扰动）。"""
    rng = np.random.default_rng(seed)
    base = profiles[["负荷系数", "光伏系数", "风电系数"]].values.copy()
    out = []
    for k in range(max(1, int(n))):
        arr = base.copy()
        for j, sig in enumerate((load_sigma, pv_sigma, wind_sigma)):
            e = rng.normal(0.0, sig)
            noise = np.zeros(len(arr))
            for t in range(len(arr)):
                e = 0.7 * e + 0.3 * rng.normal(0.0, sig)
                noise[t] = e
            arr[:, j] = np.clip(arr[:, j] * (1.0 + noise), 0.0, 2.0)
        df = profiles.copy()
        df["负荷系数"] = arr[:, 0]
        df["光伏系数"] = arr[:, 1]
        df["风电系数"] = arr[:, 2]
        out.append(df)
    return out


def _kmeans_reps(scenarios: list, k: int, seed: int = 3):
    if not scenarios or k >= len(scenarios):
        return list(scenarios), [1.0 / max(1, len(scenarios))] * len(scenarios)
    feats = []
    for sc in scenarios:
        l = sc["负荷系数"].values; pv = sc["光伏系数"].values; w = sc["风电系数"].values
        feats.append([l.mean(), l.std(), pv.mean(), pv.std(), w.mean(), w.std()])
    X = np.array(feats)
    X = (X - X.mean(0)) / (X.std(0) + 1e-9)
    rng = np.random.default_rng(seed)
    centers = X[rng.choice(len(X), size=int(k), replace=False)]
    for _ in range(30):
        d = ((X[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        new = np.array([X[lab == j].mean(0) if (lab == j).any() else centers[j] for j in range(len(centers))])
        if np.allclose(new, centers):
            break
        centers = new
    reps, weights = [], []
    for j in range(len(centers)):
        members = np.where(lab == j)[0]
        if len(members) == 0:
            continue
        reps.append(scenarios[int(members[0])])
        weights.append(len(members) / len(X))
    return reps, weights


def reduce_scenarios(scenarios: list, k: int | None = None, seed: int = 3,
                     ess_target: float | None = None) -> tuple[list, list]:
    """场景削减：按特征 k-means 聚类；可指定 K 或有效样本数 ESS 目标。"""
    if not scenarios:
        return [], []
    if ess_target is not None:
        best = None
        for kk in range(1, len(scenarios) + 1):
            reps, w = _kmeans_reps(scenarios, kk, seed)
            ess = 1.0 / sum(x * x for x in w)
            best = (reps, w)
            if ess >= float(ess_target):
                return reps, w
        return best
    return _kmeans_reps(scenarios, int(k or 8), seed)


def reduction_front(scenarios: list, max_k: int = 12, seed: int = 3) -> dict:
    """场景削减前沿：K、ESS、均值偏差（%）。"""
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    vals_full = np.array([float(sc["负荷系数"].mean()) for sc in scenarios])
    full_mean = float(vals_full.mean())
    full_cvar = float(np.sort(vals_full)[-max(1, int(np.ceil(0.1 * len(vals_full)))):].mean())
    rows = []
    for k in range(1, min(len(scenarios), int(max_k)) + 1):
        reps, w = _kmeans_reps(scenarios, k, seed)
        ess = 1.0 / sum(x * x for x in w) if sum(x * x for x in w) > 0 else k
        wm = float(sum(wi * float(r["负荷系数"].mean()) for wi, r in zip(w, reps)))
        bias = abs(wm - full_mean) / max(abs(full_mean), 1e-9) * 100.0
        rv = np.array([float(r["负荷系数"].mean()) for r in reps])
        order = np.argsort(rv)[::-1]
        acc = 0.0; cv = 0.0
        for idx in order:
            take = min(w[idx], 0.1 - acc)
            if take <= 0:
                break
            cv += rv[idx] * take
            acc += take
            if acc >= 0.1:
                break
        cvar_red = cv / max(acc, 1e-9)
        cvar_bias = abs(cvar_red - full_cvar) / max(abs(full_cvar), 1e-9) * 100.0
        rows.append({"K": k, "ESS": round(float(ess), 2), "均值偏差(%)": round(bias, 3),
                     "CVaR偏差(%)": round(cvar_bias, 3)})
    df = pd.DataFrame(rows)
    return {"ok": True, "table": df,
            "stats": {"总场景数": len(scenarios), "扫描K数": len(df)}}


def choose_k_by_target(scenarios: list, ess_target: float | None = None,
                       bias_target: float | None = None, cvar_target: float | None = None,
                       seed: int = 3) -> int:
    """按 ESS 与均值偏差目标选择最小 K。"""
    vals_full = np.array([float(sc["负荷系数"].mean()) for sc in scenarios])
    full_mean = float(vals_full.mean())
    full_cvar = float(np.sort(vals_full)[-max(1, int(np.ceil(0.1 * len(vals_full)))):].mean())
    for k in range(1, len(scenarios) + 1):
        reps, w = _kmeans_reps(scenarios, k, seed)
        ess = 1.0 / sum(x * x for x in w) if sum(x * x for x in w) > 0 else k
        wm = float(sum(wi * float(r["负荷系数"].mean()) for wi, r in zip(w, reps)))
        bias = abs(wm - full_mean) / max(abs(full_mean), 1e-9) * 100.0
        rv = np.array([float(r["负荷系数"].mean()) for r in reps])
        order = np.argsort(rv)[::-1]
        acc = 0.0; cv = 0.0
        for idx in order:
            take = min(w[idx], 0.1 - acc)
            if take <= 0:
                break
            cv += rv[idx] * take
            acc += take
            if acc >= 0.1:
                break
        cvar_bias = abs(cv / max(acc, 1e-9) - full_cvar) / max(abs(full_cvar), 1e-9) * 100.0
        ok_ess = (ess_target is None) or (ess >= float(ess_target))
        ok_bias = (bias_target is None) or (bias <= float(bias_target))
        ok_cvar = (cvar_target is None) or (cvar_bias <= float(cvar_target))
        if ok_ess and ok_bias and ok_cvar:
            return k
    return len(scenarios)


def reduce_scenarios_tail(scenarios: list, k: int, beta: float = 0.9,
                          seed: int = 3, calibrate: bool = True) -> tuple[list, list, list]:
    """尾部场景保留削减：最差 (1-β) 场景原样保留，其余场景聚类。"""
    S = len(scenarios)
    if S == 0:
        return [], [], []
    k = max(1, min(int(k), S))
    vals = np.array([float(sc["负荷系数"].mean()) for sc in scenarios])
    tail_n = max(1, int(np.ceil((1.0 - float(beta)) * S)))
    tail_n = min(tail_n, k)
    order = list(np.argsort(vals)[::-1])
    tail_idx = sorted(order[:tail_n])
    rest_idx = [i for i in range(S) if i not in tail_idx]
    reps = [scenarios[i] for i in tail_idx]
    weights = [1.0 / S] * len(tail_idx)
    k_rest = k - len(tail_idx)
    if k_rest > 0 and rest_idx:
        rest = [scenarios[i] for i in rest_idx]
        r_reps, r_w = _kmeans_reps(rest, k_rest, seed)
        scale = len(rest) / S
        reps += r_reps
        weights += [w * scale for w in r_w]
    if calibrate:
        # 尾部权重校准：总权重 1-β，并按全场景 CVaR 目标调整尾部权重
        tail_w = weights[:len(tail_idx)]
        rest_w = weights[len(tail_idx):]
        tail_target = 1.0 - float(beta)
        rest_target = float(beta)
        if sum(tail_w) > 0:
            tail_w = [w / sum(tail_w) * tail_target for w in tail_w]
        if sum(rest_w) > 0:
            rest_w = [w / sum(rest_w) * rest_target for w in rest_w]
        # 目标 CVaR：全场景均值负荷的尾部均值
        vals_full = np.array([float(sc["负荷系数"].mean()) for sc in scenarios])
        k_full = max(1, int(np.ceil((1.0 - float(beta)) * len(vals_full))))
        target_cvar = float(np.sort(vals_full)[-k_full:].mean())
        vals_tail = np.array([float(reps[i]["负荷系数"].mean()) for i in range(len(tail_idx))])
        cvar0 = float(np.dot(tail_w, vals_tail) / max(tail_target, 1e-9))
        diff = vals_tail - target_cvar
        k = int(np.argmin(np.abs(diff)))
        if abs(diff[k]) > 1e-9:
            alpha = float(np.clip((target_cvar - cvar0) / diff[k], 0.0, 1.0))
            new_tail = [w * (1.0 - alpha) for w in tail_w]
            new_tail[k] += alpha * tail_target
            tail_w = new_tail
        weights = tail_w + rest_w
    return reps, weights, tail_idx


def _kmeans_weighted(scenarios: list, k: int, weights: list, seed: int = 3):
    if not scenarios or k >= len(scenarios):
        return list(scenarios), [1.0 / max(1, len(scenarios))] * len(scenarios)
    feats = []
    for sc in scenarios:
        l = sc["负荷系数"].values; pv = sc["光伏系数"].values; w = sc["风电系数"].values
        feats.append([l.mean(), l.std(), pv.mean(), pv.std(), w.mean(), w.std()])
    X = np.array(feats)
    X = (X - X.mean(0)) / (X.std(0) + 1e-9)
    wt = np.array(weights, dtype=float) / max(sum(weights), 1e-9)
    rng = np.random.default_rng(seed)
    centers = X[rng.choice(len(X), size=int(k), replace=False)]
    for _ in range(30):
        d = ((X[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        new = []
        for j in range(len(centers)):
            m = lab == j
            if m.any():
                new.append((X[m] * wt[m, None]).sum(0) / max(wt[m].sum(), 1e-9))
            else:
                new.append(centers[j])
        new = np.array(new)
        if np.allclose(new, centers):
            break
        centers = new
    reps, wts = [], []
    for j in range(len(centers)):
        m = np.where(lab == j)[0]
        if len(m) == 0:
            continue
        reps.append(scenarios[int(m[0])])
        wts.append(float(wt[m].sum()))
    return reps, wts


def reduce_scenarios_joint(scenarios: list, k: int, beta: float = 0.9,
                           iters: int = 3, seed: int = 3) -> dict:
    """CVaR 校准与加权重聚类联合迭代。"""
    S = len(scenarios)
    k = max(1, min(int(k), S))
    vals_full = np.array([float(sc["负荷系数"].mean()) for sc in scenarios])
    k_full = max(1, int(np.ceil((1.0 - float(beta)) * S)))
    target_cvar = float(np.sort(vals_full)[-k_full:].mean())
    reps, w, tail_idx = reduce_scenarios_tail(scenarios, k, beta=beta, seed=seed)
    hist = []
    for it in range(max(1, int(iters))):
        cvar = float(np.dot(w[:len(tail_idx)], [float(reps[i]["负荷系数"].mean()) for i in range(len(tail_idx))])
                     / max(1.0 - float(beta), 1e-9))
        hist.append({"迭代": it, "CVaR": round(cvar, 4), "偏差(%)": round(abs(cvar - target_cvar) / max(abs(target_cvar), 1e-9) * 100, 3)})
        if abs(cvar - target_cvar) / max(abs(target_cvar), 1e-9) < 1e-4:
            break
        rest_idx = [i for i in range(S) if i not in tail_idx]
        tail_n = len(tail_idx)
        k_rest = k - tail_n
        if k_rest > 0 and rest_idx:
            rest_w = w[tail_n:]
            reps_rest, w_rest = _kmeans_weighted([scenarios[i] for i in rest_idx], k_rest, rest_w, seed + it)
            reps = reps + reps_rest
            w = w[:tail_n] + w_rest
        tail_w = w[:tail_n]; rest_w2 = w[tail_n:]
        if sum(tail_w) > 0:
            tail_w = [x / sum(tail_w) * (1.0 - float(beta)) for x in tail_w]
        if sum(rest_w2) > 0:
            rest_w2 = [x / sum(rest_w2) * float(beta) for x in rest_w2]
        vals_tail = np.array([float(reps[i]["负荷系数"].mean()) for i in range(tail_n)])
        cvar0 = float(np.dot(tail_w, vals_tail) / max(1.0 - float(beta), 1e-9))
        diff = vals_tail - target_cvar
        kidx = int(np.argmin(np.abs(diff)))
        if abs(diff[kidx]) > 1e-9:
            alpha = float(np.clip((target_cvar - cvar0) / diff[kidx], 0.0, 1.0))
            new_tail = [x * (1.0 - alpha) for x in tail_w]
            new_tail[kidx] += alpha * (1.0 - float(beta))
            tail_w = new_tail
        w = tail_w + rest_w2
    return {"ok": True, "reps": reps, "weights": w, "tail_idx": tail_idx,
            "target_cvar": round(target_cvar, 4), "history": pd.DataFrame(hist)}


__all__ = ["tou_prices", "_sgen_profile", "make_scenarios", "_kmeans_reps",
           "reduce_scenarios", "reduction_front", "choose_k_by_target",
           "reduce_scenarios_tail", "_kmeans_weighted", "reduce_scenarios_joint"]
