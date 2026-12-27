# -*- coding: utf-8 -*-
"""运行时安全防护。

Pillow 13.0.0 的 ImageMath 存在 CVE-2026-137940（INT32_MIN/-1 溢出），
上游修复已合并但尚未发布。PFBench 及当前依赖不调用 ImageMath；此模块在
导入时关闭其求值入口，作为不依赖上游发布的运行时缓解。升级到含修复的
Pillow 版本后可移除该防护。
"""
from __future__ import annotations

import logging

_LOGGER = logging.getLogger("pfbench.security")
_IMAGE_MATH_DISABLED = False
_IMAGE_MATH_PATCHED: list[str] = []
_IMAGE_MATH_REASON = "disabled by PFBench runtime guard (CVE-2026-137940)"


def _blocked(*args, **kwargs):
    raise RuntimeError(
        "Pillow ImageMath is disabled by PFBench security policy "
        "(CVE-2026-137940). Remove the runtime guard after upgrading Pillow.")


def install_runtime_guards() -> dict:
    """Install process-wide guards; safe to call repeatedly."""
    global _IMAGE_MATH_DISABLED, _IMAGE_MATH_PATCHED
    patched: list[str] = []
    try:
        from PIL import ImageMath
        for name in ("lambda_eval", "unsafe_eval", "eval"):
            if hasattr(ImageMath, name):
                setattr(ImageMath, name, _blocked)
                patched.append(name)
        _IMAGE_MATH_DISABLED = bool(patched)
        _IMAGE_MATH_PATCHED = patched
        if not patched:
            _LOGGER.warning("Pillow ImageMath guard found no eval entry points to disable")
        else:
            _LOGGER.info("Pillow ImageMath guard disabled: %s", ", ".join(patched))
    except Exception as exc:
        _IMAGE_MATH_DISABLED = False
        _IMAGE_MATH_PATCHED = []
        _LOGGER.warning("Pillow ImageMath runtime guard installation failed: %s", exc)
    return runtime_guard_status()


def runtime_guard_status() -> dict:
    return {
        "pillow_imagemath_disabled": _IMAGE_MATH_DISABLED,
        "reason": _IMAGE_MATH_REASON if _IMAGE_MATH_DISABLED else "",
        "patched_entry_points": sorted(_IMAGE_MATH_PATCHED),
        "cve": "CVE-2026-137940",
    }


__all__ = ["install_runtime_guards", "runtime_guard_status"]
