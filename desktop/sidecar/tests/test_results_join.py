"""Result→case join contract (design doc 4.6)."""

from __future__ import annotations

from autotest_core.results.join import join_results, normalize_title

CASES = [
    {
        "key": "pkg/user.TestCreateUser",
        "title": "TestCreateUser",
        "locator": {"uri": "pkg/user_test.go"},
        "resultKeys": ["junit:pkg/user#TestCreateUser"],
    },
    {
        "key": "com.acme.UserTest#testCreate",
        "title": "testCreate",
        "locator": {"uri": "src/test/java/com/acme/UserTest.java"},
        "resultKeys": ["junit:com.acme.UserTest#testCreate"],
    },
    {
        "key": "pkg/user.TestListUsers",
        "title": "TestListUsers",
        "locator": {"uri": "pkg/user_test.go"},
        "resultKeys": ["junit:pkg/user#TestListUsers"],
    },
]


def test_normalize_title() -> None:
    assert normalize_title("testCreate(int)[1]") == "testcreate"
    assert normalize_title("Test Create (a) [b]") == "test create"
    assert normalize_title("  Mixed   CASE ") == "mixed case"


def test_alias_match() -> None:
    results = [
        {
            "resultKeys": ["junit:pkg/user#TestCreateUser"],
            "title": "TestCreateUser",
            "status": "passed",
            "durationMs": 10,
        }
    ]
    outcome = join_results(CASES, results)
    assert outcome.matched_count == 1
    assert outcome.matched[0]["key"] == "pkg/user.TestCreateUser"
    assert outcome.matched[0]["matchedBy"] == "alias"
    assert outcome.by_case["pkg/user.TestCreateUser"][0]["status"] == "passed"
    assert outcome.unmatched == []


def test_key_match_precedes_alias() -> None:
    cases = [dict(CASES[0], key="junit:pkg/user#TestCreateUser")]
    results = [{"resultKeys": ["junit:pkg/user#TestCreateUser"], "title": "x"}]
    outcome = join_results(cases, results)
    assert outcome.matched[0]["matchedBy"] == "key"


def test_heuristic_match_uses_file_and_normalized_title() -> None:
    results = [
        {
            "resultKeys": ["junit:com.acme.UserTest#testCreate(int)[1]"],
            "title": "testCreate(int)[1]",
            "file": "src/test/java/com/acme/UserTest.java",
            "status": "failed",
        }
    ]
    outcome = join_results(CASES, results)
    assert outcome.matched_count == 1
    assert outcome.matched[0]["key"] == "com.acme.UserTest#testCreate"
    assert outcome.matched[0]["matchedBy"] == "heuristic"
    assert outcome.matched[0]["status"] == "failed"


def test_heuristic_can_be_disabled() -> None:
    results = [
        {
            "resultKeys": ["junit:other#testCreate"],
            "title": "testCreate",
            "file": "src/test/java/com/acme/UserTest.java",
        }
    ]
    outcome = join_results(CASES, results, order=["key", "resultKeys"])
    assert outcome.matched == []
    assert len(outcome.unmatched) == 1
    assert outcome.unmatched[0]["title"] == "testCreate"
    assert outcome.unmatched[0]["resultKeys"] == ["junit:other#testCreate"]


def test_unmatched_is_never_passed() -> None:
    results = [{"resultKeys": ["junit:pkg#Ghost"], "title": "Ghost", "status": "passed"}]
    outcome = join_results(CASES, results)
    assert outcome.matched == []
    assert outcome.unmatched[0]["status"] == "passed"
    assert outcome.matched_count == 0


def test_parameterized_results_share_one_case() -> None:
    results = [
        {
            "resultKeys": ["junit:com.acme.UserTest#testCreate(int)[1]"],
            "title": "testCreate(int)[1]",
            "file": "src/test/java/com/acme/UserTest.java",
            "status": "passed",
        },
        {
            "resultKeys": ["junit:com.acme.UserTest#testCreate(int)[2]"],
            "title": "testCreate(int)[2]",
            "file": "src/test/java/com/acme/UserTest.java",
            "status": "failed",
        },
    ]
    outcome = join_results(CASES, results)
    entries = outcome.by_case["com.acme.UserTest#testCreate"]
    assert len(entries) == 2
    assert [entry["status"] for entry in entries] == ["passed", "failed"]


def test_heuristic_ambiguous_warns_and_leaves_unmatched() -> None:
    cases = [
        {"key": "a", "title": "Same", "locator": {"uri": "f.go"}},
        {"key": "b", "title": "Same", "locator": {"uri": "f.go"}},
    ]
    outcome = join_results(
        cases, [{"resultKeys": ["junit:#Same"], "title": "Same", "file": "f.go"}]
    )
    assert outcome.matched == []
    assert len(outcome.unmatched) == 1
    assert outcome.warnings
