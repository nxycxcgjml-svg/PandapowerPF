# -*- coding: utf-8 -*-
"""多场站无功电压协调（AVC）：灵敏度 + 最小二乘，支持新能源 Q、变压器分接头、并联补偿。"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import engine


def _q_limits(net, i):
    lo = float(net.sgen.at[i, "min_q_mvar"]) if "min_q_mvar" in net.sgen.columns else float("nan")
    hi = float(net.sgen.at[i, "max_q_mvar"]) if "max_q_mvar" in net.sgen.columns else float("nan")
    if math.isnan(lo):
        lo = -1e6
    if math.isnan(hi):
        hi = 1e6
    return lo, hi


def _collect_vars(net, include_taps: bool, include_shunts: bool, max_tap: int):
    vars_ = []
    if len(net.sgen):
        for i in net.sgen.index:
            if str(net.sgen.at[i, "q_mode"]).upper() != "AVC":
                continue
            lo, hi = _q_limits(net, i)
            vars_.append({"kind": "q", "idx": int(i), "cur": float(net.sgen.at[i, "q_mvar"]),
                          "lo": lo, "hi": hi, "label": "新能源无功",
                          "name": str(net.sgen.at[i, "name"]), "bus": int(net.sgen.at[i, "bus"])})
    if include_taps:
        for i, r in net.trafo.iterrows():
            step = r.get("tap_step_percent", float("nan"))
            try:
                step = float(step)
            except Exception:
                continue
            if math.isnan(step) or step == 0:
                continue
            pos = r.get("tap_pos", 0)
            pos = 0 if pd.isna(pos) else int(pos)
            vars_.append({"kind": "tap", "idx": int(i), "cur": pos,
                          "lo": -int(max_tap), "hi": int(max_tap), "label": "变压器分接头",
                          "name": str(r.get("name", "")), "bus": int(r.get("hv_bus", 0))})
    if include_shunts:
        for i, r in net.shunt.iterrows():
            mx = int(r.get("max_step", 1) or 1)
            if mx <= 1:
                continue
            stp = r.get("step", 0)
            stp = 0 if pd.isna(stp) else int(stp)
            vars_.append({"kind": "step", "idx": int(i), "cur": stp,
                          "lo": 0, "hi": mx, "label": "并联补偿档位",
                          "name": str(r.get("name", "")), "bus": int(r.get("bus", 0))})
    return vars_


def _get(net, v):
    if v["kind"] == "q":
        return float(net.sgen.at[v["idx"], "q_mvar"])
    if v["kind"] == "tap":
        return int(net.trafo.at[v["idx"], "tap_pos"])
    return int(net.shunt.at[v["idx"], "step"])


def _set(net, v, value):
    if v["kind"] == "q":
        net.sgen.at[v["idx"], "q_mvar"] = float(value)
    elif v["kind"] == "tap":
        net.trafo.at[v["idx"], "tap_pos"] = int(round(value))
    else:
        net.shunt.at[v["idx"], "step"] = int(round(value))


def coordinate(net, case: dict, v_target: float = 1.0, weight: float = 0.01,
               max_iter: int = 6, dq: float = 1.0, max_step: float = 8.0,
               monitor_buses=None, include_taps: bool = True,
               include_shunts: bool = True, max_tap: int = 8,
               deadband: float = 0.005, tap_step_limit: int = 1,
               fair_q: bool = True, tap_delay: int = 2,
               tap_max_actions: int = 3, tap_action_cost: float = 0.0,
               q_cost: float = 0.0) -> dict:
    vars_ = _collect_vars(net, include_taps, include_shunts, max_tap)
    if not vars_:
        return {"ok": False,
                "message": "没有可控对象：请把场站无功控制设为 AVC，或给变压器/并联补偿配置分接头/档位。"}

    if monitor_buses:
        buses = list(monitor_buses)
    else:
        slack = set(int(b) for b in net.ext_grid["bus"]) if len(net.ext_grid) else set()
        buses = [int(b) for b in net.bus.index if int(b) not in slack]

    before = [_get(net, v) for v in vars_]

    def run():
        engine._runpp(net, {**case, "calc": "loadflow"}, "results")

    virt = [float(_get(net, v)) for v in vars_]
    tap_state = {v["idx"]: {"last": -99, "count": 0} for v in vars_ if v["kind"] == "tap"}
    history = []
    run()
    v_start = net.res_bus["vm_pu"].reindex(buses).astype(float).copy()

    for it in range(1, max_iter + 1):
        v0 = net.res_bus["vm_pu"].reindex(buses).astype(float).values
        resid = v0 - float(v_target)
        if np.max(np.abs(resid)) <= max(1e-3, float(deadband)):
            break
        m, n = len(buses), len(vars_)
        S = np.zeros((m, n))
        for j, v in enumerate(vars_):
            cur = _get(net, v)
            delta = dq if v["kind"] == "q" else 1.0
            if cur + delta > v["hi"]:
                delta = -delta
            _set(net, v, cur + delta)
            run()
            S[:, j] = (net.res_bus["vm_pu"].reindex(buses).astype(float).values - v0) / delta
            _set(net, v, cur)
        sts = S.T @ S
        reg = max(1e-12, float(weight) * float(np.mean(np.diag(sts))) if n else 1e-12)
        scales = []
        for v in vars_:
            if v["kind"] == "q" and fair_q and v["hi"] < 1e5 and v["lo"] > -1e5:
                scales.append(max(0.05, (v["hi"] - v["lo"]) / 2.0))
            else:
                scales.append(1.0)
        Sf = S * np.array(scales)
        sts = Sf.T @ Sf
        reg = max(1e-12, float(weight) * float(np.mean(np.diag(sts))) if n else 1e-12)
        A = np.vstack([Sf, math.sqrt(reg) * np.eye(n)])
        b = np.concatenate([-resid, np.zeros(n)])
        z, *_ = np.linalg.lstsq(A, b, rcond=None)
        delta = z * np.array(scales)
        delta = np.clip(delta, -max_step, max_step)
        for j, v in enumerate(vars_):
            if v["kind"] == "q":
                _set(net, v, min(max(_get(net, v) + float(delta[j]), v["lo"]), v["hi"]))
            else:
                cur = _get(net, v)
                if v["kind"] == "tap":
                    st = tap_state.get(v["idx"], {"last": -99, "count": 0})
                    if st["count"] >= int(tap_max_actions) or (it - st["last"]) < int(tap_delay):
                        continue
                d = float(np.clip(delta[j], -int(tap_step_limit), int(tap_step_limit)))
                virt[j] = float(np.clip(virt[j] + d, v["lo"] - 0.5, v["hi"] + 0.5))
                target = int(round(float(np.clip(virt[j], v["lo"], v["hi"]))))
                if v["kind"] == "tap" and target != cur:
                    tap_state[v["idx"]]["count"] += 1
                    tap_state[v["idx"]]["last"] = it
                _set(net, v, target)
        run()
        v_now = net.res_bus["vm_pu"].reindex(buses).astype(float)
        history.append({
            "迭代": it,
            "最大电压偏差(p.u.)": round(float(np.max(np.abs(v_now.values - v_target))), 4),
            "调整量合计": round(float(np.sum(np.abs(delta))), 2),
        })

    # 最终用连续无功微调，抵消离散档位带来的残差
    q_vars = [v for v in vars_ if v["kind"] == "q"]
    for _ in range(2):
        v_now = net.res_bus["vm_pu"].reindex(buses).astype(float).values
        resid = v_now - float(v_target)
        if np.max(np.abs(resid)) <= max(1e-3, float(deadband)) or not q_vars:
            break
        S = np.zeros((len(buses), len(q_vars)))
        for j, v in enumerate(q_vars):
            cur = _get(net, v)
            _set(net, v, cur + dq)
            run()
            S[:, j] = (net.res_bus["vm_pu"].reindex(buses).astype(float).values - v_now) / dq
            _set(net, v, cur)
        delta, *_ = np.linalg.lstsq(S, -resid, rcond=None)
        for j, v in enumerate(q_vars):
            _set(net, v, min(max(_get(net, v) + float(delta[j]), v["lo"]), v["hi"]))
        run()

    v_end = net.res_bus["vm_pu"].reindex(buses).astype(float)
    rows = []
    for j, v in enumerate(vars_):
        util = None
        if v["kind"] == "q" and v["hi"] < 1e5 and v["lo"] > -1e5:
            cap = max(abs(v["lo"]), abs(v["hi"]))
            util = round(100.0 * abs(_get(net, v)) / cap, 1) if cap > 0 else None
        n_act = int(tap_state.get(v["idx"], {}).get("count", 0)) if v["kind"] == "tap" else None
        rows.append({
            "类型": v["label"], "元件": v["name"], "母线": v["bus"],
            "动作次数": n_act,
            "限值下限": (v["lo"] if v["lo"] > -1e5 else None),
            "限值上限": (v["hi"] if v["hi"] < 1e5 else None),
            "调整前": round(before[j], 3), "调整后": round(_get(net, v), 3),
            "调整量": round(_get(net, v) - before[j], 3),
            "裕度利用率(%)": util,
        })
    table = pd.DataFrame(rows)
    stats = {
        "可控对象数": len(vars_),
        "新能源场站": sum(1 for v in vars_ if v["kind"] == "q"),
        "变压器分接头": sum(1 for v in vars_ if v["kind"] == "tap"),
        "并联补偿": sum(1 for v in vars_ if v["kind"] == "step"),
        "监测母线数": len(buses),
        "目标电压(p.u.)": v_target,
        "迭代次数": len(history),
        "调整前最大偏差": round(float(np.max(np.abs(v_start.values - v_target))), 4),
        "调整后最大偏差": round(float(np.max(np.abs(v_end.values - v_target))), 4),
        "调整前电压范围": f"{v_start.min():.4f} ~ {v_start.max():.4f}",
        "调整后电压范围": f"{v_end.min():.4f} ~ {v_end.max():.4f}",
        "无功总出力(Mvar)": round(float(sum(_get(net, v) for v in vars_ if v["kind"] == "q")), 3),
        "最高裕度利用率(%)": max([r["裕度利用率(%)"] or 0 for r in rows], default=0),
        "分接头动作次数": int(sum(st["count"] for st in tap_state.values())),
        "分接头动作成本(元)": round(float(sum(st["count"] for st in tap_state.values())) * float(tap_action_cost), 2),
        "无功考核成本(元)": round(float(sum(abs(_get(net, v)) for v in vars_ if v["kind"] == "q")) * float(q_cost), 2),
    }
    stats["考核总成本(元)"] = round(stats["分接头动作成本(元)"] + stats["无功考核成本(元)"], 2)
    return {"ok": True, "table": table, "stats": stats,
            "history": pd.DataFrame(history), "buses": buses}

def coordinate_timeseries(net, profiles, v_target: float = 1.0, deadband: float = 0.005,
                          delay_steps: int = 4, max_actions: int = 6,
                          include_taps: bool = True, include_shunts: bool = True,
                          tap_step_limit: int = 1, fair_q: bool = True,
                          tap_action_cost: float = 100.0, wear_quad: float = 20.0,
                          weight: float = 0.01, max_step: float = 8.0,
                          max_rounds: int = 2, maintenance_budget: int | None = None,
                          maintenance_interval_steps: int | None = None,
                          maintenance_cost: float = 0.0,
                          maintenance_windows: list | None = None,
                          wear_mode: str = "quadratic",
                          wear_exp_beta: float = 0.5) -> dict:
    """时域 AVC：逐时段调节，分接头按时间步延时动作并受总次数限制；磨损成本为二次型。"""
    vars_ = _collect_vars(net, include_taps, include_shunts, 8)
    if not vars_:
        return {"ok": False, "message": "没有可控对象。"}
    if len(net.ext_grid):
        slack = set(int(b) for b in net.ext_grid["bus"])
        buses = [int(b) for b in net.bus.index if int(b) not in slack]
    else:
        buses = [int(b) for b in net.bus.index]
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    tap_state = {v["idx"]: {"last": -999, "count": 0} for v in vars_ if v["kind"] == "tap"}
    virt = [float(_get(net, v)) for v in vars_]

    def run():
        engine._runpp(net, {"calc": "loadflow"}, "results")

    rows = []
    total_actions = 0
    blocked = 0
    round_count = 0
    interval_actions = 0
    interval_start = 0
    maint_count = 0
    wear_accum = 0.0
    win_blocked = 0

    def _wear(n_: int) -> float:
        if wear_mode == "exponential":
            return float(tap_action_cost) * math.expm1(float(wear_exp_beta) * n_)
        return n_ * float(tap_action_cost) + n_ * n_ * float(wear_quad)

    def _in_window(t_: int) -> bool:
        if not maintenance_windows:
            return False
        for a_, b_ in maintenance_windows:
            if int(a_) <= t_ < int(b_):
                return True
        return False

    def _is_window_start(t_: int) -> bool:
        if not maintenance_windows:
            return False
        return any(int(a_) == t_ for a_, b_ in maintenance_windows)
    for t, prow in profiles.iterrows():
        lf = float(prow.get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        run()
        v0 = net.res_bus["vm_pu"].reindex(buses).astype(float)
        dev0 = float(np.max(np.abs(v0.values - v_target)))
        if dev0 > max(float(deadband), 1e-4):
            need_maint = bool(maintenance_interval_steps and (t - interval_start) >= int(maintenance_interval_steps))
            if _is_window_start(t) and not need_maint:
                need_maint = True
            if need_maint:
                # 检修：结算本周期磨损并重置各台动作计数
                for st_ in tap_state.values():
                    n_ = st_["count"]
                    wear_accum += _wear(n_)
                    st_["count"] = 0
                interval_actions = 0
                interval_start = t
                maint_count += 1
            for _r in range(max(1, int(max_rounds))):
                round_count += 1
                v_now = net.res_bus["vm_pu"].reindex(buses).astype(float).values
                resid = v_now - float(v_target)
                if np.max(np.abs(resid)) <= max(float(deadband), 1e-4):
                    break
                m, n = len(buses), len(vars_)
                S = np.zeros((m, n))
                for j, v in enumerate(vars_):
                    cur = _get(net, v)
                    delta = 1.0
                    if cur + delta > v["hi"]:
                        delta = -1.0
                    _set(net, v, cur + delta); run()
                    S[:, j] = (net.res_bus["vm_pu"].reindex(buses).astype(float).values - v_now) / delta
                    _set(net, v, cur)
                scales = []
                for v in vars_:
                    if v["kind"] == "q" and fair_q and v["hi"] < 1e5 and v["lo"] > -1e5:
                        scales.append(max(0.05, (v["hi"] - v["lo"]) / 2.0))
                    else:
                        scales.append(1.0)
                Sf = S * np.array(scales)
                sts = Sf.T @ Sf
                reg = max(1e-12, float(weight) * float(np.mean(np.diag(sts))) if n else 1e-12)
                A = np.vstack([Sf, math.sqrt(reg) * np.eye(n)])
                b = np.concatenate([-resid, np.zeros(n)])
                z, *_ = np.linalg.lstsq(A, b, rcond=None)
                delta = np.clip(z * np.array(scales), -max_step, max_step)
                for j, v in enumerate(vars_):
                    if v["kind"] == "q":
                        _set(net, v, min(max(_get(net, v) + float(delta[j]), v["lo"]), v["hi"]))
                    else:
                        if v["kind"] == "tap":
                            if _in_window(t):
                                win_blocked += 1
                                continue
                            st = tap_state[v["idx"]]
                            budget = int(maintenance_budget) if maintenance_budget is not None else 10 ** 9
                            if interval_actions >= budget:
                                blocked += 1
                                continue
                            if ((t - st["last"]) < int(delay_steps)
                                    or st["count"] >= int(max_actions)):
                                continue
                        d = float(np.clip(delta[j], -int(tap_step_limit), int(tap_step_limit)))
                        virt[j] = float(np.clip(virt[j] + d, v["lo"] - 0.5, v["hi"] + 0.5))
                        target = int(round(float(np.clip(virt[j], v["lo"], v["hi"]))))
                        cur = _get(net, v)
                        if v["kind"] == "tap" and target != cur:
                            tap_state[v["idx"]]["count"] += 1
                            tap_state[v["idx"]]["last"] = int(t)
                            total_actions += 1
                            interval_actions += 1
                        _set(net, v, target)
                run()
        v1 = net.res_bus["vm_pu"].reindex(buses).astype(float)
        taps = [int(net.trafo.at[v["idx"], "tap_pos"]) for v in vars_ if v["kind"] == "tap"]
        qsum = float(sum(_get(net, v) for v in vars_ if v["kind"] == "q"))
        rows.append({"时间": prow.get("时间", t), "负荷系数": round(lf, 3),
                     "最低电压": round(float(v1.min()), 4), "最高电压": round(float(v1.max()), 4),
                     "最大偏差": round(float(np.max(np.abs(v1.values - v_target))), 4),
                     "分接头位置": ",".join(str(x) for x in taps) if taps else "",
                     "无功合计(Mvar)": round(qsum, 3)})
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values

    df = pd.DataFrame(rows)
    actions = int(total_actions)
    for st_ in tap_state.values():
        n_ = st_["count"]
        wear_accum += _wear(n_)
    wear = float(wear_accum)
    stats = {
        "仿真时段": len(df),
        "分接头动作总次数": actions,
        "动作延时(步)": int(delay_steps),
        "单台动作上限": int(max_actions),
        "最大电压偏差(仿真中)": round(float(df["最大偏差"].max()), 4),
        "超标时段数": int((df["最大偏差"] > max(float(deadband), 1e-4)).sum()),
        "分接头磨损成本(元)": round(wear, 1),
        "分接头动作成本(元)": round(actions * float(tap_action_cost), 1),
        "磨损二次项(元)": round(actions ** 2 * float(wear_quad), 1),
        "每步最大轮数": int(max_rounds),
        "总调轮数": int(round_count),
        "检修动作预算": (int(maintenance_budget) if maintenance_budget is not None else None),
        "因预算阻止次数": int(blocked),
        "检修周期(步)": (int(maintenance_interval_steps) if maintenance_interval_steps else None),
        "检修次数": int(maint_count),
        "检修成本(元)": round(float(maint_count) * float(maintenance_cost), 1),
        "检修窗口阻止次数": int(win_blocked),
        "磨损模型": ("指数" if wear_mode == "exponential" else "二次"),
    }
    return {"ok": True, "table": df, "stats": stats}
