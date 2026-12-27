# -*- coding: utf-8 -*-
"""工程化回归：接口拆分、输入校验、结构化错误与日志。"""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench.core import Project, ProjectLoadError, ProjectSaveError, WORKSPACE
from pfbench import certificates, engine, maintenance, solver_adapter
from pfbench.logging_utils import (get_logger, log_event, request_scope,
                                    search_logs, setup_logging)
from ui import parsers


class EngineeringTest(unittest.TestCase):
    def test_certificate_interface(self):
        self.assertTrue(callable(certificates.kkt_certificate))
        self.assertTrue(callable(certificates.milp_relaxation_certificate))
        self.assertTrue(callable(certificates._kkt))
        self.assertAlmostEqual(certificates._mip_gap(type("R", (), {"mip_gap": 0.25})()), 0.25)

    def test_engine_returns_structured_error(self):
        p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        with self.assertLogs("pfbench.engine", level="ERROR"):
            res = engine.run_calculation(p.net, {**p.case, "calc": "unknown_method"})
        self.assertFalse(res["ok"])
        self.assertIn("未知计算类型", res["message"])
        self.assertTrue(res["detail"])

    def test_project_load_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectLoadError):
                    Project.load(Path(tmp))
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectLoadError):
                    Project.load(Path(tmp) / "missing")

    def test_project_save_error(self):
        p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectSaveError):
                    p.save(blocker / "project")

    def test_project_atomic_save_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "proj"
            p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
            p.save(d)
            meta = json.loads((d / "project.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["schema_version"], 2)
            self.assertTrue(meta.get("net_sha256"))
            self.assertTrue(meta.get("generation"))
            p.name = "第一版"
            p.save(d)
            p.name = "第二版"
            p.save(d)
            self.assertTrue((d / "net.json.bak").exists())
            self.assertTrue((d / "project.json.bak").exists())
            (d / "net.json").write_text("corrupt", encoding="utf-8")
            with self.assertLogs("pfbench.core", level="WARNING"):
                q = Project.load(d)
            self.assertEqual(q.name, "第一版")
            self.assertTrue(any(x.name.startswith("net.json.corrupt-") for x in d.iterdir()))

    def test_project_v1_metadata_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "proj"
            p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
            p.save(d)
            meta = json.loads((d / "project.json").read_text(encoding="utf-8"))
            for key in ("schema_version", "net_sha256", "generation"):
                meta.pop(key, None)
            (d / "project.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            q = Project.load(d)
            self.assertEqual(q.name, "示例工程 - IEEE 9 节点")

    def test_project_save_rolls_back_on_replace_failure(self):
        import pfbench.core as core
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "proj"
            p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
            p.name = "原始"
            p.save(d)
            original = core.os.replace
            failed = {"once": False}

            def flaky(src, dst):
                if Path(dst) == d / "project.json" and not failed["once"]:
                    failed["once"] = True
                    raise OSError("injected replace failure")
                return original(src, dst)

            p.name = "不应提交"
            with mock.patch("pfbench.core.os.replace", side_effect=flaky):
                with self.assertLogs("pfbench.core", level="ERROR"):
                    with self.assertRaises(ProjectSaveError):
                        p.save(d)
            self.assertEqual(Project.load(d).name, "原始")

    def test_all_maintenance_entry_validation(self):
        entries = [
            (maintenance.plan_maintenance, "基础排程"),
            (maintenance.plan_maintenance_milp, "MILP 排程"),
            (maintenance.plan_maintenance_shift, "平移排程"),
            (maintenance.plan_maintenance_ops, "操作票"),
            (maintenance.plan_maintenance_ops_multi, "跨班组多技能"),
            (maintenance.plan_maintenance_ops_slots, "分时人数"),
        ]
        for fn, label in entries:
            with self.subTest(fn=label, case="bad_window"):
                with self.assertLogs("pfbench.maintenance", level="WARNING"):
                    r = fn([(5, 5)])
                self.assertFalse(r.get("ok"), label)
                self.assertIn("输入无效", r.get("message", ""))
            with self.subTest(fn=label, case="dup_crews"):
                with self.assertLogs("pfbench.maintenance", level="WARNING"):
                    r = fn([(9, 11)], crews=["班组A", "班组A"])
                self.assertFalse(r.get("ok"), label)
                self.assertIn("班组名称不能重复", r.get("message", ""))
        with self.subTest(fn="two_stage", case="bad_window"):
            with self.assertLogs("pfbench.maintenance", level="WARNING"):
                r = maintenance.plan_maintenance_ops_individuals_two_stage(
                    [(5, 5)], [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}}])
            self.assertFalse(r.get("ok"))
            self.assertIn("输入无效", r.get("message", ""))

    def test_maintenance_advanced_validation(self):
        cases = [
            (maintenance.plan_maintenance_ops_slots, dict(
                windows=[(10, 14)], crews=["班组A", "班组B"], handover_joint=True,
                handover_slots=1, handover_helper_count=2), "超过可用协助数"),
            (maintenance.plan_maintenance_ops_slots, dict(
                windows=[(10, 14)], crews=["班组A", "班组B"],
                crew_shifts={"班组A": [(12, 8)]}), "开始时间必须早于结束时间"),
            (maintenance.plan_maintenance_ops_slots, dict(
                windows=[(10, 14)], crews=["班组A", "班组B"], days=1,
                crew_vacation_days={"班组A": [2]}), "超出排班天数"),
            (maintenance.plan_maintenance_ops_slots, dict(
                windows=[(10, 14)], crews=["班组A", "班组B"],
                headcount={"班组A": 0}), "人数上限必须为正整数"),
            (maintenance.plan_maintenance_ops_multi, dict(
                windows=[(9, 11)], crew_hours={"班组A": 0}), "工时上限必须大于 0"),
        ]
        for fn, kw, msg in cases:
            with self.subTest(fn=fn.__name__, msg=msg):
                with self.assertLogs("pfbench.maintenance", level="WARNING"):
                    r = fn(**kw)
                self.assertFalse(r.get("ok"))
                self.assertIn(msg, r.get("message", ""))
        inds = [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}},
                {"name": "李四", "crew": "班组B", "skills": {"低压": 2}}]
        with self.subTest(case="individual_helper_limit"):
            with self.assertLogs("pfbench.maintenance", level="WARNING"):
                r = maintenance.plan_maintenance_ops_individuals(
                    [(10, 14)], inds, handover_joint=True, handover_slots=1,
                    handover_helper_count=2)
            self.assertFalse(r.get("ok"))
            self.assertIn("超过可用协助数", r.get("message", ""))
        with self.subTest(case="individual_bad_shift"):
            with self.assertLogs("pfbench.maintenance", level="WARNING"):
                r = maintenance.plan_maintenance_ops_individuals(
                    [(10, 14)], inds, individual_shifts={"张三": [(12, 8)]})
            self.assertFalse(r.get("ok"))
            self.assertIn("开始时间必须早于结束时间", r.get("message", ""))

    def test_maintenance_input_validation(self):
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r = maintenance.plan_maintenance_ops([(5, 5)])
        self.assertFalse(r["ok"])
        self.assertIn("输入无效", r["message"])
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r2 = maintenance.plan_maintenance_ops_individuals([(10, 14)], [])
        self.assertFalse(r2["ok"])
        self.assertIn("没有人员", r2["message"])
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r3 = maintenance.plan_maintenance_ops_individuals([(0, 0)],
                [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}}])
        self.assertFalse(r3["ok"])
        self.assertIn("开始时间必须早于结束时间", r3["message"])

    def test_policy_import_error(self):
        missing = str(Path(tempfile.gettempdir()) / "pfbench-missing-policy.json")
        with self.assertLogs("pfbench.solver_adapter", level="WARNING"):
            res = solver_adapter.import_solver_policy(missing, mode="merge")
        self.assertIn("_import", res)
        self.assertFalse(res["_import"]["ok"])
        self.assertIn("error", res["_import"])

    def test_ui_parser_interface(self):
        self.assertEqual(parsers._parse_windows("8-12,18-20"), [(8, 12), (18, 20)])
        self.assertIsNone(parsers._parse_windows("bad"))
        self.assertEqual(parsers._parse_list("1,2,3", 3), ["1", "2", "3"])
        inds = parsers._parse_individuals(
            "张三|班组A|高压:2,低压:2;李四|班组B|低压:2")
        self.assertEqual([x["name"] for x in inds], ["张三", "李四"])
        self.assertEqual(inds[0]["skills"]["高压"], 2.0)
        rules = parsers._parse_skill_reqs("默认=高压:1;边界:12=高压:2")
        self.assertIsInstance(rules, dict)
        self.assertIn("边界:12", rules)

    def test_structured_logging_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            text_path = Path(tmp) / "logs" / "pfbench.log"
            jsonl_path = Path(tmp) / "logs" / "pfbench.jsonl"
            try:
                logger = setup_logging(level="INFO", log_file=str(text_path),
                                       structured_log_file=str(jsonl_path), force=True)
                with request_scope("unit") as rid:
                    log_event("test", "INFO", "unit_event", "structured-log-test",
                              component="engineering", value=3)
                    for h in logger.handlers:
                        h.flush()
                    rows = search_logs(event="unit_event", request_id=rid,
                                       path=str(jsonl_path))
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["event"], "unit_event")
                    self.assertEqual(rows[0]["request_id"], rid)
                    self.assertEqual(rows[0]["component"], "engineering")
                    self.assertEqual(rows[0]["value"], 3)
                    found = search_logs(query="structured-log-test", level="INFO",
                                        logger="pfbench.test", path=str(jsonl_path))
                    self.assertEqual(len(found), 1)
                    self.assertEqual(search_logs(level="ERROR", path=str(jsonl_path)), [])
                    self.assertIn(rid, text_path.read_text(encoding="utf-8"))
            finally:
                setup_logging(log_file=None, structured_log_file=None, force=True)

    def test_remote_log_handler(self):
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(n).decode("utf-8")
                received.append({"auth": self.headers.get("Authorization"),
                                 "body": json.loads(body)})
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_address[1]}/logs"
        with tempfile.TemporaryDirectory() as tmp:
            try:
                logger = setup_logging(
                    level="INFO",
                    log_file=str(Path(tmp) / "pfbench.log"),
                    structured_log_file=str(Path(tmp) / "pfbench.jsonl"),
                    remote_log_url=url, remote_log_token="test-token", force=True)
                with request_scope("remote") as rid:
                    log_event("test", "INFO", "remote_event", "remote-log-test", value=7)
                    for h in logger.handlers:
                        h.flush()
                self.assertTrue(received)
                last = received[-1]
                self.assertEqual(last["auth"], "Bearer test-token")
                self.assertEqual(last["body"]["event"], "remote_event")
                self.assertEqual(last["body"]["request_id"], rid)
                self.assertEqual(last["body"]["value"], 7)
            finally:
                setup_logging(log_file=None, structured_log_file=None, force=True)
                server.shutdown()
                server.server_close()

    def test_log_receiver_roundtrip(self):
        import urllib.error
        import urllib.request
        from tools.log_receiver import make_server

        with tempfile.TemporaryDirectory() as tmp:
            srv = make_server("127.0.0.1", 0, "tok", Path(tmp) / "ingest.jsonl")
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                req = urllib.request.Request(
                    base + "/ingest", data=b'{"event":"receiver_test","value":3}',
                    headers={"Content-Type": "application/json",
                             "Authorization": "Bearer tok"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 202)
                with urllib.request.urlopen(base + "/health", timeout=5) as resp:
                    self.assertEqual(json.loads(resp.read())["received"], 1)
                with open(Path(tmp) / "ingest.jsonl", encoding="utf-8") as fh:
                    self.assertEqual(json.loads(fh.readline())["event"], "receiver_test")
                bad = urllib.request.Request(
                    base + "/ingest", data=b'{"event":"x"}',
                    headers={"Content-Type": "application/json",
                             "Authorization": "Bearer bad"}, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad, timeout=5)
                self.assertEqual(ctx.exception.code, 401)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_tls_log_receiver_roundtrip(self):
        import datetime as dt
        import ipaddress
        import logging
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        from pfbench.logging_utils import RemoteLogHandler
        from tools.log_receiver import make_server, wrap_tls

        with tempfile.TemporaryDirectory() as tmp:
            now = dt.datetime.now(dt.timezone.utc)
            ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
            ca_cert = (x509.CertificateBuilder()
                       .subject_name(ca_name).issuer_name(ca_name)
                       .public_key(ca_key.public_key())
                       .serial_number(x509.random_serial_number())
                       .not_valid_before(now - dt.timedelta(days=1))
                       .not_valid_after(now + dt.timedelta(days=30))
                       .add_extension(x509.BasicConstraints(ca=True, path_length=None),
                                      critical=True)
                       .sign(ca_key, hashes.SHA256()))
            leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
            leaf_cert = (x509.CertificateBuilder()
                         .subject_name(leaf_name).issuer_name(ca_name)
                         .public_key(leaf_key.public_key())
                         .serial_number(x509.random_serial_number())
                         .not_valid_before(now - dt.timedelta(days=1))
                         .not_valid_after(now + dt.timedelta(days=30))
                         .add_extension(x509.SubjectAlternativeName([
                             x509.DNSName("localhost"),
                             x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                             critical=False)
                         .sign(ca_key, hashes.SHA256()))
            ca_path = Path(tmp) / "ca.crt"
            cert_path = Path(tmp) / "server.crt"
            key_path = Path(tmp) / "server.key"
            ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
            cert_path.write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(leaf_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption()))
            srv = make_server("127.0.0.1", 0, "tok", Path(tmp) / "ingest.jsonl")
            wrap_tls(srv, cert_path, key_path)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                handler = RemoteLogHandler(
                    f"https://127.0.0.1:{srv.server_address[1]}/ingest",
                    token="tok", ca_file=str(ca_path))
                log = logging.getLogger("pfbench.tls_test")
                log.handlers = [handler]
                log.propagate = False
                log.setLevel(logging.INFO)
                log.info("tls receiver test", extra={"event": "tls_receiver_test"})
                handler.flush()
                handler.close()
                self.assertTrue((Path(tmp) / "ingest.jsonl").exists())
                line = (Path(tmp) / "ingest.jsonl").read_text(encoding="utf-8").strip()
                self.assertEqual(json.loads(line)["event"], "tls_receiver_test")
            finally:
                srv.shutdown()
                srv.server_close()

    def test_log_redaction_and_retention(self):
        import logging
        import time
        from pfbench.logging_utils import prune_old_logs

        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "pfbench.jsonl"
            logger = setup_logging(level="INFO", log_file=str(Path(tmp) / "pfbench.log"),
                                   structured_log_file=str(log_file), force=True)
            with request_scope("redact") as rid:
                log_event("test", "INFO", "redaction_test", "Bearer secret-token-value",
                          token="abc", password="p@ss", nested={"authorization": "xyz"})
                for h in logger.handlers:
                    h.flush()
            line = json.loads(log_file.read_text(encoding="utf-8").strip().splitlines()[-1])
            self.assertEqual(line["request_id"], rid)
            self.assertEqual(line["token"], "***")
            self.assertEqual(line["password"], "***")
            self.assertEqual(line["nested"]["authorization"], "***")
            self.assertNotIn("secret-token-value", line["message"])
            old = Path(tmp) / "pfbench.log.1"
            new = Path(tmp) / "pfbench.jsonl.1"
            old.write_text("old", encoding="utf-8")
            new.write_text("new", encoding="utf-8")
            old_time = time.time() - 40 * 86400
            os.utime(old, (old_time, old_time))
            removed = prune_old_logs(max_age_days=30, log_dir=Path(tmp))
            self.assertIn(str(old), removed)
            self.assertNotIn(str(new), removed)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            setup_logging(log_file=None, structured_log_file=None, force=True)

    def test_policy_rejection_fallback_and_migration_schema(self):
        from pfbench import solver_adapter as sa

        saved = {
            "path": sa._POLICY_PATH,
            "loaded": sa._POLICY_LOADED,
            "info": dict(sa._LOAD_INFO),
            "migration": dict(sa.MIGRATION_POLICY),
            "solver": dict(sa.SOLVER_POLICY),
            "projects": dict(sa.PROJECT_POLICIES),
            "cases": dict(sa.CASE_POLICIES),
            "chain": list(sa._MIGRATION_CHAIN),
        }
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sa._POLICY_PATH = str(Path(tmp) / "policy.json")
                sa._POLICY_LOADED = False
                sa.SOLVER_POLICY.clear()
                sa.SOLVER_POLICY.update({**sa._default_policy(), "prefer": "SCS"})
                sa.PROJECT_POLICIES.clear()
                sa.CASE_POLICIES.clear()
                sa.MIGRATION_POLICY.update({"checksum_mismatch": "reject"})
                sa.save_solver_policy()
                self.assertEqual(sa.load_solver_policy(force=True)["prefer"], "SCS")
                data = json.loads(Path(sa._POLICY_PATH).read_text(encoding="utf-8"))
                data["checksum"] = "0" * 64
                Path(sa._POLICY_PATH).write_text(
                    json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                fallback = sa.load_solver_policy(force=True)
                self.assertEqual(fallback["prefer"], "CLARABEL")
                self.assertEqual(sa.SOLVER_POLICY["prefer"], "CLARABEL")

                sa._POLICY_LOADED = False
                Path(sa._POLICY_PATH).write_text(
                    json.dumps({"prefer": "SCS", "fallback": "CLARABEL"}),
                    encoding="utf-8")
                sa.load_solver_policy(force=True)
                info = sa.get_policy_load_info()
                self.assertEqual(info["schema"], 3)
                self.assertEqual(info["schema_from"], 1)
                self.assertEqual(info["migrations"], ["1->2", "2->3"])
        finally:
            sa._POLICY_PATH = saved["path"]
            sa._POLICY_LOADED = saved["loaded"]
            sa._LOAD_INFO = saved["info"]
            sa.MIGRATION_POLICY.clear()
            sa.MIGRATION_POLICY.update(saved["migration"])
            sa.SOLVER_POLICY.clear()
            sa.SOLVER_POLICY.update(saved["solver"])
            sa.PROJECT_POLICIES.clear()
            sa.PROJECT_POLICIES.update(saved["projects"])
            sa.CASE_POLICIES.clear()
            sa.CASE_POLICIES.update(saved["cases"])
            sa._MIGRATION_CHAIN.clear()
            sa._MIGRATION_CHAIN.extend(saved["chain"])

    def test_secret_scan_and_health_monitor(self):
        import argparse
        import contextlib
        import io
        from tools.health_monitor import check_url, run_once
        from tools.secret_scan import scan

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "clean.txt").write_text("hello world", encoding="utf-8")
            self.assertEqual(scan(root), [])
            (root / "leak.txt").write_text("ghp_" + "A" * 30, encoding="utf-8")
            self.assertTrue(any("leak.txt" in item for item in scan(root)))

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/health"
            self.assertTrue(check_url(url)["ok"])
            with tempfile.TemporaryDirectory() as tmp:
                args = argparse.Namespace(
                    platform_url=url, receiver_url=url, timeout=2.0, ca=None,
                    out=str(Path(tmp) / "health.jsonl"),
                    alerts_out=str(Path(tmp) / "alerts.jsonl"))
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(run_once(args), 0)
                self.assertTrue(Path(args.out).exists())
                self.assertFalse(Path(args.alerts_out).exists())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_pillow_imagemath_runtime_guard(self):
        from pfbench.runtime_guard import runtime_guard_status

        status = runtime_guard_status()
        self.assertTrue(status["pillow_imagemath_disabled"])
        self.assertTrue(status["patched_entry_points"])
        from PIL import ImageMath

        with self.assertRaises(RuntimeError):
            ImageMath.lambda_eval("a")
        with self.assertRaises(RuntimeError):
            ImageMath.unsafe_eval("a")

    def test_auth_user_store_and_roles(self):
        from pfbench import auth

        old = {k: os.environ.get(k) for k in ("PFBENCH_AUTH_REQUIRED", "PFBENCH_USERS_FILE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PFBENCH_USERS_FILE"] = str(Path(tmp) / "users.json")
                os.environ["PFBENCH_AUTH_REQUIRED"] = "1"
                self.assertTrue(auth.auth_required())
                auth.create_user("admin", "password123", role="admin")
                auth.create_user("viewer", "password123", role="viewer")
                admin = auth.authenticate("admin", "password123")
                self.assertIsNotNone(admin)
                self.assertEqual(admin["role"], "admin")
                self.assertIsNone(auth.authenticate("admin", "wrong"))
                self.assertFalse(any("password" in u for u in auth.list_users()))
                with self.assertRaises(ValueError):
                    auth.delete_user("admin")
                auth.set_password("viewer", "newpassword123")
                self.assertIsNotNone(auth.authenticate("viewer", "newpassword123"))
                auth.set_role("viewer", "operator")
                self.assertEqual(auth.authenticate("viewer", "newpassword123")["role"], "operator")
                self.assertTrue((Path(tmp) / "users.json").exists())
                _user = auth.get_user("viewer")
                self.assertIsNotNone(_user)
                _version = _user["session_version"]
                auth.set_password("viewer", "another-password")
                self.assertNotEqual(auth.get_user("viewer")["session_version"], _version)
                with self.assertRaises(ValueError):
                    auth.create_user("admin", "newpassword123", role="viewer", overwrite=True)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_auth_corrupt_store_is_not_overwritten(self):
        from pfbench import auth

        old = {k: os.environ.get(k) for k in ("PFBENCH_AUTH_REQUIRED", "PFBENCH_USERS_FILE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "users.json"
                path.write_text("{not valid json", encoding="utf-8")
                os.environ["PFBENCH_USERS_FILE"] = str(path)
                with self.assertRaises(auth.AuthStoreError):
                    auth.load_users()
                with self.assertRaises(auth.AuthStoreError):
                    auth.create_user("someone", "password123", role="operator")
                self.assertEqual(path.read_text(encoding="utf-8"), "{not valid json")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_safe_and_unique_project_names(self):
        from pfbench.core import safe_name, unique_project_name

        self.assertEqual(safe_name(".."), "未命名工程")
        self.assertEqual(safe_name("."), "未命名工程")
        self.assertEqual(safe_name("CON"), "_CON")
        self.assertEqual(safe_name("A/B"), "AB")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Demo").mkdir()
            (root / "Demo" / "project.json").write_text("{}", encoding="utf-8")
            self.assertEqual(unique_project_name("Demo", root), "Demo (2)")
            self.assertEqual(unique_project_name("..", root), "未命名工程")

    def test_csv_import_metadata_helper(self):
        from pfbench.core import Project
        from ui.io_panel import _apply_import_meta

        project = Project.create("Imported")
        _apply_import_meta(project, {
            "description": "desc",
            "cases": [{"name": "A"}, {"name": "B"}],
            "active_case": 1,
        })
        self.assertEqual(project.description, "desc")
        self.assertEqual([c["name"] for c in project.cases], ["A", "B"])
        self.assertEqual(project.active_case, 1)

    def test_logging_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "logs" / "pfbench.log"
            try:
                logger = setup_logging(level="INFO", log_file=str(log_path), force=True)
                get_logger("test").info("engineering-log-test")
                for h in logger.handlers:
                    h.flush()
                self.assertIn("engineering-log-test", log_path.read_text(encoding="utf-8"))
            finally:
                setup_logging(log_file=None, force=True)


if __name__ == "__main__":
    unittest.main()
