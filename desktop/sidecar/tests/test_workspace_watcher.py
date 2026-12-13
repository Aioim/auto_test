"""Watcher → invalidation plan → incremental analyze wiring."""

from __future__ import annotations

from dataclasses import dataclass, field

from autotest_core.engines.manifest import parse_manifest
from autotest_core.project import ProjectRootV2
from autotest_core.workspace.watcher import WorkspaceWatcher

from tests.helpers import new_temp_dir

ROOTS = [
    ProjectRootV2("cases", "testCase", "pkg"),
    ProjectRootV2("src", "code", "."),
]


def manifest():
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "watch-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "go", "extensions": [".go"], "testPatterns": ["**/*_test.go"]},
            "runtime": {"kind": "go"},
            "execution": {
                "mode": "command",
                "argv": ["go", "test"],
                "results": {"format": "junit", "dir": "output/junit"},
            },
            "analysis": {
                "adapter": {"command": ["analyzer"]},
                "provides": ["cases"],
                "globalInputs": ["go.mod"],
            },
        }
    )


@dataclass
class FakeWorkspace:
    trust_state: dict = field(default_factory=lambda: {"ok": True})
    available: dict = field(default_factory=lambda: {"cases": True, "data": False})
    invalidated: list = field(default_factory=list)

    def invalidate(self, kind, *, uris=()):
        self.invalidated.append((kind, tuple(uris)))
        return {"kind": kind}


@dataclass
class FakeLifecycle:
    reloads: int = 0
    files: list = field(default_factory=list)

    def reload_all(self):
        self.reloads += 1

    def analyze_files(self, files):
        self.files.append(tuple(files))


def make_watcher(*, running: bool = False):
    root = new_temp_dir()
    workspace = FakeWorkspace()
    lifecycle = FakeLifecycle()
    events: list[tuple[str, dict]] = []
    watcher = WorkspaceWatcher(
        workspace,
        lifecycle,
        root,
        manifest(),
        ROOTS,
        on_event=lambda name, payload: events.append((name, payload)),
    )
    watcher.set_running(running)
    return watcher, workspace, lifecycle, events


class Change:
    def __init__(self, path: str, kind: str = "changed") -> None:
        self.path = path
        self.kind = kind


def test_global_input_triggers_full_reload() -> None:
    watcher, _, lifecycle, events = make_watcher()
    watcher._on_batch([Change("go.mod")], False)
    assert lifecycle.reloads == 1
    assert lifecycle.files == []
    assert [name for name, _ in events] == ["workspace.build", "workspace.build"]


def test_test_file_triggers_incremental_analyze() -> None:
    watcher, _, lifecycle, _ = make_watcher()
    watcher._on_batch([Change("pkg/user_test.go"), Change("pkg/order_test.go")], False)
    assert lifecycle.reloads == 0
    assert lifecycle.files == [("pkg/order_test.go", "pkg/user_test.go")]


def test_code_change_triggers_full_reload() -> None:
    watcher, _, lifecycle, _ = make_watcher()
    watcher._on_batch([Change("src/app.go")], False)
    assert lifecycle.reloads == 1


def test_results_dir_ignored_while_running() -> None:
    watcher, _, lifecycle, _ = make_watcher(running=True)
    watcher._on_batch([Change("output/junit/junit.xml")], False)
    assert lifecycle.reloads == 0
    assert lifecycle.files == []


def test_untrusted_or_disabled_analyzer_does_nothing() -> None:
    watcher, workspace, lifecycle, _ = make_watcher()
    workspace.trust_state = {"ok": False}
    watcher._on_batch([Change("pkg/user_test.go")], False)
    assert lifecycle.reloads == 0
    assert lifecycle.files == []


def test_deleted_files_are_removed_before_analyze() -> None:
    watcher, workspace, lifecycle, _ = make_watcher()
    watcher._on_batch([Change("pkg/user_test.go", "deleted")], False)
    assert workspace.invalidated == [("cases", ("pkg/user_test.go",))]
    assert lifecycle.files == [("pkg/user_test.go",)]


def test_truncated_batch_forces_full_reload() -> None:
    watcher, _, lifecycle, _ = make_watcher()
    watcher._on_batch([], True)
    assert lifecycle.reloads == 1


def test_start_is_idempotent_and_never_reprimes() -> None:
    """``workspace.get`` calls ``start`` on every read; prime() must run once.

    Re-priming resets the baseline and clears the pending batch, which dropped
    a real edit waiting for its debounce window (probe_watcher_prime.py).
    """
    watcher, _, _, _ = make_watcher()
    calls: list[int] = []
    inner = watcher._watcher
    original = inner.prime

    def counting_prime() -> None:
        calls.append(1)
        original()

    inner.prime = counting_prime  # type: ignore[method-assign]
    try:
        watcher.start()
        watcher.start()
        watcher.start()
    finally:
        watcher.stop()
    assert len(calls) == 1
    # A stopped watcher restarts with a fresh baseline.
    watcher.start()
    watcher.stop()
    assert len(calls) == 2


def test_lifecycle_failure_does_not_crash_watcher() -> None:
    watcher, _, lifecycle, events = make_watcher()

    def boom():
        raise RuntimeError("analyzer died")

    lifecycle.reload_all = boom  # type: ignore[method-assign]
    watcher._on_batch([Change("go.mod")], False)
    assert any(payload.get("state") == "error" for name, payload in events)
