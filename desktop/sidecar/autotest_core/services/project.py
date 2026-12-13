"""Project opening and validation for the v2 project configuration.

A project is a directory the user picked plus a *project configuration* (engine
id + roots) stored in app data. The descriptor
``<project>/.autotest/autotest.project.yaml`` is generated from that
configuration; it is never hand-written and never the source of truth. The
engine is resolved from the project directory or the v2 registry -- the host
never infers it from the directory layout any more, just as it never infers the
project's test/data roots from an engine's conventions.

Missing pieces degrade instead of failing: no configuration, no engine, or an
untrusted engine still opens the project read-only, with warnings the UI can
explain. A ``schemaVersion: 1`` descriptor is never read: it fails with
``E_SCHEMA_V2_REQUIRED`` so the user rebuilds it once as v2. A descriptor at the
old project-root location is ignored (and reported), because a single location
must win.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..engines.builtin import BUILTIN_PYTEST_ID, ensure_bundled
from ..engines.manifest import MANIFEST_FILE, ManifestError, load_manifest
from ..engines.toolchain import (
    detect_pythons,
    project_python,
    python_executable,
)
from ..errors import ENGINE_NOT_FOUND, PROJECT_INVALID, PROJECT_NOT_FOUND, RpcError
from ..log import get_logger
from ..path_policy import PathError, PathPolicy, RootRule
from ..project import (
    PROJECT_FILE,
    PROJECT_RELATIVE,
    ProjectFileV2,
    ProjectFileV2Error,
    ProjectRootV2,
    legacy_project_file_path,
    load_project_file_v2,
    normalize_roots,
    project_file_path,
    write_project_file_v2,
)
from ..state import utc_now
from . import git as git_service
from .edit import EditBackups
from .files import FileService
from .pytest_config import junitxml_conflict, read_pytest_config
from .scan import (
    GENERIC_DATA_PATTERNS,
    GENERIC_TEST_PATTERNS,
    find_project_engine,
    scan_tree,
)
from .scan import (
    check_paths as _check_scan_paths,
)

if TYPE_CHECKING:
    from ..context import Context

logger = get_logger("project")

#: Shown when a project descriptor predates the v2 schema. Stable by design: the
#: UI keys its "rebuild the project file" action on the code, not the sentence.
SCHEMA_V2_REQUIRED_MESSAGE = (
    "项目文件仍是 schemaVersion: 1，请用配置重新生成 "
    ".autotest/autotest.project.yaml（schemaVersion: 2）"
)

#: ``save_project_config(python=...)`` sentinel: omitted means "keep".
_UNSET = object()


@dataclass
class Project:
    id: str
    name: str
    root: Path
    roots: list[RootRule]
    policy: PathPolicy
    files: FileService
    backups: EditBackups
    #: v2 descriptor; ``None`` when the directory has no project file.
    v2: ProjectFileV2 | None
    healthy: bool
    git: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    opened_at: str = field(default_factory=utc_now)
    #: Bound engine facts (``None`` for a project without an engine). The UI's
    #: editing gate (``profile``) is computed here, never in the frontend.
    engine: dict[str, Any] | None = None
    engine_root: str | None = None
    #: The interpreter ``{python}`` resolves to for this project (absolute).
    python: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "root": str(self.root),
            "projectFileV2": self.v2.describe() if self.v2 is not None else None,
            "schemaVersion": 2,
            "engine": self.engine,
            "engineRoot": self.engine_root,
            "python": self.python,
            "roots": [rule.describe() for rule in self.roots],
            "writableRoots": [
                rule.id
                for rule in self.roots
                if rule.writable and rule.origin == "project"
            ],
            "healthy": self.healthy,
            "git": self.git,
            "warnings": self.warnings,
            "openedAt": self.opened_at,
        }


def project_id(root: Path) -> str:
    basis = os.path.normcase(str(root.resolve())).encode("utf-8")
    return hashlib.sha256(basis).hexdigest()[:12]


def _repo_hint() -> Path | None:
    """Best-effort workspace root for project roots stored as ``"."``."""
    if raw := os.environ.get("AUTOTEST_REPO_ROOT"):
        candidate = Path(raw).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
    starts = [Path(__file__).resolve(), Path.cwd().resolve()]
    for start in starts:
        for parent in start.parents:
            if (parent / "engine" / MANIFEST_FILE).is_file() or project_file_path(parent).is_file():
                return parent
    return None


def _resolve_dir(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {"code": "E_PROJECT_INVALID", "message": "path 不能为空"},
        )
    expanded = Path(os.path.expandvars(raw)).expanduser()
    if not expanded.is_absolute():
        base = _repo_hint() or Path.cwd()
        expanded = base / expanded
    try:
        root = expanded.resolve()
    except OSError as exc:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "path": str(expanded), "detail": str(exc)},
        ) from exc
    if not root.exists():
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {
                "code": "E_PROJECT_NOT_FOUND",
                "message": "目录不存在（先确认路径，再添加项目）",
                "path": str(root),
            },
        )
    if not root.is_dir():
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {
                "code": "E_PROJECT_INVALID",
                "message": "路径不是目录",
                "path": str(root),
            },
        )
    return root


def _schema_v2_required(path: Path) -> RpcError:
    """The stable "this is a v1 project file" failure."""
    return RpcError(
        PROJECT_INVALID,
        "SCHEMA_V2_REQUIRED",
        {
            "code": "E_SCHEMA_V2_REQUIRED",
            "stage": "project",
            "message": SCHEMA_V2_REQUIRED_MESSAGE,
            "path": str(path),
        },
    )


def _materialize_project_file(context: Context, root: Path) -> ProjectFileV2 | None:
    """Regenerate ``.autotest/autotest.project.yaml`` from the configuration.

    * configuration present -> write it (an identical file is left alone) and
      read it back, so the descriptor and the configuration can never drift;
    * no configuration but a descriptor exists -> adopt it as the configuration
      (a project cloned with one, or a reset store), then write it back;
    * neither -> ``None``: the project opens read-only until configured.

    A write failure is a project error, not "no configuration": reporting the
    latter would show a saved configuration while the project stays read-only.
    """
    store = context.project_configs
    config = store.get(root)
    if config is None:
        existing = load_project_file_v2(root)
        if existing is not None:
            config = store.adopt(root, existing)
            logger.info("project config adopted from descriptor", extra={"root": str(root)})
    if config is None:
        return None
    try:
        write_project_file_v2(root, config.roots, engine_id=config.engine_id)
    except OSError as exc:
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {
                "code": "E_PROJECT_INVALID",
                "message": f"写入 {PROJECT_RELATIVE} 失败",
                "path": str(project_file_path(root)),
                "detail": str(exc),
            },
        ) from exc
    return load_project_file_v2(root)


def open_project(
    context: Context,
    raw_path: str,
    *,
    save: bool = True,
    engine_id: str | None = None,
) -> Project:
    root = _resolve_dir(raw_path)
    # The product supports pytest only: a pytest project opens as itself, with
    # the bundled engine, and needs no engine manifest of its own. An explicit
    # engine id (IPC) or a saved engine choice always wins.
    auto_bound = False
    if engine_id is None:
        auto_bound = _auto_configure_builtin(context, root)
    try:
        project_file = _materialize_project_file(context, root)
    except ProjectFileV2Error as exc:
        if exc.code == "E_SCHEMA_V2_REQUIRED":
            raise _schema_v2_required(exc.path or project_file_path(root)) from exc
        raise RpcError(PROJECT_INVALID, "PROJECT_INVALID", exc.as_data()) from exc
    return _open_v2_project(
        context,
        root,
        project_file,
        save=save,
        engine_id=engine_id,
        auto_bound=auto_bound,
    )


def _auto_configure_builtin(context: Context, root: Path) -> bool:
    """Bind the bundled pytest engine when ``root`` is a pytest project.

    This is the "add a directory and it works" path: no manifest, no registry
    step, no trust prompt for app-shipped code. Nothing is written unless the
    directory actually looks like a pytest project, and a read-only directory
    degrades to the previous read-only open instead of failing.

    The saved configuration and the generated descriptor are updated together
    so the UI cannot show "no engine" while the workspace is running on one.
    """
    config = context.project_configs.get(root)
    if config is not None and config.engine_id:
        return False
    if config is None:
        try:
            descriptor = load_project_file_v2(root)
        except ProjectFileV2Error:
            # Let ``_materialize_project_file`` report the real schema problem.
            return False
        if descriptor is not None and descriptor.engine_id:
            return False
        declared = descriptor.roots if descriptor is not None else ()
    else:
        declared = config.roots
    try:
        scan = scan_tree(root)
    except OSError:
        return False
    if not (scan.get("pytest") or {}).get("detected"):
        return False
    roots = tuple(declared) or derive_pytest_roots(scan)
    try:
        context.project_configs.set(
            root, engine_id=BUILTIN_PYTEST_ID, roots=roots
        )
        write_project_file_v2(root, roots, engine_id=BUILTIN_PYTEST_ID)
    except OSError:
        # Read-only project directory: keep the previous configuration (if any)
        # and fall back to the read-only open.
        if config is None:
            context.project_configs.remove(root)
        else:
            context.project_configs.set(
                root, engine_id=config.engine_id, roots=config.roots
            )
        return False
    logger.info(
        "pytest project auto-bound to bundled engine",
        extra={"root": str(root), "roots": [item.id for item in roots]},
    )
    return True


_ROOT_ID_RE = re.compile(r"[^a-z0-9._-]+")
#: Auto-configuration stays conservative: a handful of disjoint suites is
#: normal, dozens of roots is a configuration the user should make by hand.
MAX_AUTO_ROOTS = 3


def _covers(parent: str, child: str) -> bool:
    """Whether ``parent`` is ``child`` or one of its ancestors (``.`` covers all)."""
    if parent == ".":
        return True
    return child == parent or child.startswith(f"{parent}/")


def derive_pytest_roots(scan: dict[str, Any]) -> tuple[ProjectRootV2, ...]:
    """Roots derived from the scan's strongest pytest suggestions.

    ``_candidates`` aggregates split suites under their shallow parent
    (``tests/api`` + ``tests/e2e`` -> ``tests``) and also keeps the leaves. The
    cover below takes the first few **disjoint** candidates, so a project with
    ``tests/`` and ``qa/`` keeps both suites instead of silently dropping one,
    while overlapping leaves are folded into the parent that already covers
    them. The same rule guards the ``testData`` root: it is added only when it
    is a separate directory, never the project root or a child of a case root.
    """
    suggestions = scan.get("suggestions") or {}
    selected: list[str] = []
    for item in suggestions.get("testCase") or []:
        path = str(item.get("path") or ".")
        if any(_covers(chosen, path) for chosen in selected):
            continue
        # A shallower candidate found later subsumes leaves already picked.
        selected = [chosen for chosen in selected if not _covers(path, chosen)]
        selected.append(path)
        if len(selected) >= MAX_AUTO_ROOTS:
            break
    if not selected:
        return ()

    roots: list[ProjectRootV2] = []
    used: set[str] = set()
    for path in selected:
        roots.append(
            ProjectRootV2(id=_unique_root_id(_root_id(path, "cases"), used), kind="testCase", path=path)
        )
    for item in suggestions.get("testData") or []:
        path = str(item.get("path") or ".")
        if path == "." or any(_covers(case_path, path) for case_path in selected):
            continue
        roots.append(
            ProjectRootV2(id=_unique_root_id(_root_id(path, "data"), used), kind="testData", path=path)
        )
        break
    return tuple(roots)


def _unique_root_id(base: str, used: set[str]) -> str:
    root_id = base
    suffix = 2
    while root_id in used:
        root_id = f"{base}-{suffix}"[:32]
        suffix += 1
    used.add(root_id)
    return root_id


def _root_id(path: str, fallback: str) -> str:
    if path == ".":
        return fallback
    name = path.rsplit("/", 1)[-1].lower()
    cleaned = _ROOT_ID_RE.sub("-", name).strip("-._")
    if not cleaned:
        return fallback
    if not cleaned[0].isalpha():
        cleaned = f"root-{cleaned}"
    if cleaned == "engine":
        cleaned = "engine-root"
    return cleaned[:32]


def _resolve_manifest(
    context: Context,
    root: Path,
    engine_id: str,
    *,
    explicit: bool,
) -> tuple[Any, list[str]]:
    """Find ``engine_id`` locally or in the registry.

    An explicitly requested engine that cannot be resolved is an error: the
    user named it, so silently opening with another (or none) would be wrong.
    """
    warnings: list[str] = []
    candidate = root / MANIFEST_FILE
    if candidate.is_file():
        try:
            loaded = load_manifest(candidate)
        except ManifestError as exc:
            warnings.append(f"引擎清单无法加载：{exc}")
        else:
            if loaded.id != engine_id:
                warnings.append(
                    f"引擎清单 id={loaded.id} 与项目声明 {engine_id} 不一致"
                )
            else:
                return loaded, warnings
    if engine_id == BUILTIN_PYTEST_ID:
        # The bundled engine is app code; its registration is a host detail.
        # Resolving it here is what lets a pytest project bind it without the
        # user registering anything. A disabled entry still means "no engine".
        registered = context.registry_v2.find(engine_id)
        if registered is None or registered.enabled:
            bundled = ensure_bundled(context)
            if bundled is not None and bundled.id == engine_id:
                return bundled, warnings
    entry = context.registry_v2.find(engine_id)
    if entry is not None and entry.enabled:
        try:
            loaded = load_manifest(entry.root)
        except ManifestError as exc:
            warnings.append(f"注册引擎清单无法加载：{exc}")
        else:
            if loaded.id == engine_id:
                return loaded, warnings
    elif entry is not None:
        warnings.append(f"引擎 {entry.id} 已被禁用，按无引擎打开")
    else:
        # 引擎可能就在项目目录里（引擎仓库、随项目附带的引擎包）：按 id 找一次。
        # 只读、且有深度上限；找到的引擎仍需信任才会启动分析。
        local = find_project_engine(root, engine_id)
        if local is not None:
            try:
                loaded = load_manifest(local["directory"])
            except ManifestError as exc:
                warnings.append(f"项目内的引擎清单无法加载：{exc}")
            else:
                if loaded.id == engine_id:
                    warnings.append(
                        f"引擎来自项目目录内的 {local['path']}（不是注册表安装）"
                    )
                    return loaded, warnings
    if explicit:
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {
                "code": "E_ENGINE_NOT_FOUND",
                "engineId": engine_id,
                "projectRoot": str(root),
            },
        )
    warnings.append("没有找到本地或已注册的 v2 引擎：按无引擎（L0/L1）打开")
    return None, warnings


def _open_v2_project(
    context: Context,
    root: Path,
    project_file: ProjectFileV2 | None,
    *,
    save: bool,
    engine_id: str | None = None,
    auto_bound: bool = False,
) -> Project:
    """Open a ``schemaVersion: 2`` project: no analyzer is spawned here."""
    from ..analysis.lifecycle import AnalyzerLifecycle
    from ..workspace.service import WorkspaceServiceV2
    from ..workspace.watcher import WorkspaceWatcher

    warnings: list[str] = []
    wanted = engine_id or (project_file.engine_id if project_file is not None else None)
    manifest = None
    if wanted:
        manifest, warnings = _resolve_manifest(
            context, root, wanted, explicit=engine_id is not None
        )
    elif project_file is None:
        warnings.append(
            f"项目缺少 {PROJECT_RELATIVE}：当前为只读打开，"
            "在「项目配置」页保存引擎与根后自动生成"
        )
    if auto_bound and manifest is not None:
        warnings.append(
            "目录里没有引擎清单：已按 pytest 项目使用内置引擎，"
            "自动配置了用例根（可在「项目配置」调整）"
        )
    legacy = legacy_project_file_path(root)
    if legacy.is_file():
        warnings.append(
            f"根目录的 {PROJECT_FILE} 已不再读取："
            f"项目配置统一生成在 {PROJECT_RELATIVE}"
        )
    roots = (
        [ProjectRootV2(id=item.id, kind=item.kind, path=item.path) for item in project_file.roots]
        if project_file is not None
        else []
    )
    if not roots:
        warnings.append("项目没有声明任何根（roots），用例/数据页将为空")
    if manifest is not None and manifest.id == BUILTIN_PYTEST_ID:
        conflict = junitxml_conflict(root)
        if conflict is not None:
            warnings.append(
                f"pytest 配置（{conflict.path.name}）的 addopts 已声明 "
                f"--junitxml={conflict.junitxml}：应用运行 pytest 时会用应用自己的"
                "结果路径（后加参数生效），直接在终端运行 pytest 不受影响"
            )
    authoring_kinds = (
        {rule.root_kind for rule in manifest.authoring.roots}
        if manifest is not None
        else set()
    )
    try:
        policy = PathPolicy.build(
            root,
            engine_root=manifest.root if manifest is not None else None,
            project_roots=roots,
            authoring_kinds=authoring_kinds,
        )
    except PathError as exc:
        raise RpcError(PROJECT_INVALID, "PROJECT_INVALID", exc.as_data()) from exc
    if context.state.warning:
        warnings.append(context.state.warning)
    # Resolve the interpreter once, here: the workspace payload, the analyzer
    # spawn, the preflight and ``run.start`` must all see the same project
    # choice. ``python_executable`` is pure path resolution (no spawn).
    python = (
        project_python(context.project_configs, root, engine_root=manifest.root)
        if manifest is not None
        else None
    )
    project = Project(
        id=project_id(root),
        name=root.name or str(root),
        root=root,
        roots=list(policy.project_rules()),
        policy=policy,
        files=FileService({rule.id: rule.path for rule in policy.rules()}),
        backups=EditBackups(root),
        v2=project_file,
        healthy=False,
        git=git_service.status(root),
        warnings=_dedupe(warnings),
        python=python,
    )
    context.set_project(project)
    workspace = WorkspaceServiceV2(root, roots, manifest, python=python)

    def emit(name: str, payload: dict[str, Any]) -> None:
        if context.event_sink is not None:
            context.event_sink(name, payload)

    workspace.event_sink = emit
    trust_ok = False
    if manifest is not None:
        scope = "project" if manifest.kind == "project" else "installed"
        state = context.trust_v2.check(manifest, scope=scope)
        trust_ok = state.ok
        workspace.set_trust(state.as_dict())
        if not state.ok:
            warnings.append(
                f"引擎未受信任：{'；'.join(state.reasons) or '需要确认'}（不会启动 Analyzer）"
            )
    project.healthy = trust_ok
    if manifest is not None:
        project.engine = {
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "kind": manifest.kind,
            "root": str(manifest.root),
            "trusted": trust_ok,
            "profile": manifest.profile(trusted=trust_ok),
        }
        project.engine_root = str(manifest.root)
    project.warnings = _dedupe(warnings)
    analyzer = AnalyzerLifecycle(context, workspace)
    watcher = WorkspaceWatcher(
        workspace,
        analyzer,
        root,
        manifest,
        roots,
        on_event=emit,
    )
    workspace.set_loader(analyzer.load)
    workspace.set_rows_loader(analyzer.rows)
    workspace.set_watcher(watcher)
    context.set_workspace_v2(project_file, workspace, analyzer, watcher)
    if save:
        context.state.remember_project(root, project.name)
    logger.info(
        "v2 project opened",
        extra={
            "root": str(root),
            "engine": manifest.id if manifest is not None else None,
            "roots": [item.id for item in roots],
        },
    )
    return project


def open_saved_project(context: Context) -> str | None:
    """Reopen the last project on startup; never fail server startup."""
    raw = context.state.current_path()
    if not raw:
        return None
    try:
        open_project(context, raw, save=False)
    except RpcError as error:
        logger.warning(
            "saved project could not be reopened",
            extra={"path": raw, "detail": error.message},
        )
        return f"上次的项目无法打开：{raw}（{error.message}）"
    return None


def _validation_failure(root: Path, error: Any) -> dict[str, Any]:
    return {
        "valid": False,
        "root": str(root),
        "schemaVersion": 2,
        "projectFile": None,
        "projectFileV2": None,
        "engine": None,
        "checks": [
            {
                "name": "projectFile",
                "status": "error",
                "message": getattr(error, "message", str(error)),
                "detail": str(getattr(error, "path", "") or "") or None,
            }
        ],
        "warnings": [getattr(error, "message", str(error))],
        "git": git_service.status(root),
    }


def _validate_v2_project(
    root: Path,
    project_file: ProjectFileV2 | None,
    *,
    context: Context,
) -> dict[str, Any]:
    from ..engines.preflight import check_tools

    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    def check(
        name: str,
        ok: bool,
        message: str,
        detail: str | None = None,
        *,
        fail: str | None = None,
        warn: bool = False,
    ) -> None:
        """Append one check; ``fail`` is the message used when ``ok`` is False.

        ``warn=True`` makes a failed check advisory (``valid`` stays True): a
        project that is not a Git repository, or one with no roots yet, is
        usable, and the UI must not report it as broken.
        """
        checks.append(
            {
                "name": name,
                "status": "ok" if ok else ("warn" if warn else "error"),
                "message": message if ok else (fail or message),
                **({"detail": detail} if detail else {}),
            }
        )

    check(
        "root",
        root.is_dir(),
        "项目目录存在",
        str(root),
        fail="项目目录不存在",
    )
    manifest = None
    python: str | None = None
    if project_file is None:
        checks.append(
            {
                "name": "projectFile",
                "status": "warn",
                "message": f"缺少 {PROJECT_RELATIVE}（项目未配置或尚未生成，当前只读打开）",
            }
        )
    else:
        check("projectFile", True, f"{PROJECT_RELATIVE} 可读", str(project_file.path))
        if project_file.engine_id:
            # Same resolution as ``project.open``: local manifest, bundled
            # engine, registry, then an engine embedded in the project. Without
            # this, a project bound to ``builtin-pytest`` would report a
            # missing manifest in 体检 just because it ships no yaml of its own.
            loaded, resolve_warnings = _resolve_manifest(
                context, root, project_file.engine_id, explicit=False
            )
            warnings.extend(resolve_warnings)
            if loaded is None:
                check(
                    "engine",
                    False,
                    "引擎清单缺失（项目根、内置引擎与注册表都没有）",
                )
            else:
                manifest = loaded
                config = context.project_configs.get(root)
                python = python_executable(
                    root,
                    engine_root=loaded.root,
                    override=config.python if config is not None else None,
                )
                where = ""
                if loaded.root != root:
                    try:
                        loaded.root.relative_to(root)
                    except ValueError:
                        pass
                    else:
                        where = "（项目内）"
                check(
                    "engine",
                    True,
                    f"引擎 {loaded.id} {loaded.version}{where}",
                    str(loaded.root),
                )
                check(
                    "python",
                    Path(python).is_file() or shutil.which(python) is not None,
                    f"解释器 {python}",
                    str(python),
                    fail=f"解释器不存在：{python}",
                )
                for tool in check_tools(
                    loaded, project_root=root, python=python
                ):
                    check(f"tool:{tool.name}", tool.ok, tool.message, tool.detail)
        else:
            checks.append(
                {
                    "name": "engine",
                    "status": "warn",
                    "message": "项目没有绑定引擎：按 L0/L1（命令 + 结果）打开",
                }
            )
        for item in project_file.roots:
            target = root / item.path
            check(
                f"root:{item.id}",
                target.is_dir(),
                f"根 {item.id} 存在",
                str(target),
                fail=f"根 {item.id} 不存在",
            )
        if not project_file.roots:
            checks.append(
                {"name": "roots", "status": "warn", "message": "项目没有声明任何根"}
            )
    pytest_config = read_pytest_config(root)
    if pytest_config is not None:
        try:
            relative = pytest_config.path.relative_to(root).as_posix()
        except ValueError:
            relative = pytest_config.path.name
        if pytest_config.junitxml:
            checks.append(
                {
                    "name": "pytestConfig",
                    "status": "warn",
                    "message": (
                        f"{relative} 的 addopts 已声明 "
                        f"--junitxml={pytest_config.junitxml}；应用运行时会追加自己的 "
                        "--junitxml（后加生效），直接运行 pytest 不受影响"
                    ),
                    "detail": pytest_config.addopts[:300]
                    or str(pytest_config.path),
                }
            )
        else:
            check(
                "pytestConfig",
                True,
                f"pytest 配置可读（{relative}）",
                str(pytest_config.path),
            )
    legacy = legacy_project_file_path(root)
    if legacy.is_file():
        checks.append(
            {
                "name": "legacyProjectFile",
                "status": "warn",
                "message": f"根目录的 {PROJECT_FILE} 已不再读取（配置生成在 {PROJECT_RELATIVE}）",
                "detail": str(legacy),
            }
        )
    git = git_service.status(root)
    check(
        "git",
        bool(git.get("available")),
        "Git 仓库可读",
        git.get("reason") if not git.get("available") else None,
        fail="不是 Git 仓库（不阻断）",
        warn=True,
    )
    return {
        "valid": all(item["status"] != "error" for item in checks),
        "root": str(root),
        "schemaVersion": 2,
        "projectFile": None,
        "projectFileV2": project_file.describe() if project_file is not None else None,
        "engine": manifest.describe() if manifest is not None else None,
        "python": python,
        "checks": checks,
        "warnings": _dedupe(warnings),
        "git": git,
    }


def validate_project(context: Context, raw_path: str | None = None) -> dict[str, Any]:
    if raw_path:
        root = _resolve_dir(raw_path)
    elif context.project is not None:
        root = context.project.root
    else:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )

    try:
        project_file = load_project_file_v2(root)
    except ProjectFileV2Error as exc:
        return _validation_failure(root, exc)
    return _validate_v2_project(root, project_file, context=context)


def detect_project_python(
    context: Context, raw_path: str | None = None
) -> dict[str, Any]:
    """Probe candidate interpreters for a project (an explicit UI action).

    Detection spawns short-lived processes, so it is never part of
    ``project.open``; the saved choice and ``python_executable`` are enough for
    normal operation. The returned ``effective`` is what a run would use now.
    """
    if raw_path:
        root = _resolve_dir(raw_path)
    elif context.project is not None:
        root = context.project.root
    else:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    manifest = None
    workspace = context.workspace_v2
    if workspace is not None and workspace.root == root:
        manifest = workspace.manifest
    engine_root = manifest.root if manifest is not None else None
    config = context.project_configs.get(root)
    override = config.python if config is not None else None
    return {
        "schemaVersion": 2,
        "root": str(root),
        "configured": override,
        "effective": python_executable(
            root, engine_root=engine_root, override=override
        ),
        "candidates": detect_pythons(
            root, engine_root=engine_root, override=override
        ),
    }


#: An explicit repair may install one dependency. Bounded so a hung index does
#: not leave the RPC (and the UI button) spinning forever.
PIP_INSTALL_TIMEOUT = 180.0


def repair_project_toolchain(
    context: Context,
    *,
    raw_path: str | None = None,
    install: bool = False,
) -> dict[str, Any]:
    """Pick a working project interpreter and persist the choice.

    This is the backend of the error card's「修复运行环境」action. It probes the
    normal candidate order (saved choice, project/engine virtualenvs, current
    interpreter, PATH), keeps the first one that can actually start *and* has
    pytest when the manifest requires it, then stores it in the project
    configuration so the analyzer, preflight and ``run.start`` all agree.

    A saved path that no longer works is probed first and then skipped -- it
    must not keep winning the resolution just because it is configured. With
    ``install`` set, pytest is installed into the chosen interpreter as a
    separate, explicit step.
    """
    from ..engines.preflight import check_tools

    project = open_or_error(context, raw_path)
    root = project.root
    workspace = context.workspace_v2
    manifest = (
        workspace.manifest
        if workspace is not None and workspace.root == root
        else None
    )
    config = context.project_configs.get(root)
    if manifest is None:
        engine_id = config.engine_id if config is not None else None
        if engine_id is None and project.v2 is not None:
            engine_id = project.v2.engine_id
        if engine_id:
            manifest, _warnings = _resolve_manifest(
                context, root, engine_id, explicit=False
            )

    previous = config.python if config is not None else None
    candidates = detect_pythons(
        root,
        engine_root=manifest.root if manifest is not None else None,
        override=previous,
    )
    needs_pytest = bool(
        manifest is not None
        and any(tool.name == "pytest" for tool in manifest.runtime.tools)
    )
    usable = [item for item in candidates if item.get("ok")]
    preferred = (
        [item for item in usable if item.get("pytest")] if needs_pytest else usable
    )
    chosen = preferred[0] if preferred else (usable[0] if usable else None)
    if chosen is None:
        return {
            "schemaVersion": 2,
            "ok": False,
            "root": str(root),
            "engineId": manifest.id if manifest is not None else None,
            "previousPython": previous,
            "python": None,
            "changed": False,
            "installed": False,
            "checks": [],
            "candidates": candidates,
            "message": "没有找到可用的 Python 解释器",
            "hint": "安装 Python 3.11+，或为项目创建 .venv，然后重新点「修复运行环境」",
            "canInstall": False,
        }

    python = str(chosen["path"])
    roots = (
        config.roots
        if config is not None
        else (project.v2.roots if project.v2 is not None else ())
    )
    engine_id = (
        config.engine_id
        if config is not None
        else (manifest.id if manifest is not None else None)
    )
    context.project_configs.set(
        root, engine_id=engine_id, roots=roots, python=python
    )
    # Keep the already-open objects consistent for the rest of this process;
    # the UI reopens the workspace so the next analysis uses the new value.
    project.python = python
    if workspace is not None and workspace.root == root:
        workspace.python = python

    checks: tuple[Any, ...] = ()
    installed = False
    install_output: str | None = None
    if manifest is not None:
        checks = check_tools(manifest, project_root=root, python=python)
        pytest_failed = any(
            check.name == "pytest" and not check.ok for check in checks
        )
        if install and needs_pytest and pytest_failed:
            installed, install_output = _pip_install_pytest(python, cwd=root)
            checks = check_tools(manifest, project_root=root, python=python)

    ok = all(check.ok for check in checks) if manifest is not None else True
    can_install = bool(
        manifest is not None
        and needs_pytest
        and any(check.name == "pytest" and not check.ok for check in checks)
    )
    if ok:
        message = f"运行环境可用：{python}"
        if installed:
            message += "（已安装 pytest）"
        hint = None
    elif can_install:
        message = f"已选择 {python}，但它的 pytest 不可用（缺失或版本过低）"
        hint = "点「安装/升级 pytest」把它装进这个解释器，或改选其他解释器"
    else:
        failed = [check.message for check in checks if not check.ok]
        message = "；".join(failed) or "运行环境检查未通过"
        hint = "在「项目配置」里改选解释器，或修正该解释器的依赖"
    if install_output:
        message = f"{message}（pip：{install_output[-300:]}）"

    return {
        "schemaVersion": 2,
        "ok": ok,
        "root": str(root),
        "engineId": manifest.id if manifest is not None else None,
        "previousPython": previous,
        "python": python,
        "changed": previous != python,
        "installed": installed,
        "checks": [check.as_dict() for check in checks],
        "candidates": candidates,
        "message": message,
        "hint": hint,
        "canInstall": can_install,
    }


def _pip_install_pytest(python: str, *, cwd: Path) -> tuple[bool, str | None]:
    """Install pytest into ``python`` (explicit user action only)."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x0800_0000
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        completed = subprocess.run(
            [python, "-m", "pip", "install", "pytest"],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PIP_INSTALL_TIMEOUT,
            check=False,
            env=env,
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    output = f"{completed.stdout}\n{completed.stderr}".strip()
    if completed.returncode != 0:
        return False, output[-800:] or f"pip 退出码 {completed.returncode}"
    return True, None


def _looks_executable(path: Path) -> bool:
    """Whether ``path`` can plausibly be started as the project interpreter.

    Saves are user input, and "a file that exists" is not enough: a pasted
    ``hosts`` file used to be accepted and then failed every preflight with a
    bare ``python 无法执行``. Keep the check cheap (no process spawn).
    """
    if os.name == "nt":
        return path.suffix.lower() in {".exe", ".bat", ".cmd", ".com"}
    return os.access(path, os.X_OK)


def describe_project_config(
    context: Context, root: Path | None = None
) -> dict[str, Any] | None:
    """The project configuration as the 「项目配置」 page sees it.

    Contains the editable facts (engine + roots), where the generated descriptor
    lives and whether it is present, plus the ignored legacy file so the UI can
    explain why a root descriptor stopped applying.
    """
    target = root or (context.project.root if context.project is not None else None)
    if target is None:
        return None
    config = context.project_configs.get(target)
    file_path = project_file_path(target)
    legacy = legacy_project_file_path(target)
    store = context.project_configs.describe()
    return {
        "root": str(target),
        "configured": config is not None,
        "engineId": config.engine_id if config is not None else None,
        "python": config.python if config is not None else None,
        "roots": [item.describe() for item in config.roots] if config is not None else [],
        "updatedAt": config.updated_at if config is not None else None,
        "file": {
            "path": str(file_path),
            "relative": PROJECT_RELATIVE,
            "exists": file_path.is_file(),
        },
        "legacyFile": {"path": str(legacy), "exists": legacy.is_file()},
        "store": {"path": store["path"], "count": store["count"]},
        **({"warning": store["warning"]} if "warning" in store else {}),
    }


def save_project_config(
    context: Context,
    *,
    raw_path: str | None,
    engine_id: str | None,
    roots: Any,
    python: Any = _UNSET,
) -> dict[str, Any]:
    """Persist the project configuration and regenerate the descriptor.

    Roots come from the caller verbatim (validated by the same rules the parser
    uses); nothing is discovered from the engine's directory layout. A named
    engine must resolve locally or in the registry -- silently keeping an
    unknown id would produce a descriptor the sidecar cannot use.

    ``python`` is machine-local (it never enters the project descriptor). An
    omitted value keeps the saved choice; ``""``/``None`` clears it back to
    automatic resolution; a path must exist, because saving a typo would only
    surface much later as a failed run.
    """
    root = _resolve_dir(raw_path) if raw_path else (context.project.root if context.project else None)
    if root is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    try:
        normalized = normalize_roots(roots)
    except ProjectFileV2Error as exc:
        raise RpcError(PROJECT_INVALID, "PROJECT_INVALID", exc.as_data()) from exc
    python_value: Any = _UNSET
    if python is not _UNSET:
        text = str(python or "").strip()
        if text:
            candidate = Path(text).expanduser()
            if not candidate.is_file():
                raise RpcError(
                    PROJECT_INVALID,
                    "PROJECT_INVALID",
                    {
                        "code": "E_PROJECT_INVALID",
                        "stage": "project",
                        "message": f"解释器不存在：{text}",
                        "field": "python",
                    },
                )
            if not _looks_executable(candidate):
                raise RpcError(
                    PROJECT_INVALID,
                    "PROJECT_INVALID",
                    {
                        "code": "E_PROJECT_INVALID",
                        "stage": "project",
                        "message": f"不是可执行文件：{text}",
                        "field": "python",
                    },
                )
            text = str(candidate.resolve())
        python_value = text or None
    manifest = None
    if engine_id:
        manifest, _warnings = _resolve_manifest(context, root, engine_id, explicit=True)
    # ``_UNSET`` is a per-module sentinel. Passing it into the store would make
    # the store stringify it ("<object object at 0x...>") in an older build,
    # so the omitted case never forwards a value at all.
    options: dict[str, Any] = {
        "engine_id": manifest.id if manifest is not None else None,
        "roots": normalized,
    }
    if python is not _UNSET:
        options["python"] = python_value
    config = context.project_configs.set(root, **options)
    try:
        target = write_project_file_v2(root, config.roots, engine_id=config.engine_id)
    except OSError as exc:
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {
                "code": "E_PROJECT_INVALID",
                "message": f"写入 {PROJECT_RELATIVE} 失败",
                "path": str(project_file_path(root)),
                "detail": str(exc),
            },
        ) from exc
    logger.info(
        "project config saved",
        extra={
            "root": str(root),
            "engine": config.engine_id,
            "python": config.python,
            "roots": [item.id for item in config.roots],
        },
    )
    return {
        "schemaVersion": 2,
        "path": str(target),
        "relative": PROJECT_RELATIVE,
        "engineId": config.engine_id,
        "python": config.python,
        "roots": [item.describe() for item in config.roots],
        "updatedAt": config.updated_at,
        "config": describe_project_config(context, root),
    }


