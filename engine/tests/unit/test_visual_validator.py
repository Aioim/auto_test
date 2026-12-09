"""VisualValidator 回归测试（真实视觉栈，中文路径）。

覆盖 B8/B9：
- Windows 中文路径必须能读能写（cv2.imread/imwrite 会因编码问题失败）
- 缺基线返回 skipped，与"真的不一致"区分
- 尺寸不一致直接 failed，不允许 resize 抹平
- data_range 固定 255，深色小图不再假失败
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core import visual_validator as vv
from core.visual_validator import ComparisonAlgorithm, VisualValidator

np = pytest.importorskip("numpy")

pytestmark = pytest.mark.skipif(not vv._CV_AVAILABLE, reason="未安装视觉栈（pip install -e '.[visual]'）")


def _write_image(path: Path, value: int, size: tuple[int, int] = (12, 12)) -> None:
    height, width = size
    image = np.full((height, width, 3), value, dtype=np.uint8)
    assert vv._imwrite(path, image)


@pytest.fixture
def validator(tmp_path) -> VisualValidator:
    # 显式指定 MSE：本文件的用例只验证读写/尺寸/目录统计，
    # 不应该隐式依赖可选依赖 scikit-image（默认配置是 ssim，缺依赖会 fail-closed）。
    return VisualValidator(
        baseline_dir=str(tmp_path / "baseline"),
        test_dir=str(tmp_path / "test"),
        diff_dir=str(tmp_path / "diff"),
        threshold=0.95,
        algorithm=ComparisonAlgorithm.MSE,
    )


def test_chinese_filename_roundtrip(validator):
    name = "视觉_基线.png"
    _write_image(validator.test_dir / name, 128)

    assert validator.update_baseline(name) is True

    result = validator.validate(name)

    assert result["status"] == "passed"
    assert result["success"] is True
    assert result["similarity"] == pytest.approx(1.0)


def test_missing_baseline_is_skipped_not_failed(validator):
    name = "new_case.png"
    _write_image(validator.test_dir / name, 200)

    result = validator.validate(name)

    assert result["status"] == "skipped"
    assert result["success"] is False
    assert "基准图像不存在" in result["message"]


def test_size_mismatch_fails_without_resize(validator):
    name = "layout.png"
    _write_image(validator.test_dir / name, 50, size=(10, 10))
    _write_image(validator.baseline_dir / name, 50, size=(20, 20))

    result = validator.validate(name)

    assert result["status"] == "failed"
    assert "尺寸不一致" in result["message"]
    assert result["similarity"] == 0.0


def test_dark_images_use_fixed_data_range(tmp_path):
    """10 与 12 的纯色图差异极小：按 255 计算应通过高阈值。"""
    validator = VisualValidator(
        baseline_dir=str(tmp_path / "baseline"),
        test_dir=str(tmp_path / "test"),
        diff_dir=str(tmp_path / "diff"),
        threshold=0.999,
        algorithm=ComparisonAlgorithm.MSE,
    )
    name = "dark.png"
    _write_image(validator.test_dir / name, 10)
    _write_image(validator.baseline_dir / name, 12)

    result = validator.validate(name)

    assert result["status"] == "passed", result["message"]
    assert result["similarity"] > 0.999


def test_diff_image_written_for_chinese_name(validator):
    name = "差异_中文.png"
    _write_image(validator.test_dir / name, 30)
    _write_image(validator.baseline_dir / name, 200)

    result = validator.validate(name)

    assert result["status"] == "failed"
    diff_path = result["diff_image"]
    assert diff_path is not None
    assert Path(diff_path).is_file()


def test_validate_directory_counts_skipped_separately(validator):
    _write_image(validator.test_dir / "a.png", 100)
    _write_image(validator.baseline_dir / "a.png", 100)
    _write_image(validator.test_dir / "b.png", 100)

    summary = validator.validate_directory()

    assert summary["total"] == 2
    assert summary["passed"] == 1
    assert summary["skipped"] == 1
    assert summary["failed"] == 0
    assert summary["pass_rate"] == pytest.approx(100.0)
    assert summary["coverage_rate"] == pytest.approx(50.0)


# ==================== P0 回归：缺依赖必须 fail-closed ====================
def test_missing_scikit_image_marks_error_not_passed(tmp_path, monkeypatch):
    """未装 scikit-image 时，ssim 必须判 error；旧实现静默降级 MSE -> 假绿"""
    monkeypatch.setattr(vv, "_SSIM_AVAILABLE", False)
    validator = VisualValidator(
        baseline_dir=str(tmp_path / "baseline"),
        test_dir=str(tmp_path / "test"),
        diff_dir=str(tmp_path / "diff"),
        threshold=0.92,
        algorithm=ComparisonAlgorithm.SSIM,
    )
    _write_image(validator.test_dir / "page.png", 100)
    _write_image(validator.baseline_dir / "page.png", 100)

    result = validator.validate("page.png")

    assert result["status"] == "error"
    assert result["success"] is False
    assert "scikit-image" in result["message"] or "不可用" in result["message"]


def test_local_change_does_not_pass_without_ssim(tmp_path, monkeypatch):
    """MSE 在 0-255 量纲下对局部改动几乎无感，正是假绿的来源"""

    def _images() -> tuple[Path, Path]:
        base = np.full((100, 300, 3), 200, dtype=np.uint8)
        changed = base.copy()
        changed[30:50, 40:240] = 30  # 200x20 区域整体改变
        return base, changed

    monkeypatch.setattr(vv, "_SSIM_AVAILABLE", False)
    validator = VisualValidator(
        baseline_dir=str(tmp_path / "baseline"),
        test_dir=str(tmp_path / "test"),
        diff_dir=str(tmp_path / "diff"),
        threshold=0.92,
        algorithm=ComparisonAlgorithm.SSIM,
    )
    base, changed = _images()
    assert vv._imwrite(validator.test_dir / "crop.png", changed)
    assert vv._imwrite(validator.baseline_dir / "crop.png", base)

    # 同一对图用 MSE 会以 >0.99 的相似度"通过"，这正是要防的假绿
    mse_score = VisualValidator._calculate_mse_similarity(base, changed)
    assert mse_score > 0.92

    result = validator.validate("crop.png")
    assert result["status"] == "error"
    assert result["success"] is False
