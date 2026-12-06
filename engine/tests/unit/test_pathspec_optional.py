"""B13: pathspec 缺失时 import core 仍必须成功（file_utils 惰性导入）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ENGINE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ENGINE_ROOT.parent


def test_import_core_with_pathspec_unavailable():
    code = "import sys; sys.modules['pathspec'] = None; import core; print('core-ok')"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(ENGINE_ROOT / "src"), str(ENGINE_ROOT)])

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ENGINE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode == 0, result.stderr
    assert "core-ok" in result.stdout


@pytest.mark.filterwarnings("ignore:GitWildMatchPattern.*:DeprecationWarning")
def test_file_utils_still_builds_ignore_spec():
    from utils.file_utils import load_ignore_spec, matches_ignore_pattern

    spec = load_ignore_spec(REPO_ROOT, extra_patterns=["*.log"])

    assert matches_ignore_pattern("output/run.log", spec) is True
    assert matches_ignore_pattern("src/core/network_capture.py", spec) is False
