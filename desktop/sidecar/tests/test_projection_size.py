"""文件级去重：`workspace.get(cases)` 的体积与还原契约。

验收 #11：2 万条用例一次传输 < 1MB。去重把「每个 case 重复一遍的东西」提到
unit 上——key 的公共前缀、locator 的文件路径、与 key 末段同名的 title。

``workspace.cases`` 已删除；这些断言直接跑在 v2 瘦投影 ``service.get("cases")``
上，也就是前端真正收到的那份载荷。
"""

from __future__ import annotations

import json
from typing import Any

from autotest_core.engines.manifest import parse_manifest
from autotest_core.project import ProjectRootV2
from autotest_core.workspace.index import UnitRecord
from autotest_core.workspace.service import WorkspaceServiceV2

from tests.helpers import new_temp_dir

FILES = 400
PER_FILE = 50

ROOTS = [ProjectRootV2("cases", "testCase", "tests")]


def case_manifest() -> Any:
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "size-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "python", "extensions": [".py"]},
            "runtime": {"kind": "python"},
            "analysis": {
                "adapter": {"command": ["analyzer"]},
                "provides": ["cases"],
            },
        }
    )


def case_unit(uri: str, cases: list[dict]) -> UnitRecord:
    return UnitRecord(
        kind="cases",
        uri=uri,
        version="v1",
        inputs=(uri,),
        payload={"cases": cases},
    )


def service_with(uri: str, cases: list[dict]) -> WorkspaceServiceV2:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    service.index.replace_all("cases", [case_unit(uri, cases)])
    return service


def fixture(*, with_titles: bool) -> WorkspaceServiceV2:
    """A pytest-shaped tree: 20k cases, class methods, locator per case."""
    units = []
    for file_index in range(FILES):
        uri = f"tests/test_mod_{file_index:03d}.py"
        module = f"TestMod{file_index:03d}"
        cases = []
        for slot in range(PER_FILE):
            number = file_index * PER_FILE + slot
            leaf = f"test_case_{number:05d}"
            case = {
                "key": f"{uri}::{module}.{leaf}",
                "title": f"用例 {number:05d}" if with_titles else leaf,
                "locator": {
                    "uri": uri,
                    "line": 5 + slot,
                    "endLine": 6 + slot,
                },
                "resultKeys": [f"junit:{module}#{leaf}"],
                "runTarget": f"{uri}::{module}.{leaf}",
                "traits": {
                    "framework": "pytest",
                    "suite": [module],
                    "tags": [],
                    "params": [],
                    "dataRefs": [],
                    "skip": None,
                },
            }
            cases.append(case)
        units.append(case_unit(uri, cases))
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    service.index.replace_all("cases", units)
    return service


def encoded_size(payload: dict) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    )


def test_20k_cases_projection_is_under_one_megabyte() -> None:
    payload = fixture(with_titles=False).get("cases")
    assert payload["available"] is True
    total = sum(len(unit["payload"]["cases"]) for unit in payload["units"])
    assert total == FILES * PER_FILE
    size = encoded_size(payload)
    assert size < 1024 * 1024, f"{size / 1024:.0f}KB"


def test_explicit_titles_stay_under_two_megabytes() -> None:
    """标题是数据：每条都不同时体积翻倍，仍应远离原始的 4MB。"""
    payload = fixture(with_titles=True).get("cases")
    size = encoded_size(payload)
    assert size < 2 * 1024 * 1024, f"{size / 1024:.0f}KB"


def test_dedupe_is_a_ratio_not_a_record() -> None:
    payload = fixture(with_titles=False).get("cases")
    unit = payload["units"][0]
    assert unit["keyPrefix"] == "tests/test_mod_000.py::TestMod000."
    case = unit["payload"]["cases"][0]
    assert case["key"] == "test_case_00000"
    assert case["line"] == 5
    assert case["endLine"] == 6
    assert "title" not in case
    assert "tags" not in case
    assert "locator" not in case


