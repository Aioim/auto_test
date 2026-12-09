"""运行中心的完整内容聚合：步骤、前后置、附件与描述。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts import export_run_index


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _result(**overrides: object) -> dict:
    payload = {
        "uuid": "u1",
        "name": "test_case",
        "fullName": "tests.api.test_demo.TestDemo#test_case",
        "titlePath": ["tests", "api", "test_demo.py", "TestDemo"],
        "status": "failed",
        "start": 1_000_000,
        "stop": 1_000_500,
        "labels": [
            {"name": "suite", "value": "test_demo"},
            {"name": "parentSuite", "value": "tests.api"},
        ],
        "parameters": [],
        "attachments": [],
        "steps": [],
        "statusDetails": {},
    }
    payload.update(overrides)
    return payload


def test_steps_fixtures_attachments_and_description(tmp_path: Path) -> None:
    results_dir = tmp_path / "output/allure-results"
    results_dir.mkdir(parents=True)
    (results_dir / "stdout-attachment.txt").write_text("hello stdout", encoding="utf-8")
    (results_dir / "shot-attachment.png").write_bytes(b"\x89PNG\r\n")
    (results_dir / "meta-attachment.json").write_text('{"ok": true}', encoding="utf-8")

    _write(
        results_dir / "r1-result.json",
        _result(
            description="验证完整详情",
            statusDetails={"message": "AssertionError: boom", "trace": "trace-line"},
            labels=[
                {"name": "suite", "value": "test_demo"},
                {"name": "parentSuite", "value": "tests.api"},
                {"name": "severity", "value": "critical"},
                {"name": "owner", "value": "qa"},
            ],
            links=[{"name": "issue", "url": "https://example.test/1", "type": "issue"}],
            parameters=[{"name": "x", "value": "1"}],
            attachments=[
                {"name": "stdout", "source": "stdout-attachment.txt", "type": "text/plain"},
                {"name": "shot", "source": "shot-attachment.png", "type": "image/png"},
                {"name": "meta", "source": "meta-attachment.json", "type": "application/json"},
            ],
            steps=[
                {
                    "name": "打开页面",
                    "status": "passed",
                    "start": 1_000_100,
                    "stop": 1_000_200,
                    "parameters": [{"name": "url", "value": "/login"}],
                    "attachments": [
                        {
                            "name": "step-shot",
                            "source": "shot-attachment.png",
                            "type": "image/png",
                        }
                    ],
                    "steps": [
                        {
                            "name": "点击",
                            "status": "passed",
                            "start": 1_000_150,
                            "stop": 1_000_160,
                        }
                    ],
                }
            ],
        ),
    )
    _write(
        results_dir / "r1-container.json",
        {
            "uuid": "c1",
            "children": ["u1"],
            "befores": [{"name": "client", "status": "passed", "start": 999_900, "stop": 999_950}],
            "afters": [{"name": "client::0", "status": "passed", "start": 1_000_600, "stop": 1_000_650}],
        },
    )

    index = export_run_index.build_index(results_dir, repo_root=tmp_path)
    run = index["runs"][0]
    case = run["cases"][0]

    assert case["description"] == "验证完整详情"
    assert case["severity"] == "critical"
    assert case["parentSuite"] == "tests.api"
    assert case["owner"] == "qa"
    assert case["links"] == [{"name": "issue", "url": "https://example.test/1", "type": "issue"}]
    assert case["message"] == "AssertionError: boom"
    assert case["trace"] == "trace-line"

    assert [step["name"] for step in case["steps"]] == ["打开页面"]
    assert case["steps"][0]["steps"][0]["name"] == "点击"
    assert case["steps"][0]["parameters"][0]["value"] == "/login"
    assert case["steps"][0]["attachments"][0]["name"] == "step-shot"

    by_name = {item["name"]: item for item in case["attachments"]}
    assert by_name["stdout"]["kind"] == "text"
    assert by_name["stdout"]["text"] == "hello stdout"
    assert by_name["meta"]["kind"] == "json"
    assert by_name["meta"]["text"] == '{"ok": true}'
    assert by_name["shot"]["kind"] == "image"
    assert by_name["shot"]["text"] is None
    assert by_name["shot"]["size"] == 6

    assert [(item["kind"], item["name"]) for item in case["fixtures"]] == [
        ("before", "client"),
        ("after", "client::0"),
    ]

    # 产物统计含 step 附件：顶层 1 张 + step 1 张；json 不计入 text。
    assert run["artifacts"]["image"] == 2
    assert run["artifacts"]["text"] == 1
    assert run["artifacts"]["other"] == 1


def test_attachment_text_is_truncated_and_budgeted(tmp_path: Path, monkeypatch) -> None:
    results_dir = tmp_path / "output/allure-results"
    results_dir.mkdir(parents=True)
    (results_dir / "big-attachment.txt").write_text("0123456789", encoding="utf-8")
    (results_dir / "next-attachment.txt").write_text("abcdef", encoding="utf-8")

    monkeypatch.setattr(export_run_index, "ATTACH_TEXT_LIMIT", 4)
    monkeypatch.setattr(export_run_index, "ATTACH_TOTAL_LIMIT", 4)

    _write(
        results_dir / "r1-result.json",
        _result(
            status="passed",
            attachments=[
                {"name": "big", "source": "big-attachment.txt", "type": "text/plain"},
                {"name": "next", "source": "next-attachment.txt", "type": "text/plain"},
            ],
        ),
    )

    index = export_run_index.build_index(results_dir, repo_root=tmp_path)
    big, nxt = index["runs"][0]["cases"][0]["attachments"]

    assert big["text"] == "0123"
    assert big["truncated"] is True
    assert nxt["omitted"] is True
    assert nxt["text"] is None


def test_attachment_with_unsafe_source_is_metadata_only(tmp_path: Path) -> None:
    results_dir = tmp_path / "output/allure-results"
    results_dir.mkdir(parents=True)
    (tmp_path / "evil.txt").write_text("secret", encoding="utf-8")

    _write(
        results_dir / "r1-result.json",
        _result(
            status="passed",
            attachments=[
                {"name": "evil", "source": "../evil.txt", "type": "text/plain"},
            ],
        ),
    )

    index = export_run_index.build_index(results_dir, repo_root=tmp_path)
    attachment = index["runs"][0]["cases"][0]["attachments"][0]
    assert attachment["text"] is None
    assert attachment["size"] == 0


def test_iso_survives_out_of_range_timestamps() -> None:
    """越界时间戳不能让整包导出失败（旧实现只包住了 astimezone）"""
    assert export_run_index._iso(None) is None
    assert export_run_index._iso(0) is None
    assert export_run_index._iso("not-a-number") is None  # type: ignore[arg-type]
    # Windows 上 10**18 毫秒会直接抛 OSError/OverflowError
    assert export_run_index._iso(10**18) is None
    # 正常时间戳仍然带时区偏移
    assert export_run_index._iso(1_700_000_000_000) is not None
