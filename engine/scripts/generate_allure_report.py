#!/usr/bin/env python
"""
生成 Allure 报告（消费 ``settings.allure.report_dir``）

此前 ``AllureConfig.report_dir`` 四个字段里的最后一个完全没有调用方，
报告目录要靠人肉记在命令里。这里统一从配置读：

    python scripts/generate_allure_report.py            # 生成
    python scripts/generate_allure_report.py --open     # 生成并用浏览器打开
    python scripts/generate_allure_report.py --results other/dir --report other/report

生成需要本机安装 Allure 命令行（https://allurereport.org/docs/install/），
缺失时给出明确提示而不是抛一堆堆栈。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

# 允许 `python scripts/generate_allure_report.py` 直接运行（不加 PYTHONPATH）
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from config import PROJECT_ROOT, settings  # noqa: E402


def _resolve(raw: str | Path) -> Path:
    path = Path(str(raw)).expanduser()
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 Allure HTML 报告")
    parser.add_argument("--results", help="结果目录（默认 settings.allure.results_dir）")
    parser.add_argument("--report", help="输出目录（默认 settings.allure.report_dir）")
    parser.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    args = parser.parse_args(argv)

    results_dir = _resolve(args.results or settings.allure.results_dir)
    report_dir = _resolve(args.report or settings.allure.report_dir)

    if not results_dir.is_dir() or not any(results_dir.iterdir()):
        print(f"没有可用的 Allure 结果: {results_dir}", file=sys.stderr)
        print("先运行 pytest 生成结果，或检查 settings.allure.results_dir", file=sys.stderr)
        return 2

    allure_cli = shutil.which("allure")
    if not allure_cli:
        print("未找到 allure 命令行工具，请先安装：", file=sys.stderr)
        print("  https://allurereport.org/docs/install/", file=sys.stderr)
        print(f"（结果目录已就绪，可以直接用 --alluredir 指向 {results_dir}）", file=sys.stderr)
        return 3

    report_dir.parent.mkdir(parents=True, exist_ok=True)
    command = [allure_cli, "generate", str(results_dir), "-o", str(report_dir), "--clean"]
    print("执行:", " ".join(command))
    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        return completed.returncode

    print(f"报告已生成: {report_dir / 'index.html'}")
    if args.open:
        subprocess.run([allure_cli, "open", str(report_dir)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