def test_case_metadata_reaches_the_projection_without_source_details() -> None:
    service = service_with(
        "tests/test_a.py",
        [
            {
                "key": "tests/test_a.py::test_meta",
                "title": "创建用户",
                "locator": {"uri": "tests/test_a.py", "line": 3, "endLine": 7},
                "traits": {
                    "tags": ["smoke"],
                    "feature": "登录",
                    "story": "账号",
                    "severity": "critical",
                    "doc": "创建用户",
                    "skip": {"reason": "缺少 API 环境", "source": "skipif"},
                    "fixtures": ["client", "db"],
                    "decorators": ["@pytest.mark.smoke"],
                    "signature": "()",
                    "defLine": ["def test_meta():"],
                },
            }
        ],
    )
    case = service.get("cases")["units"][0]["payload"]["cases"][0]
    assert case["endLine"] == 7
    assert case["feature"] == "登录"
    assert case["story"] == "账号"
    assert case["severity"] == "critical"
    assert case["doc"] == "创建用户"
    assert case["skip"] == {"reason": "缺少 API 环境", "source": "skipif"}
    assert case["fixtures"] == ["client", "db"]
    assert case["tags"] == ["smoke"]
    assert "decorators" not in case
    assert "defLine" not in case


def test_prefix_plus_local_restores_every_key() -> None:
    service = service_with(
        "pkg/user_test.go",
        [
            {"key": "pkg/user.TestCreate", "title": "TestCreate"},
            {"key": "pkg/user.TestDelete", "title": "TestDelete"},
            {"key": "pkg/user.TestList", "title": "TestList"},
        ],
    )
    unit = service.get("cases")["units"][0]
    restored = [unit["keyPrefix"] + case["key"] for case in unit["payload"]["cases"]]
    assert restored == ["pkg/user.TestCreate", "pkg/user.TestDelete", "pkg/user.TestList"]


def test_no_prefix_without_a_shared_boundary() -> None:
    service = service_with(
        "tests/test_a.py",
        [
            {"key": "a", "title": "a"},
            {"key": "b", "title": "b"},
        ],
    )
    unit = service.get("cases")["units"][0]
    assert "keyPrefix" not in unit
    assert [case["key"] for case in unit["payload"]["cases"]] == ["a", "b"]


def test_title_is_kept_when_it_differs_from_the_key_leaf() -> None:
    service = service_with(
        "tests/test_a.py",
        [
            {"key": "tests/test_a.py::test_add", "title": "新增用户"},
            {"key": "tests/test_a.py::test_del", "title": "test_del"},
        ],
    )
    first, second = service.get("cases")["units"][0]["payload"]["cases"]
    assert first["title"] == "新增用户"
    assert "title" not in second


def test_tags_are_carried_only_when_present() -> None:
    service = service_with(
        "tests/test_a.py",
        [
            {
                "key": "tests/test_a.py::test_slow",
                "title": "test_slow",
                "traits": {"framework": "pytest", "tags": ["slow"]},
            },
            {
                "key": "tests/test_a.py::test_fast",
                "title": "test_fast",
                "traits": {"framework": "pytest", "tags": []},
            },
        ],
    )
    slow, fast = service.get("cases")["units"][0]["payload"]["cases"]
    assert slow["tags"] == ["slow"]
    assert "tags" not in fast


def test_no_prefix_when_a_key_equals_the_prefix() -> None:
    """去重不能让某个 case 的 key 投影成空串。"""
    service = service_with(
        "tests/test_a.py",
        [
            {"key": "tests/test_a.py::TestA.", "title": "TestA."},
            {"key": "tests/test_a.py::TestA.test_one", "title": "test_one"},
        ],
    )
    unit = service.get("cases")["units"][0]
    assert "keyPrefix" not in unit
    assert [case["key"] for case in unit["payload"]["cases"]] == [
        "tests/test_a.py::TestA.",
        "tests/test_a.py::TestA.test_one",
    ]


def test_unit_detail_keeps_the_full_case() -> None:
    """去重只发生在投影上；`workspace.unit` 仍是完整对象。"""
    service = fixture(with_titles=False)
    case = service.unit("tests/test_mod_000.py")["payload"]["cases"][0]
    assert case["key"] == "tests/test_mod_000.py::TestMod000.test_case_00000"
    assert case["locator"]["endLine"] == 6
    assert case["resultKeys"] == ["junit:TestMod000#test_case_00000"]
    assert case["traits"]["framework"] == "pytest"
