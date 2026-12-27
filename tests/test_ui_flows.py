# -*- coding: utf-8 -*-
"""界面流程回归：打开工程、运行潮流、切换短路并运行。"""
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from streamlit.testing.v1 import AppTest


class UIFlowTest(unittest.TestCase):
    def _app(self):
        at = AppTest.from_file(os.path.join(BASE, "ui", "app.py"), default_timeout=600)
        at.run()
        self.assertFalse(list(at.exception), [e.value for e in at.exception])
        return at

    def _open(self, at, name):
        at.selectbox(key="sel_project").select(name).run()
        btn = [b for b in at.button if b.label == "打开"]
        self.assertTrue(btn)
        btn[0].click().run()
        self.assertFalse(list(at.exception), [e.value for e in at.exception])

    def test_open_project_and_run_loadflow(self):
        at = self._app()
        self._open(at, "示例工程 - IEEE 9 节点")
        btn = [b for b in at.button if "运行当前算例" in b.label]
        self.assertTrue(btn)
        btn[0].click().run()
        self.assertFalse(list(at.exception), [e.value for e in at.exception])
        res = at.session_state["result"]
        self.assertTrue(res["ok"], res.get("message"))
        self.assertEqual(res["calc"], "loadflow")
        summary = at.session_state["summary"]
        self.assertIsNotNone(summary)
        self.assertLessEqual(abs(float(summary["网损(MW)"]) - 4.9547), 5e-3)

    def test_export_csv_and_json(self):
        at = self._app()
        self._open(at, "示例工程 - IEEE 9 节点")
        for label, session_key in (("导出 CSV 工程包", "csv_zip"),
                                   ("导出 pandapower JSON", "json_path")):
            btn = [b for b in at.button if label in b.label]
            self.assertTrue(btn, label)
            btn[0].click().run()
            self.assertFalse(list(at.exception), [e.value for e in at.exception])
            path = at.session_state.get(session_key)
            self.assertIsNotNone(path)
            self.assertTrue(os.path.exists(path), path)

    def test_log_panel_available(self):
        at = self._app()
        self._open(at, "示例工程 - IEEE 9 节点")
        self.assertIsNotNone(at.text_input(key="log_query"))
        self.assertIsNotNone(at.selectbox(key="log_level"))
        self.assertIsNotNone(at.text_input(key="log_event"))
        self.assertIsNotNone(at.text_input(key="log_rid"))
        self.assertFalse(list(at.exception), [e.value for e in at.exception])

    def test_optional_access_token_gate(self):
        old = os.environ.get("PFBENCH_UI_ACCESS_TOKEN")
        os.environ["PFBENCH_UI_ACCESS_TOKEN"] = "test-access-token"
        try:
            at = AppTest.from_file(os.path.join(BASE, "ui", "app.py"), default_timeout=600)
            at.run()
            self.assertFalse(list(at.exception), [e.value for e in at.exception])
            self.assertIsNotNone(at.text_input(key="ui_access_token"))
            self.assertIsNone(at.selectbox(key="sel_project") if at.selectbox else None)
            at.text_input(key="ui_access_token").set_value("wrong").run()
            login = [b for b in at.button if b.label == "进入系统"]
            login[0].click().run()
            self.assertFalse(list(at.exception), [e.value for e in at.exception])
            self.assertIsNotNone(at.text_input(key="ui_access_token"))
            at.text_input(key="ui_access_token").set_value("test-access-token").run()
            login = [b for b in at.button if b.label == "进入系统"]
            login[0].click().run()
            self.assertFalse(list(at.exception), [e.value for e in at.exception])
            self.assertIsNotNone(at.selectbox(key="sel_project"))
        finally:
            if old is None:
                os.environ.pop("PFBENCH_UI_ACCESS_TOKEN", None)
            else:
                os.environ["PFBENCH_UI_ACCESS_TOKEN"] = old

    def test_multiuser_login_and_logout(self):
        import tempfile

        from pfbench import auth

        old = {k: os.environ.get(k) for k in ("PFBENCH_AUTH_REQUIRED", "PFBENCH_USERS_FILE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PFBENCH_USERS_FILE"] = str(Path(tmp) / "users.json")
                os.environ["PFBENCH_AUTH_REQUIRED"] = "1"
                auth.create_user("alice", "password123", role="admin")
                at = AppTest.from_file(os.path.join(BASE, "ui", "app.py"), default_timeout=600)
                at.run()
                self.assertFalse(list(at.exception), [e.value for e in at.exception])
                self.assertIsNotNone(at.text_input(key="login_user"))
                at.text_input(key="login_user").set_value("alice")
                at.text_input(key="login_pass").set_value("password123")
                login = [b for b in at.button if b.label == "登录"]
                self.assertTrue(login)
                login[0].click().run()
                self.assertFalse(list(at.exception), [e.value for e in at.exception])
                self.assertIsNotNone(at.selectbox(key="sel_project"))
                logout = [b for b in at.button if b.label == "退出登录"]
                self.assertTrue(logout)
                logout[0].click().run()
                self.assertFalse(list(at.exception), [e.value for e in at.exception])
                self.assertIsNotNone(at.text_input(key="login_user"))
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_viewer_role_is_read_only(self):
        import tempfile

        from pfbench import auth

        old = {k: os.environ.get(k) for k in ("PFBENCH_AUTH_REQUIRED", "PFBENCH_USERS_FILE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PFBENCH_USERS_FILE"] = str(Path(tmp) / "users.json")
                os.environ["PFBENCH_AUTH_REQUIRED"] = "1"
                auth.create_user("viewer", "password123", role="viewer")
                at = AppTest.from_file(os.path.join(BASE, "ui", "app.py"), default_timeout=600)
                at.run()
                at.text_input(key="login_user").set_value("viewer")
                at.text_input(key="login_pass").set_value("password123")
                login = [b for b in at.button if b.label == "登录"]
                self.assertTrue(login)
                login[0].click().run()
                self.assertFalse(list(at.exception), [e.value for e in at.exception])
                self._open(at, "示例工程 - IEEE 9 节点")
                create = [b for b in at.button if b.label == "创建工程"]
                self.assertTrue(create)
                self.assertTrue(create[0].disabled)
                save = [b for b in at.button if "保存工程" in b.label]
                self.assertTrue(save)
                self.assertTrue(save[0].disabled)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_switch_to_shortcircuit_and_run(self):
        at = self._app()
        self._open(at, "示例工程 - IEEE 9 节点")
        at.selectbox(key="calc_type").select("短路计算").run()
        self.assertFalse(list(at.exception), [e.value for e in at.exception])
        btn = [b for b in at.button if "开始计算" in b.label]
        self.assertTrue(btn)
        btn[0].click().run()
        self.assertFalse(list(at.exception), [e.value for e in at.exception])
        res = at.session_state["result"]
        self.assertTrue(res["ok"], res.get("message"))
        self.assertEqual(res["calc"], "shortcircuit")


if __name__ == "__main__":
    unittest.main()
