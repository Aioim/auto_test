"""Project descriptor v2 + project configuration store."""

from __future__ import annotations

from .config import ProjectConfig, ProjectConfigStore
from .file import (
    PROJECT_DIR,
    PROJECT_FILE,
    PROJECT_RELATIVE,
    ProjectFileV2,
    ProjectFileV2Error,
    ProjectRootV2,
    legacy_project_file_path,
    load_project_file_v2,
    normalize_engine_id,
    normalize_root_path,
    normalize_roots,
    parse_engine,
    parse_project_file_v2,
    project_file_path,
    render_project_file_v2,
    write_project_file_v2,
)

__all__ = [
    "PROJECT_DIR",
    "PROJECT_FILE",
    "PROJECT_RELATIVE",
    "ProjectConfig",
    "ProjectConfigStore",
    "ProjectFileV2",
    "ProjectFileV2Error",
    "ProjectRootV2",
    "legacy_project_file_path",
    "load_project_file_v2",
    "normalize_engine_id",
    "normalize_root_path",
    "normalize_roots",
    "parse_engine",
    "parse_project_file_v2",
    "project_file_path",
    "render_project_file_v2",
    "write_project_file_v2",
]
