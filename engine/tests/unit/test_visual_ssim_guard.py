"""P0 回归：SSIM 缺依赖必须 fail-closed（不需要视觉栈即可运行）。

``test_visual_validator.py`` 在未安装 `.[visual]` 时整个文件 skip —— 而"缺
scikit-image 时静默降级成 MSE"恰恰只会在这种默认安装上发生。本文件只依赖
模块本身，保证默认安装下也有回归保护。
"""

from __future__ import annotations

import pytest

from core import visual_validator as vv


def test_ssim_unavailable_raises_instead_of_falling_back(monkeypatch):
    monkeypatch.setattr(vv, "_SSIM_AVAILABLE", False)

    # 缺依赖时会在触到图像参数之前就抛错，因此不需要 numpy/cv2
    with pytest.raises(vv.AlgorithmUnavailable, match="scikit-image"):
        vv.VisualValidator._calculate_ssim(None, None)  # type: ignore[arg-type]


def test_algorithm_unavailable_is_runtime_error():
    """调用方按 RuntimeError 捕获也不会漏掉"""
    assert issubclass(vv.AlgorithmUnavailable, RuntimeError)


def test_visual_validator_requires_opencv(monkeypatch):
    """视觉栈缺失时构造要给出明确安装提示，而不是后续莫名 AttributeError"""
    monkeypatch.setattr(vv, "_CV_AVAILABLE", False)

    with pytest.raises(RuntimeError, match=r"\[visual\]"):
        vv.VisualValidator()
