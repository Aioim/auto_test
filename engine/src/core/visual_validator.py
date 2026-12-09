"""
视觉验证工具

提供图像比较、差异分析和视觉回归测试功能

依赖说明：``opencv-python`` / ``numpy`` / ``scikit-image`` 是**可选依赖**，
只有做视觉回归时才需要（``pip install -e ".[visual]"``）。默认安装不再
拉取 100MB+ 的图形栈，未安装时实例化 VisualValidator 会给出明确的安装提示。
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any, cast

try:
    import cv2
    import numpy as np

    _CV_AVAILABLE = True
except ImportError:  # pragma: no cover - 取决于安装的 extras
    # 缺失可选依赖时置 None。cast 让 mypy 保持 cv2/np 为 Module 类型，
    # 运行期仍是 None（_CV_AVAILABLE=False 的路径不会使用它们）。
    cv2 = cast(Any, None)
    np = cast(Any, None)
    _CV_AVAILABLE = False

# 尝试导入可选依赖
try:
    from skimage.metrics import structural_similarity as ssim

    _SSIM_AVAILABLE = True
except ImportError:
    _SSIM_AVAILABLE = False

from config import PROJECT_ROOT, settings
from logger import logger

_VISUAL_DEPS_HINT = '视觉验证需要可选依赖 opencv-python / numpy / scikit-image，请执行: pip install -e ".[visual]"'

# cv2 解码出来的图像恒为 uint8，统一按 255 计算动态范围。
# 旧实现取"图像自身极值"，同一阈值在深色截图/普通截图上含义不同，
# 深色小图会稳定假失败。
_DATA_RANGE = 255.0


class AlgorithmUnavailable(RuntimeError):
    """所选比较算法缺少依赖，无法计算。

    历史行为是"静默换成 MSE 继续算"：配置写着 ``algorithm: ssim``、
    ``threshold: 0.92``，实际跑的是 MSE —— 而 MSE 在 0-255 量纲下对局部
    变化极不敏感（1080p 上 200×20 的区域整体改变，相似度仍 > 0.998），
    于是视觉回归**全部通过却什么都没验**。缺依赖必须让用例变红/变错，
    不能悄悄降级。
    """


def _imread(path: Path) -> np.ndarray | None:
    """读取图像，兼容 Windows 中文路径。

    ``cv2.imread`` 在 Windows 上按系统编码解释路径，中文目录/文件名会被
    GBK 误解码：文件名写错、读回来是 None。改用 ``np.fromfile`` +
    ``cv2.imdecode`` 绕开路径编码。
    """
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError as exc:
        logger.error(f"读取图像文件失败: {path}: {exc}")
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def _imwrite(path: Path, image: np.ndarray) -> bool:
    """写入图像，兼容中文路径，并检查真实返回值。

    ``cv2.imwrite`` 在中文路径下会返回 True 却写出乱码文件名；这里改用
    ``cv2.imencode`` + ``ndarray.tofile``，并逐层检查返回值。
    """
    suffix = path.suffix.lower() or ".png"
    try:
        ok, buffer = cv2.imencode(suffix, image)
    except cv2.error as exc:
        logger.error(f"编码图像失败: {path}: {exc}")
        return False
    if not ok:
        logger.error(f"编码图像失败: {path}")
        return False
    try:
        buffer.tofile(str(path))
    except OSError as exc:
        logger.error(f"写入图像失败: {path}: {exc}")
        return False
    return True


class ComparisonAlgorithm(Enum):
    """图像比较算法枚举"""

    MSE = "mse"  # 均方误差
    SSIM = "ssim"  # 结构相似性
    PSNR = "psnr"  # 峰值信噪比
    CUSTOM = "custom"  # 自定义算法（直方图相关性）


class VisualValidator:
    """
    视觉验证工具

    用于比较测试截图与基准图像，检测视觉回归
    """

    def __init__(
        self,
        baseline_dir: str | None = None,
        test_dir: str | None = None,
        diff_dir: str | None = None,  # 修正类型注解
        threshold: float | None = None,
        algorithm: ComparisonAlgorithm | None = None,
    ):
        """
        初始化视觉验证工具

        Args:
            baseline_dir: 基准图像目录
            test_dir: 测试图像目录
            diff_dir: 差异图像输出目录
            threshold: 相似度阈值 (0-1), 大于此值视为通过
            algorithm: 图像比较算法

        Raises:
            RuntimeError: 未安装视觉验证的可选依赖
        """
        if not _CV_AVAILABLE:
            raise RuntimeError(_VISUAL_DEPS_HINT)

        # 从配置读取默认值
        self.baseline_dir = Path(baseline_dir or PROJECT_ROOT / settings.visual_baseline_dir)
        self.test_dir = Path(test_dir or PROJECT_ROOT / settings.screenshot_dir)
        self.diff_dir = Path(diff_dir or PROJECT_ROOT / settings.visual_diff_dir)
        self.threshold = settings.visual_threshold if threshold is None else float(threshold)
        if not 0.0 <= self.threshold <= 1.0:
            raise ValueError(f"视觉阈值必须在 0-1 之间: {self.threshold}")
        if algorithm is None:
            raw_algorithm = str(settings.visual.algorithm or "ssim").strip().lower()
            try:
                algorithm = ComparisonAlgorithm(raw_algorithm)
            except ValueError:
                logger.warning("未知的 visual.algorithm=%r，回退 ssim", raw_algorithm)
                algorithm = ComparisonAlgorithm.SSIM
        self.algorithm = algorithm
        if self.algorithm is ComparisonAlgorithm.SSIM and not _SSIM_AVAILABLE:
            # 只提示一次，真正的失败在 _calculate_ssim 里抛（fail-closed）
            logger.warning(
                "visual.algorithm=ssim 但未安装 scikit-image，视觉校验会判为 error；"
                "请 pip install -e '.[visual]'，或在环境配置里显式改成 algorithm: mse"
            )

        # 确保目录存在
        self.baseline_dir.mkdir(parents=True, exist_ok=True)
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.diff_dir.mkdir(parents=True, exist_ok=True)

        logger.debug(
            f"VisualValidator initialized with:\n"
            f"  Baseline dir: {self.baseline_dir}\n"
            f"  Test dir: {self.test_dir}\n"
            f"  Diff dir: {self.diff_dir}\n"
            f"  Threshold: {self.threshold}\n"
            f"  Algorithm: {self.algorithm.value}"
        )

    def _build_result(
        self,
        status: str,
        message: str,
        similarity: float,
        threshold: float,
        test_path: Path,
        baseline_path: Path,
        diff_path: Path | None = None,
    ) -> dict[str, Any]:
        """构建统一的验证结果字典，减少重复代码。

        ``status`` 取 passed / failed / skipped / error；``success`` 仅在
        passed 时为 True，保持对旧调用方的兼容。缺基线返回 skipped，
        与"真的不一致（failed）"区分开，避免首次运行被误导。
        """
        return {
            "status": status,
            "success": status == "passed",
            "message": message,
            "similarity": similarity,
            "threshold": threshold,
            "test_image": str(test_path),
            "baseline_image": str(baseline_path),
            "diff_image": str(diff_path) if diff_path else None,
        }

    def validate(
        self,
        test_image_name: str,
        baseline_image_name: str | None = None,
        threshold: float | None = None,
        generate_diff: bool = True,
    ) -> dict[str, Any]:
        """
        验证测试图像与基准图像的相似度

        Args:
            test_image_name: 测试图像文件名
            baseline_image_name: 基准图像文件名（默认与测试图像相同）
            threshold: 相似度阈值（默认使用初始化时的阈值）
            generate_diff: 是否生成差异图像

        Returns:
            Dict[str, Any]: 验证结果，包含相似度、是否通过、差异图像路径等
        """
        if not baseline_image_name:
            baseline_image_name = test_image_name
        if threshold is None:
            threshold = self.threshold

        # 使用纯文件名避免路径注入
        safe_test_name = Path(test_image_name).name
        safe_baseline_name = Path(baseline_image_name).name

        test_path = self.test_dir / safe_test_name
        baseline_path = self.baseline_dir / safe_baseline_name
        diff_path = self.diff_dir / f"diff_{safe_test_name}"

        # 检查文件是否存在
        if not test_path.exists():
            logger.error(f"测试图像不存在: {test_path}")
            return self._build_result(
                "error",
                f"测试图像不存在: {test_path}",
                0.0,
                threshold,
                test_path,
                baseline_path,
            )

        if not baseline_path.exists():
            logger.info(f"基准图像不存在，跳过比对: {baseline_path}")
            return self._build_result(
                "skipped",
                f"基准图像不存在（跳过比对，可先 update_baseline）: {baseline_path}",
                0.0,
                threshold,
                test_path,
                baseline_path,
            )

        try:
            test_img = _imread(test_path)
            baseline_img = _imread(baseline_path)

            if test_img is None:
                logger.error(f"无法读取测试图像: {test_path}")
                return self._build_result(
                    "error",
                    f"无法读取测试图像: {test_path}",
                    0.0,
                    threshold,
                    test_path,
                    baseline_path,
                )

            if baseline_img is None:
                logger.error(f"无法读取基准图像: {baseline_path}")
                return self._build_result(
                    "error",
                    f"无法读取基准图像: {baseline_path}",
                    0.0,
                    threshold,
                    test_path,
                    baseline_path,
                )

            # 尺寸不一致是"最该抓的布局回归"，不能 resize 后再比把差异抹平
            if test_img.shape != baseline_img.shape:
                message = f"图像尺寸不一致（疑似布局回归）: {test_img.shape} vs {baseline_img.shape}"
                logger.warning(f"{test_image_name} {message}")
                return self._build_result(
                    "failed",
                    message,
                    0.0,
                    threshold,
                    test_path,
                    baseline_path,
                )

            # 计算相似度
            similarity = self._calculate_similarity(test_img, baseline_img)
            status = "passed" if similarity >= threshold else "failed"

            diff_image_path = None
            if generate_diff:
                diff_image_path = self._generate_diff_image(test_img, baseline_img, diff_path)

            result = self._build_result(
                status,
                f"相似度: {similarity:.4f}, 阈值: {threshold}",
                similarity,
                threshold,
                test_path,
                baseline_path,
                diff_image_path,
            )

            logger.info(f"{test_image_name} 视觉验证结果: {status} - {result['message']}")
            return result

        except AlgorithmUnavailable as e:
            logger.error(f"视觉验证不可用: {e}")
            return self._build_result(
                "error",
                f"比较算法不可用: {e}",
                0.0,
                threshold,
                test_path,
                baseline_path,
            )

        except Exception as e:
            logger.error(f"视觉验证失败: {e}", exc_info=True)
            return self._build_result(
                "error",
                f"验证过程发生错误: {str(e)}",
                0.0,
                threshold,
                test_path,
                baseline_path,
            )

    def _calculate_similarity(self, img1: np.ndarray, img2: np.ndarray) -> float:
        """
        计算两个图像的相似度

        Args:
            img1: 第一个图像
            img2: 第二个图像

        Returns:
            float: 相似度 (0-1)
        """
        if self.algorithm == ComparisonAlgorithm.MSE:
            return self._calculate_mse_similarity(img1, img2)
        elif self.algorithm == ComparisonAlgorithm.SSIM:
            return self._calculate_ssim(img1, img2)
        elif self.algorithm == ComparisonAlgorithm.PSNR:
            return self._calculate_psnr_similarity(img1, img2)
        else:
            return self._calculate_custom(img1, img2)

    @staticmethod
    def _calculate_mse_similarity(img1: np.ndarray, img2: np.ndarray) -> float:
        """基于 MSE 的图像相似度 (0-1)"""
        if img1.shape != img2.shape:
            raise ValueError(f"图像形状不匹配：{img1.shape} vs {img2.shape}")

        data_range = _DATA_RANGE

        mse = np.mean((img1.astype(np.float64) - img2.astype(np.float64)) ** 2)
        if mse == 0:
            return 1.0

        similarity = 1 - (mse / (data_range**2))
        return float(np.clip(similarity, 0.0, 1.0))

    @staticmethod
    def _calculate_ssim(img1: np.ndarray, img2: np.ndarray) -> float:
        """计算结构相似性 (SSIM) - 使用 scikit-image

        缺依赖时直接抛 :class:`AlgorithmUnavailable`，不再降级到 MSE：
        否则配置写的是 ssim，实际算的是 MSE，用例会在错误的算法上"通过"。
        """
        if not _SSIM_AVAILABLE:
            raise AlgorithmUnavailable("scikit-image 未安装，SSIM 无法计算；请执行: pip install -e '.[visual]'")

        if img1.shape != img2.shape:
            raise ValueError(f"图像形状不匹配：{img1.shape} vs {img2.shape}")

        # 固定 255：同一阈值在深色小图与普通截图上含义一致
        data_range = _DATA_RANGE

        # 如果是彩色图像且 scikit-image 版本支持，直接使用 channel_axis
        if len(img1.shape) == 3 and img1.shape[2] == 3:
            # 新版 scikit-image 使用 channel_axis，旧版用 multichannel
            try:
                score = ssim(img1, img2, channel_axis=2, data_range=data_range)
            except TypeError:
                score = ssim(img1, img2, multichannel=True, data_range=data_range)
        else:
            # 灰度图或四通道以上转为灰度
            if len(img1.shape) == 3:
                gray1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY)
                gray2 = cv2.cvtColor(img2, cv2.COLOR_BGR2GRAY)
            else:
                gray1, gray2 = img1, img2
            score = ssim(gray1, gray2, data_range=data_range)

        return float(score)

    @staticmethod
    def _calculate_psnr_similarity(img1: np.ndarray, img2: np.ndarray, psnr_max: float = 50.0) -> float:
        """
        计算基于 PSNR 的图像相似度 (0-1)
        采用线性映射并钳位，更符合直观预期
        """
        if img1.shape != img2.shape:
            raise ValueError(f"图像形状不匹配：{img1.shape} vs {img2.shape}")

        data_range = _DATA_RANGE

        mse = np.mean((img1.astype(np.float64) - img2.astype(np.float64)) ** 2)
        if mse == 0:
            return 1.0

        psnr = 20 * np.log10(data_range / np.sqrt(mse))
        # 线性映射：PSNR 超过 psnr_max 视为完全相似，低于 0 视为完全不相似
        similarity = psnr / psnr_max
        return float(np.clip(similarity, 0.0, 1.0))

    @staticmethod
    def _calculate_custom(img1: np.ndarray, img2: np.ndarray) -> float:
        """
        基于直方图相关性的图像相似度 (0-1)
        注意：仅比较颜色分布，忽略空间结构
        """

        # 转换为灰度（处理多通道情况）
        def to_gray(img: np.ndarray) -> np.ndarray:
            if len(img.shape) == 3:
                if img.shape[2] == 4:  # RGBA
                    img = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
                else:  # BGR
                    img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            return img.astype(np.uint8)

        gray1 = to_gray(img1)
        gray2 = to_gray(img2)

        hist1 = cv2.calcHist([gray1], [0], None, [256], [0, 256])
        hist2 = cv2.calcHist([gray2], [0], None, [256], [0, 256])

        hist1 = cv2.normalize(hist1, hist1).flatten()
        hist2 = cv2.normalize(hist2, hist2).flatten()

        correlation = cv2.compareHist(hist1, hist2, cv2.HISTCMP_CORREL)
        similarity = (correlation + 1) / 2.0
        return float(np.clip(similarity, 0.0, 1.0))

    @staticmethod
    def _generate_diff_image(img1: np.ndarray, img2: np.ndarray, output_path: Path) -> Path | None:
        """
        生成差异图像，兼容灰度图

        Args:
            img1: 第一个图像
            img2: 第二个图像
            output_path: 输出路径

        Returns:
            Path: 差异图像路径，失败返回 None
        """
        try:
            diff = cv2.absdiff(img1, img2)

            # 处理灰度图
            gray = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY) if len(diff.shape) == 3 else diff

            _, thresh = cv2.threshold(gray, 30, 255, cv2.THRESH_BINARY)
            contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            # 确保 result 与 img1 类型一致
            if len(img1.shape) == 3:
                result = img1.copy()
                cv2.drawContours(result, contours, -1, (0, 0, 255), 2)
                mask = cv2.cvtColor(thresh, cv2.COLOR_GRAY2BGR)
                mask[:, :, 1] = 0
                mask[:, :, 2] = 0
                result = cv2.addWeighted(result, 0.7, mask, 0.3, 0)
            else:
                # 灰度图直接转为三通道显示
                result = cv2.cvtColor(img1, cv2.COLOR_GRAY2BGR)
                cv2.drawContours(result, contours, -1, (0, 0, 255), 2)
                mask = cv2.cvtColor(thresh, cv2.COLOR_GRAY2BGR)
                mask[:, :, 1] = 0
                mask[:, :, 2] = 0
                result = cv2.addWeighted(result, 0.7, mask, 0.3, 0)

            if not _imwrite(output_path, result):
                return None
            logger.debug(f"差异图像已生成: {output_path}")
            return output_path
        except Exception as e:
            logger.error(f"生成差异图像失败: {e}")
            return None

    def update_baseline(self, test_image_name: str, baseline_image_name: str | None = None) -> bool:
        """将测试图像更新为基准图像"""
        if not baseline_image_name:
            baseline_image_name = test_image_name

        safe_test_name = Path(test_image_name).name
        safe_baseline_name = Path(baseline_image_name).name

        test_path = self.test_dir / safe_test_name
        baseline_path = self.baseline_dir / safe_baseline_name

        if not test_path.exists():
            logger.error(f"测试图像不存在: {test_path}")
            return False

        try:
            import shutil

            shutil.copy2(str(test_path), str(baseline_path))
            logger.info(f"基准图像已更新: {baseline_path}")
            return True
        except Exception as e:
            logger.error(f"更新基准图像失败: {e}", exc_info=True)
            return False

    def validate_directory(self, threshold: float | None = None) -> dict[str, Any]:
        """验证整个目录中的图像（缺基线的用例单独计为 skipped）"""
        test_images = [f for f in self.test_dir.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg")]
        results = []
        passed = 0
        failed = 0
        skipped = 0

        for test_image in test_images:
            result = self.validate(test_image.name, threshold=threshold)
            results.append(result)
            if result["status"] == "passed":
                passed += 1
            elif result["status"] == "skipped":
                skipped += 1
            else:
                failed += 1

        compared = len(test_images) - skipped
        summary = {
            "total": len(test_images),
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            # 缺基线不参与通过率，否则首次运行永远是 0%
            "pass_rate": passed * 100 / compared if compared else 0.0,
            # 通过率只看已比较的图，缺基线越多越容易"好看"；coverage_rate 用总数做分母
            "coverage_rate": passed * 100 / len(test_images) if test_images else 0.0,
            "results": results,
        }

        logger.info(
            f"目录验证完成: 总计 {len(test_images)}, 通过 {passed}, 失败 {failed}, "
            f"跳过 {skipped}, 通过率 {summary['pass_rate']:.2f}%, "
            f"覆盖率 {summary['coverage_rate']:.2f}%"
        )
        return summary

    def get_baseline_images(self) -> list[str]:
        """获取所有基准图像文件名"""
        return [f.name for f in self.baseline_dir.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg")]

    def get_test_images(self) -> list[str]:
        """获取所有测试图像文件名"""
        return [f.name for f in self.test_dir.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg")]


# 便捷函数
def validate_screenshot(
    screenshot_path: str, baseline_path: str | None = None, threshold: float = 0.92
) -> dict[str, Any]:
    """便捷函数：验证单个截图"""
    validator = VisualValidator()
    screenshot_name = Path(screenshot_path).name
    baseline_name = Path(baseline_path).name if baseline_path else None
    return validator.validate(screenshot_name, baseline_name, threshold)


def update_baseline(screenshot_path: str, baseline_path: str | None = None) -> bool:
    """便捷函数：更新基准图像"""
    validator = VisualValidator()
    screenshot_name = Path(screenshot_path).name
    baseline_name = Path(baseline_path).name if baseline_path else None
    return validator.update_baseline(screenshot_name, baseline_name)


if __name__ == "__main__":
    # 示例用法（需要配置文件和目录存在）
    print("视觉验证工具模块已加载。请在测试框架中调用。")