# -- read-only discovery for the「添加项目」dialog -------------------------------
#
# Both helpers work on a plain directory: no project is open yet, so `fs.*`
# (root-scoped) cannot see anything. They only read; the dialog still decides
# what goes into the configuration.


def scan_project(
    context: Context,
    *,
    raw_path: str | None,
    engine_id: str | None,
) -> dict[str, Any]:
    """Suggest test-case / test-data / code roots for a directory.

    When ``engine_id`` resolves, its ``language.testPatterns`` /
    ``language.dataPatterns`` decide what counts as evidence, so the suggestions
    match the engine that will actually analyze the project. Without an engine
    (or when it cannot be resolved) the generic multi-language patterns apply,
    and the resolution warning is returned so the UI can say why.
    """
    root = _resolve_dir(raw_path or "")
    manifest = None
    warnings: list[str] = []
    if engine_id:
        manifest, warnings = _resolve_manifest(context, root, engine_id, explicit=False)
    test_patterns = (
        tuple(manifest.language.test_patterns)
        if manifest is not None and manifest.language.test_patterns
        else GENERIC_TEST_PATTERNS
    )
    data_patterns = (
        tuple(manifest.language.data_patterns)
        if manifest is not None and manifest.language.data_patterns
        else GENERIC_DATA_PATTERNS
    )
    result = scan_tree(
        root,
        test_patterns=test_patterns,
        data_patterns=data_patterns,
        engine_id=manifest.id if manifest is not None else None,
    )
    # 项目内的引擎包也作为可绑定候选返回：未注册的项目自带引擎同样能用，
    # 但显示前先给出信任状态（未信任的引擎不会启动分析）。
    for found in result.get("engines", []):
        found_id = found.get("id")
        if not found_id or found.get("error"):
            continue
        try:
            local_manifest = load_manifest(root / str(found["path"]))
        except ManifestError:
            continue
        scope = "project" if local_manifest.kind == "project" else "installed"
        found["trusted"] = bool(context.trust_v2.check(local_manifest, scope=scope).ok)
    if warnings:
        result["warnings"] = warnings
    return result


def check_project_paths(
    context: Context,
    *,
    raw_path: str | None,
    paths: Any,
) -> dict[str, Any]:
    """Check typed project-relative paths against the real directory."""
    root = _resolve_dir(raw_path or "")
    values = paths if isinstance(paths, list) else []
    return _check_scan_paths(root, values)


def close_project(context: Context) -> None:
    context.set_project(None)
    context.state.clear_current()
    logger.info("project closed")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def open_or_error(context: Context, raw_path: str | None) -> Project:
    """Open ``raw_path`` or require an already open project."""
    if raw_path:
        return open_project(context, raw_path)
    if context.project is not None:
        return context.project
    raise RpcError(
        PROJECT_NOT_FOUND,
        "PROJECT_NOT_FOUND",
        {
            "code": "E_PROJECT_NOT_FOUND",
            "message": "尚未打开项目",
            "detail": "先调用 project.open",
        },
    )


__all__ = [
    "SCHEMA_V2_REQUIRED_MESSAGE",
    "Project",
    "close_project",
    "describe_project_config",
    "detect_project_python",
    "open_or_error",
    "open_project",
    "open_saved_project",
    "project_id",
    "save_project_config",
    "validate_project",
]
