"""pre-commit 凭据拦截钩子（纯 Python，不依赖 bash）。"""

from __future__ import annotations

import pytest

from scripts.check_no_env_commit import is_forbidden, main


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("engine/.env", True),
        (".env", True),
        ("deploy/prod.env", True),
        ("engine/environments/.secret_key", True),
        ("engine/environments/.secret_key.bak.20250101", True),
        ("engine/.env.example", False),
        (".env.example", False),
        ("engine/environments/beta.yaml", False),
        ("engine/src/config/env_loader.py", False),
        ("docs/environment.md", False),
    ],
)
def test_is_forbidden(path: str, expected: bool):
    assert is_forbidden(path) is expected


def test_main_reports_every_offending_path(capsys):
    code = main(["engine/.env", "engine/.env.example", "deploy/cert.secret_key"])

    assert code == 1
    captured = capsys.readouterr()
    assert "engine/.env" in captured.err
    assert "deploy/cert.secret_key" in captured.err
    assert ".env.example" not in captured.err


def test_main_passes_when_only_templates_are_staged(capsys):
    assert main(["engine/.env.example", "engine/.env.production.example"]) == 0
    assert capsys.readouterr().err == ""
