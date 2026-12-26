# -*- coding: utf-8 -*-
"""跨平台测试密钥库：纯 Python 密钥文件 + 口令轮换，不依赖 DPAPI。"""
import os
import sys
from pathlib import Path
import tempfile
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench import solver_adapter as sa


class CIPolicyKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {k: os.environ.get(k) for k in
                      ("PF_POLICY_KEY_PATH", "PF_POLICY_ENV_PATH",
                       "PF_POLICY_PASSPHRASE", "PF_POLICY_KEY")}
        os.environ["PF_POLICY_KEY_PATH"] = os.path.join(self.tmp.name, "key.json")
        os.environ["PF_POLICY_ENV_PATH"] = os.path.join(self.tmp.name, "env.json")
        os.environ.pop("PF_POLICY_PASSPHRASE", None)
        os.environ.pop("PF_POLICY_KEY", None)
        sa._POLICY_KEYS.clear()
        sa.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
        sa.POLICY_PASSPHRASE = "PF-policy-passphrase-2026"
        sa._MIGRATION_CHAIN.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        sa._POLICY_KEYS.clear()
        sa.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
        self.tmp.cleanup()

    def test_key_store_roundtrip(self):
        sa.set_policy_key("ci-key-1")
        sa._save_policy_keys()
        sa._POLICY_KEYS.clear()
        sa.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
        sa._load_policy_keys()
        self.assertIn(sa._key_id_for("ci-key-1"), sa._POLICY_KEYS)

    def test_passphrase_rotation_crossplatform(self):
        sa.set_policy_key("ci-key-2")
        sa._save_policy_keys()
        r = sa.rotate_policy_key_passphrase("ci-pass-123")
        self.assertTrue(r.get("env_config_saved"), r)
        self.assertEqual(sa._passphrase(), "ci-pass-123")
        sa._POLICY_KEYS.clear()
        sa._load_policy_keys()
        self.assertIn(sa._key_id_for("ci-key-2"), sa._POLICY_KEYS)

    def test_signature_verification(self):
        path = sa.snapshot_policy_history(self.tmp.name)
        res = sa.verify_policy_file(path)
        self.assertTrue(res.get("ok"), res)


if __name__ == "__main__":
    unittest.main()
