# -*- coding: utf-8 -*-
"""Successful maintenance scheduling workflows and helper coverage."""
import os
import sys
import unittest
from pathlib import Path

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)

from pfbench import maintenance
from pfbench.maintenance_inputs import (MaintenanceInputError, normalize_crews,
                                        normalize_windows, validate_advanced_options)
from pfbench.maintenance_skills import _crew_level, _effective_skills, _split_skill


class MaintenanceWorkflowTest(unittest.TestCase):
    def _assert_ok(self, result, label):
        self.assertTrue(result.get("ok"), f"{label}: {result.get('message')}")
        return result

    def _assert_task_precedence(self, table, task):
        rows = table[table["任务"] == task].set_index("工序")
        self.assertEqual(set(rows.index), {"停电", "检修", "送电"})
        self.assertLess(rows.at["停电", "结束"], rows.at["送电", "开始"])
        self.assertLessEqual(rows.at["停电", "结束"], rows.at["检修", "开始"])
        self.assertLessEqual(rows.at["检修", "结束"], rows.at["送电", "开始"])
        return rows

    def _max_concurrency(self, table, crew):
        rows = table[table["班组"] == crew]
        if rows.empty:
            return 0
        return max(
            sum(1 for _, row in rows.iterrows() if row["开始"] <= t < row["结束"])
            for t in range(int(rows["开始"].min()), int(rows["结束"].max()))
        )

    def _crew_hours(self, table):
        hours = {}
        for _, row in table.iterrows():
            hours[row["班组"]] = (hours.get(row["班组"], 0)
                                  + int(row["结束"]) - int(row["开始"]))
        return hours

    def test_plan_maintenance_assigns_crews_and_reports_conflicts(self):
        res = self._assert_ok(maintenance.plan_maintenance(
            [(2, 4), (5, 6), (8, 10)], crews=["班组A", "班组B"],
            switching_steps=1, cost_per_task=10, outage_mw=2, outage_price=3), "basic")
        table, stats = res["table"], res["stats"]
        self.assertEqual(len(table), 3)
        self.assertTrue({
            "任务", "开始(步)", "结束(步)", "班组", "停电操作(步)", "送电操作(步)",
            "操作票", "停电损失(元)", "状态",
        }.issubset(table.columns))
        self.assertEqual(stats["任务数"], 3)
        self.assertEqual(stats["班组数"], 2)
        self.assertEqual(stats["冲突任务数"], 0)
        self.assertEqual(stats["检修成本(元)"], 30.0)
        self.assertEqual(stats["停电损失(元)"], 30.0)
        self.assertEqual(stats["总成本(元)"], 60.0)
        self.assertEqual(stats["工时平衡差(步)"], 3)
        self.assertEqual(set(table["状态"]), {"已排程"})

        conflict = self._assert_ok(maintenance.plan_maintenance(
            [(1, 5), (2, 4)], crews=["班组A"]), "basic-conflict")
        self.assertEqual(conflict["stats"]["冲突任务数"], 1)
        rows = conflict["table"].set_index("任务")
        self.assertEqual(rows.at["M1", "状态"], "已排程")
        self.assertEqual(rows.at["M2", "状态"], "冲突")
        self.assertEqual(rows.at["M2", "班组"], "班组A")

    def test_plan_maintenance_milp_splits_overlapping_tasks(self):
        res = self._assert_ok(maintenance.plan_maintenance_milp(
            [(1, 3), (2, 4), (6, 8)], crews=["班组A", "班组B"],
            switching_steps=1, cost_per_task=10, outage_mw=2, outage_price=5), "milp")
        table, stats = res["table"], res["stats"]
        self.assertEqual(stats["任务数"], 3)
        self.assertEqual(stats["冲突任务数"], 0)
        self.assertEqual(stats["最大班组工时(步)"], 4)
        self.assertEqual(stats["工时平衡差(步)"], 2)
        self.assertEqual(stats["检修成本(元)"], 30.0)
        self.assertEqual(stats["停电损失(元)"], 60.0)
        self.assertEqual(stats["总成本(元)"], 90.0)
        rows = table.set_index("任务")
        self.assertNotEqual(rows.at["M1", "班组"], rows.at["M2", "班组"])
        self.assertEqual(set(table["状态"]), {"已排程"})

        infeasible = maintenance.plan_maintenance_milp(
            [(1, 3), (2, 4)], crews=["班组A"], switching_steps=1)
        self.assertFalse(infeasible["ok"])
        self.assertIn("检修 MILP 失败", infeasible["message"])

    def test_plan_maintenance_shift_respects_skills_and_shift_bounds(self):
        res = self._assert_ok(maintenance.plan_maintenance_shift(
            [(2, 5), (6, 8)], crews=["班组A", "班组B"], max_shift=2,
            switching_steps=1, cost_per_task=10, outage_mw=2, outage_price=3,
            crew_skills={"班组A": ["高压", "低压"], "班组B": ["低压"]},
            task_skills=["高压", "低压"], task_priorities=[2, 1]), "shift")
        table, stats = res["table"], res["stats"]
        self.assertEqual(stats["任务数"], 2)
        self.assertEqual(stats["检修成本(元)"], 20.0)
        self.assertEqual(stats["停电损失(元)"], 30.0)
        self.assertEqual(stats["技能匹配"], "是")
        self.assertEqual(stats["操作票校验"], "通过")
        rows = table.set_index("任务")
        self.assertEqual(rows.at["M1", "班组"], "班组A")
        for task, (start, end) in {"M1": (2, 5), "M2": (6, 8)}.items():
            row = rows.loc[task]
            self.assertEqual(row["原开始"], start)
            self.assertEqual(row["结束(步)"] - row["开始(步)"], end - start)
            self.assertGreaterEqual(row["平移(步)"], 0)
            self.assertLessEqual(row["平移(步)"], 2)
            self.assertEqual(row["状态"], "已排程")

    def test_maintenance_skill_helpers(self):
        self.assertEqual(_split_skill(("高压", 2)), ("高压", 2.0))
        self.assertEqual(_split_skill("低压:1.5"), ("低压", 1.5))
        self.assertEqual(_split_skill("低压:bad"), ("低压", 1.0))
        self.assertEqual(_split_skill(" 高压 "), ("高压", 1.0))
        self.assertEqual(_split_skill(["低压", "2"]), ("低压", 2.0))

        self.assertIsNone(_crew_level(None, "高压"))
        self.assertEqual(_crew_level({"高压": 2}, "高压"), 2.0)
        self.assertIsNone(_crew_level({"高压": 2}, "低压"))
        self.assertEqual(_crew_level(["高压:3", "低压:1"], "高压"), 3.0)
        self.assertIsNone(_crew_level(["低压:1"], "高压"))

        ind = {"crew": "班组A", "skills": {"高压": 1}}
        self.assertEqual(_effective_skills(ind), {"高压": 1})
        self.assertEqual(_effective_skills(ind, {"班组A": ["高压:2", "低压:1"]},
                                           True, "max"),
                         {"高压": 2.0, "低压": 1.0})
        self.assertEqual(_effective_skills(ind, {"班组A": {"高压": 2}},
                                           True, "crew"), {"高压": 2.0})
        self.assertEqual(_effective_skills(ind, {"班组A": {"高压": 2}},
                                           True, "individual"), {"高压": 1})
        self.assertEqual(_effective_skills(ind, {"班组A": []}, True, "max"),
                         {"高压": 1})
        self.assertEqual(_effective_skills(ind, None, True, "max"),
                         {"高压": 1})

    def test_validate_advanced_options_accepts_full_configuration(self):
        self.assertEqual(normalize_windows([(1.9, 3.2), ["4", "7"]]),
                         [(1, 3), (4, 7)])
        self.assertEqual(normalize_crews([" 班组A ", "", "班组B"]),
                         ["班组A", "班组B"])
        self.assertEqual(normalize_crews(None), ["班组A", "班组B"])
        result = validate_advanced_options(
            crews=["班组A", "班组B"], day_length=12, days=2, switching_steps=1,
            max_shift=1, handover_slots=1, handover_helper_count=1,
            handover_joint=True, handover_helper_limit=2,
            headcount={"班组A": 2}, crew_hours={"班组A": 10},
            crew_shifts={"班组A": [(0, 6)]},
            crew_rotations=[{"班组A": [(0, 6)]}],
            crew_vacation={"班组A": [1]},
            crew_vacation_days={"班组A": [1]},
            crew_partial_vacation={"班组A": [(0, 1, 2), (1, 3, 4)]},
            individual_shifts={"张三": [(0, 6)]},
            individual_leave={"张三": [(0, 1, 2), (1, 3, 4), 5]},
            crew_available={"班组A": [0, 1, 2]},
            max_consecutive_days=2, min_rest_days=1, min_rest_steps=1)
        self.assertIsNone(result)

    def test_validate_advanced_options_rejects_invalid_advanced_values(self):
        cases = [
            ({"day_length": 0}, "每日长度 不能小于 1"),
            ({"days": 0}, "排班天数 不能小于 1"),
            ({"switching_steps": -1}, "切换步数 不能小于 0"),
            ({"max_shift": -1}, "最大平移 不能小于 0"),
            ({"handover_slots": -1}, "交接班步数 不能小于 0"),
            ({"day_length": 12, "handover_slots": 13},
             "交接班步数不能超过每日长度"),
            ({"handover_joint": True, "handover_slots": 1,
              "handover_helper_count": 3, "handover_helper_limit": 2},
             "超过可用协助数"),
            ({"headcount": "bad"}, "班组人数上限必须是字典"),
            ({"headcount": {"班组A": 0}}, "人数上限必须为正整数"),
            ({"headcount": {"班组A": 1.5}}, "人数上限必须为正整数"),
            ({"headcount": {"班组A": "x"}}, "人数上限不是数值"),
            ({"crew_hours": "bad"}, "班组工时上限必须是字典"),
            ({"crew_hours": {"班组A": "x"}}, "工时上限不是数值"),
            ({"crew_hours": {"班组A": 0}}, "工时上限必须大于 0"),
            ({"crew_shifts": "bad"}, "班次必须是字典"),
            ({"crew_shifts": {"班组A": [(9, 3)]}},
             "开始时间必须早于结束时间"),
            ({"day_length": 12, "crew_shifts": {"班组A": [(0, 13)]}},
             "超出当日长度 12"),
            ({"crew_shifts": {"班组A": "bad"}}, "必须是区间列表"),
            ({"crew_rotations": "bad"}, "轮班模式必须是按天排列的列表"),
            ({"crew_rotations": ["bad"]}, "轮班模式第 1 天必须是字典"),
            ({"day_length": 12, "crew_rotations": [{"班组A": [(0, 13)]}]},
             "超出当日长度 12"),
            ({"crew_vacation": "bad"}, "班组休假时段必须是字典"),
            ({"crew_vacation": {"班组A": "bad"}}, "休假时段必须是列表"),
            ({"crew_vacation": {"班组A": [-1]}}, "不能小于 0"),
            ({"crew_vacation_days": "bad"}, "班组休假天必须是字典"),
            ({"crew_vacation_days": {"班组A": "bad"}}, "休假天必须是列表"),
            ({"crew_partial_vacation": "bad"}, "班组部分日休假必须是字典"),
            ({"crew_partial_vacation": {"班组A": "bad"}},
             "部分日休假必须是列表"),
            ({"crew_partial_vacation": {"班组A": [(0,)]}},
             "部分日休假条目格式错误"),
            ({"days": 2, "crew_partial_vacation": {"班组A": [(2, 0, 1)]}},
             "部分日休假天超出排班天数"),
            ({"crew_partial_vacation": {"班组A": [(0, 5, 5)]}},
             "开始时间必须早于结束时间"),
            ({"individual_shifts": "bad"}, "个人班次必须是字典"),
            ({"day_length": 12, "individual_shifts": {"张三": [(0, 13)]}},
             "超出当日长度 12"),
            ({"individual_leave": "bad"}, "个人休假必须是字典"),
            ({"individual_leave": {"张三": "bad"}},
             "个人 张三 休假必须是列表"),
            ({"days": 2, "individual_leave": {"张三": [(2, 0, 1)]}},
             "个人 张三 休假天超出排班天数"),
            ({"individual_leave": {"张三": [(0, 0)]}},
             "开始时间必须早于结束时间"),
            ({"individual_leave": {"张三": [-1]}}, "不能小于 0"),
            ({"crew_available": "bad"}, "班组可用时段必须是字典"),
            ({"crew_available": {"班组A": "bad"}},
             "班组 班组A 可用时段必须是列表"),
            ({"crew_available": {"班组A": [-1]}}, "不能小于 0"),
            ({"max_consecutive_days": -1}, "连续班次上限 不能小于 0"),
            ({"min_rest_days": -1}, "最小休息间隔 不能小于 0"),
            ({"min_rest_steps": -1}, "最小休息步数 不能小于 0"),
            ({"switching_steps": "x"}, "切换步数 必须是整数"),
        ]
        for kwargs, needle in cases:
            with self.subTest(needle=needle):
                with self.assertRaises(MaintenanceInputError) as ctx:
                    validate_advanced_options(crews=["班组A"], **kwargs)
                self.assertIn(needle, str(ctx.exception))

    def test_ops_slots_task_skills_capacity_and_precedence(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(2, 4), (5, 7)], crews=["班组A", "班组B"],
            crew_skills={"班组A": {"高压": 2, "低压": 1},
                         "班组B": {"低压": 2}},
            task_skills=["高压:2", "低压:1"],
            headcount={"班组A": 1, "班组B": 1},
            crew_hours={"班组A": 10, "班组B": 10}), "slots-skills")
        table, stats = res["table"], res["stats"]
        self.assertEqual(stats["任务数"], 2)
        self.assertEqual(stats["工序数"], 6)
        self.assertEqual(stats["时段数"], 14)
        self.assertEqual(stats["人数上限"], "已启用")
        self.assertEqual(stats["技能匹配"], "是")
        self.assertEqual(stats["先后校验"], "通过")
        self.assertEqual(set(table["先后校验"]), {"通过"})
        self.assertEqual(set(self._assert_task_precedence(table, "M1")["班组"]),
                         {"班组A"})
        self._assert_task_precedence(table, "M2")
        for crew in ("班组A", "班组B"):
            self.assertLessEqual(self._max_concurrency(table, crew), 1)
            self.assertLessEqual(self._crew_hours(table).get(crew, 0), 10)

    def test_ops_slots_op_skills_and_task_skill_fallback(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], crews=["班组A", "班组B"],
            crew_skills={"班组A": {"高压": 2}, "班组B": {"高压": 1}},
            op_skills=["高压:2", "高压:1"], task_skills=["高压:2"]),
            "slots-op-skills")
        table, stats = res["table"], res["stats"]
        self.assertEqual(stats["工序数"], 3)
        self.assertEqual(stats["技能匹配"], "是")
        rows = self._assert_task_precedence(table, "M1")
        self.assertEqual(set(rows.loc[["停电", "送电"], "班组"]), {"班组A"})
        self.assertEqual(rows.at["检修", "结束"] - rows.at["检修", "开始"], 2)

    def test_ops_slots_skill_combos_require_all_skill_levels(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], crews=["班组A", "班组B"],
            crew_skills={"班组A": {"高压": 2, "低压": 2},
                         "班组B": {"低压": 2}},
            skill_combos=[["高压:2", "低压:1"]] * 3), "slots-combos")
        self.assertEqual(res["stats"]["技能匹配"], "是")
        self.assertEqual(len(res["table"]), 3)
        self.assertEqual(set(res["table"]["班组"]), {"班组A"})
        self._assert_task_precedence(res["table"], "M1")

    def test_ops_slots_availability_rotations_and_partial_vacation(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], crews=["班组A", "班组B"], day_length=6, days=2,
            crew_shifts={"班组A": [(0, 6)], "班组B": [(1, 4)]},
            crew_rotations=[
                {"班组A": [(0, 6)], "班组B": [(1, 2)]},
                {"班组A": [(0, 6)], "班组B": [(1, 2)]},
            ],
            crew_available={"班组A": list(range(10)),
                            "班组B": list(range(10))},
            crew_vacation={"班组A": [9], "班组B": [1]},
            crew_vacation_days={"班组A": [1], "班组B": [0]},
            crew_partial_vacation={"班组A": [(0, 0, 1)],
                                   "班组B": [(0, 1, 2)]}), "slots-availability")
        stats = res["stats"]
        self.assertEqual(stats["时段数"], 10)
        self.assertEqual(stats["班次/休假"], "已启用")
        self.assertEqual(stats["多日班次"], "2天")
        self.assertEqual(stats["轮班模式"], "已启用")
        self.assertEqual(stats["部分日休假"], "已启用")
        self.assertEqual(set(res["table"]["班组"]), {"班组A"})
        self._assert_task_precedence(res["table"], "M1")

    def test_ops_slots_staff_and_skill_pools(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], crews=["班组A", "班组B"],
            crew_staff={"班组A": 2, "班组B": 2}, op_staff=[1, 2, 1],
            crew_skill_staff={"班组A": {"高压": 1}, "班组B": {"高压": 1}},
            op_skill_counts=[{"高压": 1}, {"高压": 1}, {"高压": 1}]),
            "slots-staff")
        stats = res["stats"]
        self.assertEqual(stats["人员数量"], "已启用")
        self.assertEqual(stats["按技能人员池"], "已启用")
        self.assertEqual(stats["技能匹配"], "未启用")
        self.assertEqual(len(res["table"]), 3)
        self._assert_task_precedence(res["table"], "M1")

    def test_ops_slots_rest_and_consecutive_limits(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3), (13, 15)], crews=["班组A", "班组B"], day_length=12,
            days=2, max_consecutive_days=2, min_rest_days=1,
            min_rest_steps=2), "slots-rest")
        stats = res["stats"]
        self.assertEqual(stats["时段数"], 22)
        self.assertEqual(stats["连续班次上限(天)"], 2)
        self.assertEqual(stats["最小休息间隔(天)"], 1)
        self.assertEqual(stats["最小休息(小时)"], 2)
        day1 = set(self._assert_task_precedence(res["table"], "M1")["班组"])
        day2 = set(self._assert_task_precedence(res["table"], "M2")["班组"])
        self.assertTrue(day1)
        self.assertTrue(day2)
        self.assertTrue(day1.isdisjoint(day2))

    def test_ops_slots_handover_hard_and_merged_window(self):
        base = dict(crews=["班组A", "班组B"], handover_slots=1,
                    crew_shifts={"班组A": [(0, 3), (3, 8)],
                                 "班组B": [(0, 8)]})
        raw = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], handover_hard=True, **base), "slots-handover-raw")
        self.assertEqual(raw["stats"]["交接班硬约束"], "是")
        self.assertEqual(raw["stats"]["交接班合并窗口"], "否")
        self.assertEqual(raw["stats"]["交接班检查项数"], 3)
        self.assertEqual(raw["stats"]["交接班检查(需交接工序数)"], 0)
        self.assertEqual(set(raw["handover_check"]["交接班"]), {"否"})

        merged = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 3)], handover_hard=True, handover_merge=True,
            handover_items=["安全确认", "签字确认"], **base),
            "slots-handover-merged")
        self.assertEqual(merged["stats"]["交接班合并窗口"], "是")
        self.assertEqual(merged["stats"]["交接班检查项数"], 2)
        self.assertEqual(merged["stats"]["交接班检查(需交接工序数)"], 0)
        self.assertEqual(len(merged["handover_check"]), 3)
        self.assertEqual(set(merged["handover_check"]["检查项"]), {"无"})

    def test_ops_slots_handover_joint_allocates_helper_crew(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_slots(
            [(1, 5)], crews=["班组A", "班组B"],
            crew_skills={"班组A": {"高压": 2}, "班组B": {"低压": 2}},
            task_skills=["高压:2"],
            crew_shifts={"班组A": [(0, 3), (3, 8)],
                         "班组B": [(0, 8)]},
            handover_hard=True, handover_joint=True, handover_slots=1),
            "slots-handover-joint")
        stats, table = res["stats"], res["table"]
        self.assertEqual(stats["交接双方在场"], "是")
        self.assertEqual(stats["交接双班组资源变量"], "已启用")
        self.assertEqual(stats["交接班硬约束"], "是")
        self.assertEqual(stats["交接双班组占用"], 1)
        self.assertEqual(stats["交接班检查(需交接工序数)"], 1)
        self.assertEqual(stats["交接交叠占用矩阵行数"], 1)
        self.assertEqual(set(table["班组"]), {"班组A"})
        check = res["handover_check"].set_index("工序")
        self.assertEqual(check.at["检修", "交接班"], "是")
        self.assertEqual(check.at["停电", "交接班"], "否")
        self.assertEqual(check.at["送电", "交接班"], "否")
        alloc = res["handover_allocation"]
        self.assertEqual(len(alloc), 1)
        self.assertEqual((alloc.iloc[0]["主班组"], alloc.iloc[0]["协助班组"]),
                         ("班组A", "班组B"))
        self.assertEqual(alloc.iloc[0]["交接边界"], 3)
        self.assertEqual(alloc.iloc[0]["交接时段"], "3-4")
        occupancy = res["handover_occupancy"]
        self.assertEqual(len(occupancy), 1)
        self.assertEqual(occupancy.iloc[0]["时段"], 3)
        self.assertEqual(occupancy.iloc[0]["班组A"], 1.0)
        self.assertEqual(occupancy.iloc[0]["班组B"], 1.0)

    def test_individuals_success_with_inheritance_helpers_and_leave(self):
        individuals = [
            {"name": "张三", "crew": "班组A", "skills": {"高压": 1}},
            {"name": "李四", "crew": "班组B", "skills": {"低压": 2}},
        ]
        res = self._assert_ok(maintenance.plan_maintenance_ops_individuals(
            [(1, 5)], individuals,
            individual_shifts={"张三": [(0, 3), (3, 8)],
                               "李四": [(0, 8)]},
            skill_combos=[["高压:2"]] * 3,
            crew_skills={"班组A": {"高压": 2},
                         "班组B": ["低压:2"]},
            inherit_crew_skills=True, inherit_mode="max",
            handover_joint=True, handover_slots=1,
            helper_required_skills={
                "默认": ["低压:1"], "边界:3": ["低压:2"],
                "3": ["低压:1"], "工序:检修": ["低压:2"],
                "班组:班组A": ["低压:1"], "班组:班组B": ["低压:1"],
                "任务:M1": ["低压:1"], "其他": ["低压:1"],
            },
            main_required_skills={
                "默认": ["高压:2"], "班组:班组A": ["高压:2"],
                "边界:3": ["高压:2"], "工序:检修": ["高压:2"],
                "任务:M1": ["高压:2"],
            },
            helper_costs={"李四": 5.0},
            individual_leave={"张三": [(0, 0, 1), (9, 10)], "李四": [11]},
            headcount={"班组A": 1, "班组B": 1},
            crew_hours={"班组A": 10, "班组B": 10},
            op_skill_counts=[{"高压": 1}] * 3,
            op_staff=[1, 1, 1]), "individuals")
        stats, table = res["stats"], res["table"]
        self.assertEqual(stats["个人级排班"], "已启用")
        self.assertEqual(stats["技能匹配"], "是")
        self.assertEqual(stats["个人请假"], "已启用")
        self.assertEqual(stats["技能继承班组"], "是")
        self.assertEqual(stats["独立个人班次"], "已启用")
        self.assertEqual(stats["技能继承策略"], "max")
        self.assertEqual(stats["技能规则分层"], "边界/工序/班组/任务/全局")
        self.assertEqual(stats["协助变量数"], 1)
        self.assertEqual(stats["协助技能要求"], 8)
        self.assertEqual(stats["主人员技能要求"], 5)
        self.assertEqual(stats["协助成本权重"], "自动")
        self.assertEqual(stats["跨班工序数"], 1)
        self.assertEqual(stats["候选跨班数"], 1)
        self.assertEqual(stats["交接协助缺口"], 0)
        self.assertEqual(stats["个人级交接协助工序"], 1)
        self.assertEqual(stats["人员占用矩阵行数"], 6)
        self.assertEqual(stats["协助分配行数"], 1)
        self.assertEqual(stats["交接协助占用矩阵行数"], 1)
        self.assertEqual(set(table["人员"]), {"张三"})
        self.assertEqual(set(table["班组"]), {"班组A"})
        self._assert_task_precedence(table, "M1")
        alloc = res["handover_allocation"]
        self.assertEqual(len(alloc), 1)
        self.assertEqual((alloc.iloc[0]["任务"], alloc.iloc[0]["工序"],
                          alloc.iloc[0]["主人员"], alloc.iloc[0]["协助人员"]),
                         ("M1", "检修", "张三", "李四"))
        self.assertEqual(alloc.iloc[0]["交接边界"], 3)
        self.assertEqual(alloc.iloc[0]["占用步数"], 1)
        self.assertEqual(len(res["crossing"]), 1)
        self.assertEqual(res["crossing"][0]["主人员"], "张三")
        self.assertEqual(res["crossing"][0]["b"], 3)
        self.assertEqual(len(res["handover_occupancy"]), 1)

    def test_two_stage_without_crossing_returns_stage1(self):
        res = self._assert_ok(
            maintenance.plan_maintenance_ops_individuals_two_stage(
                [(1, 3)],
                [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}},
                 {"name": "李四", "crew": "班组B", "skills": {"低压": 2}}]),
            "two-stage")
        self.assertEqual(res["stage"], "stage1")
        self.assertEqual(res["stats"]["两阶段协助"], "无需协助")
        self.assertEqual(res["stats"]["协助变量数"], 0)
        self.assertEqual(len(res["table"]), 3)

    def test_ops_multi_returns_success_with_skill_assignment(self):
        res = self._assert_ok(maintenance.plan_maintenance_ops_multi(
            [(1, 3), (4, 6)], crews=["班组A", "班组B"],
            crew_skills={"班组A": {"高压": 2, "低压": 1},
                         "班组B": {"高压": 1, "低压": 2}},
            op_skills=["高压:2", "高压:1", "高压:2", "低压:2", "高压:1"],
            task_skills=["高压:2", "低压:2"], task_priorities=[2, 1],
            max_shift=1, switching_steps=1, cost_per_task=10,
            outage_mw=2, outage_price=3,
            crew_hours={"班组A": 8, "班组B": 8}), "multi")
        table, stats = res["table"], res["stats"]
        self.assertTrue({"ok", "table", "stats"}.issubset(res))
        self.assertTrue({"任务", "工序", "班组", "开始", "结束", "技能",
                         "先后校验"}.issubset(table.columns))
        self.assertEqual(stats["任务数"], 2)
        self.assertEqual(stats["工序数"], 6)
        self.assertEqual(stats["班组数"], 2)
        self.assertEqual(stats["技能匹配"], "是")
        self.assertEqual(stats["检修成本(元)"], 20.0)
        self.assertEqual(stats["停电损失(元)"], 24.0)
        self.assertEqual(stats["先后校验"], "通过")
        self.assertEqual(set(table["先后校验"]), {"通过"})
        rows1 = self._assert_task_precedence(table, "M1")
        rows2 = self._assert_task_precedence(table, "M2")
        self.assertEqual(set(rows1.loc[["停电", "送电"], "班组"]), {"班组A"})
        self.assertEqual(set(rows2.loc[["停电", "送电"], "班组"]), {"班组B"})
        self.assertEqual(rows1.at["停电", "技能"], "高压:2")
        self.assertEqual(rows1.at["检修", "技能"], "高压:1")
        self.assertEqual(rows2.at["停电", "技能"], "低压:2")
        self.assertEqual(rows2.at["检修", "技能"], "高压:1")
        self.assertEqual(rows2.at["送电", "技能"], "低压:2")
        for _, row in table[table["工序"] == "停电"].iterrows():
            original = 1 if row["任务"] == "M1" else 4
            self.assertGreaterEqual(row["开始"], original)
            self.assertLessEqual(row["开始"], original + 1)
        for crew in ("班组A", "班组B"):
            self.assertLessEqual(self._crew_hours(table).get(crew, 0), 8)

        plain = self._assert_ok(maintenance.plan_maintenance_ops_multi(
            [(1, 3)], crews=["班组A", "班组B"], switching_steps=1),
            "multi-plain")
        self.assertEqual(plain["stats"]["技能匹配"], "未启用")
        self.assertEqual(len(plain["table"]), 3)
        self._assert_task_precedence(plain["table"], "M1")


if __name__ == "__main__":
    unittest.main()
