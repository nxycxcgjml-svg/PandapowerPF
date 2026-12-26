# -*- coding: utf-8 -*-
"""本地 Windows DPAPI 集成测试（非 Windows 自动跳过）。"""
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench import solver_adapter as sa


@unittest.skipUnless(sys.platform == "win32", "Windows DPAPI only")
class DpapiLocalTest(unittest.TestCase):
    def test_dpapi_roundtrip(self):
        saved = {k: os.environ.get(k) for k in
                 ("PF_POLICY_KEY_PATH", "PF_POLICY_ENV_PATH",
                  "PF_POLICY_PASSPHRASE", "PF_POLICY_KEY")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["PF_POLICY_KEY_PATH"] = os.path.join(tmp, "key.json")
                os.environ["PF_POLICY_ENV_PATH"] = os.path.join(tmp, "env.json")
                os.environ.pop("PF_POLICY_PASSPHRASE", None)
                os.environ.pop("PF_POLICY_KEY", None)
                sa._POLICY_KEYS.clear()
                sa.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
                sa.POLICY_PASSPHRASE = "PF-policy-passphrase-2026"
                sa.set_policy_key("dpapi-test-key")
                sa._save_policy_keys()
                r = sa.rotate_policy_key_passphrase("dpapi-test-pass")
                cfg = json.load(open(os.path.join(tmp, "env.json"), encoding="utf-8"))
                self.assertTrue(r.get("env_config_protected"), r)
                self.assertIn("PF_POLICY_PASSPHRASE_DPAPI", cfg)
                self.assertEqual(sa._passphrase(), "dpapi-test-pass")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            sa._POLICY_KEYS.clear()
            sa.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
            sa.POLICY_PASSPHRASE = "PF-policy-passphrase-2026"


if __name__ == "__main__":
    unittest.main()
