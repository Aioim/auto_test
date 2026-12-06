#!/usr/bin/env python3
"""CI 守卫：junit 报告里一个用例都没真正执行时失败。

用于防止 API/e2e 套件因环境缺失全部 skip、CI 仍然显示绿色。
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET


def main(path: str) -> int:
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    tests = sum(int(suite.get("tests", 0)) for suite in suites)
    skipped = sum(int(suite.get("skipped", 0)) for suite in suites)
    failures = sum(int(suite.get("failures", 0)) + int(suite.get("errors", 0)) for suite in suites)

    print(f"junit: tests={tests} skipped={skipped} failures+errors={failures}")
    if tests == 0 or skipped >= tests:
        print("ERROR: 没有任何用例真正执行（全部 skipped 或 collected=0）")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法: python scripts/check_junit.py output/junit.xml")
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
