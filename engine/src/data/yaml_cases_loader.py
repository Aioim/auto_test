from pathlib import Path
from typing import Any

import yaml

# 常量定义
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB，防 DoS


class InvalidYamlFormatError(ValueError):
    """YAML 格式验证失败异常"""

    pass


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """拒绝重复键的 SafeLoader（PyYAML 默认会静默覆盖后出现的值）。

    ``construct_mapping`` 对所有映射节点生效，因此顶层 group 与嵌套用例字典
    里的重复键都会被检测到，而不是整组用例无声消失。
    """

    def construct_mapping(self, node, deep=False):
        if not isinstance(node, yaml.MappingNode):
            raise yaml.constructor.ConstructorError(
                None, None, f"expected a mapping node, but found {node.id}", node.start_mark
            )

        merge_tag = "tag:yaml.org,2002:merge"
        explicit_keys: set = set()
        seen_explicit: set = set()
        # 先检查「显式键」之间的重复；``<<`` 合并来的键允许被显式键覆盖
        for key_node, _value_node in node.value:
            if key_node.tag == merge_tag:
                continue
            key = self.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError as exc:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found unhashable key: {key!r}",
                    key_node.start_mark,
                ) from exc
            if key in seen_explicit:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key {key!r} at line {key_node.start_mark.line + 1}",
                    key_node.start_mark,
                )
            seen_explicit.add(key)
            explicit_keys.add(key)

        # 展开 ``<<`` 合并键；同名的 merge 键按 YAML 语义「先出现者优先」，
        # 显式键随后覆盖 merge 值
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError as exc:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found unhashable key: {key!r}",
                    key_node.start_mark,
                ) from exc
            if key in mapping and key not in explicit_keys:
                continue
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load_yaml_file(file_path: Path, *, allow_empty: bool = False) -> dict[str, list[dict[str, Any]]]:
    """
    加载并严格验证 YAML 测试数据（单一职责：仅处理文件加载与验证）

    :param file_path: YAML 文件的完整绝对路径
    :param allow_empty: 是否允许空组（{} 或 []），默认 False 禁止空组
    :return: 统一结构 {group_name: [case_dict1, case_dict2, ...]}
    :raises FileNotFoundError: 文件不存在或非文件
    :raises InvalidYamlFormatError: 格式验证失败
    """
    if not file_path.exists():
        raise FileNotFoundError(f"YAML 文件不存在: {file_path}")

    if not file_path.is_file():
        raise FileNotFoundError(f"路径不是文件: {file_path}")

    if file_path.stat().st_size > MAX_FILE_SIZE:
        raise InvalidYamlFormatError(f"YAML 文件过大 (>10MB): {file_path}")

    try:
        with open(file_path, encoding="utf-8") as f:
            raw_data = yaml.load(f, Loader=_UniqueKeySafeLoader)
    except yaml.YAMLError as e:
        raise InvalidYamlFormatError(f"YAML 语法错误 in {file_path}:\n{e}") from e
    except UnicodeDecodeError as e:
        raise InvalidYamlFormatError(f"YAML 文件编码错误（需 UTF-8）in {file_path}:\n{e}") from e

    if raw_data is None:
        return {}

    if not isinstance(raw_data, dict):
        raise InvalidYamlFormatError(f"YAML 根必须是字典，当前类型: {type(raw_data).__name__}\n文件: {file_path}")

    normalized_data: dict[str, list[dict[str, Any]]] = {}

    for group_name, value in raw_data.items():
        _validate_group_value(group_name, value, file_path, allow_empty=allow_empty)
        normalized_data[group_name] = [value] if isinstance(value, dict) else value

    return normalized_data


def _validate_group_value(group_name: str, value: Any, file_path: Path, *, allow_empty: bool = False) -> None:
    """验证单个测试组的值格式"""
    if isinstance(value, dict):
        if not value and not allow_empty:
            _raise_format_error(
                group_name=group_name,
                message=(
                    f"组 '{group_name}' 的值不能为空字典。\n"
                    "  ❌ 禁止格式:\n"
                    f"      {group_name}: {{}}\n"
                    "  ✅ 正确格式:\n"
                    f"      {group_name}:\n"
                    "        field: value"
                ),
                file_path=file_path,
            )
        return

    if isinstance(value, list):
        if not value and not allow_empty:
            _raise_format_error(
                group_name=group_name,
                message=(
                    f"组 '{group_name}' 的值不能为空列表。\n"
                    "  ❌ 禁止格式:\n"
                    f"      {group_name}: []\n"
                    "  ✅ 正确格式:\n"
                    f"      {group_name}:\n"
                    "        - field1: value1\n"
                    "          field2: value2"
                ),
                file_path=file_path,
            )

        for idx, item in enumerate(value):
            if not isinstance(item, dict):
                _raise_format_error(
                    group_name=group_name,
                    message=(
                        f"组 '{group_name}' 的第 {idx + 1} 个元素必须是字典，"
                        f"当前类型: {type(item).__name__}，值: {repr(item)}\n"
                        "  ❌ 禁止格式:\n"
                        f"      {group_name}:\n"
                        f"        - {repr(item)}\n"
                        "  ✅ 正确格式:\n"
                        f"      {group_name}:\n"
                        "        - field1: value1\n"
                        "          field2: value2"
                    ),
                    file_path=file_path,
                )
            if not item and not allow_empty:
                _raise_format_error(
                    group_name=group_name,
                    message=f"组 '{group_name}' 的第 {idx + 1} 个元素不能为空字典。",
                    file_path=file_path,
                )
        return

    _raise_format_error(
        group_name=group_name,
        message=(
            f"组 '{group_name}' 的值必须是字典或字典列表，"
            f"当前类型: {type(value).__name__}，值: {repr(value)}\n"
            "  ❌ 禁止格式:\n"
            f"      {group_name}: {repr(value)}\n"
            "  ✅ 正确格式（单用例）:\n"
            f"      {group_name}:\n"
            "        field1: value1\n"
            "        field2: value2\n"
            "  ✅ 正确格式（多用例）:\n"
            f"      {group_name}:\n"
            "        - field1: value1\n"
            "          field2: value2\n"
            "        - field1: value3\n"
            "          field2: value4"
        ),
        file_path=file_path,
    )


def _raise_format_error(group_name: str, message: str, file_path: Path) -> None:
    """统一抛出格式错误异常"""
    raise InvalidYamlFormatError(f"YAML 格式验证失败 in {file_path}\n组: '{group_name}'\n{message}")


if __name__ == "__main__":
    from config import PROJECT_ROOT

    path = PROJECT_ROOT / "test_data" / "test_cases" / "login_page.yaml"
    print(load_yaml_file(path))
