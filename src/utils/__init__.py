"""
通用工具函数模块。
"""
from .allure_attachment import attach_file, attach_image, attach_jpg, attach_json, attach_png, attach_text, attach_xml
from .file_utils import (
    compute_file_hash,
    find_files,
    is_path_under,
    matches_ignore_pattern,
)

__all__ = [
    # file_utils
    "compute_file_hash",
    "is_path_under",
    "matches_ignore_pattern",
    "find_files",
    # allure_attachment
    'attach_json',
    'attach_file',
    'attach_image',
    'attach_jpg',
    'attach_png',
    'attach_text',
    'attach_xml',

]
