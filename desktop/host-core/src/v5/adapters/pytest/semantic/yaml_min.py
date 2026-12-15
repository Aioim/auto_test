"""A small YAML subset parser (standard library only).

Vendored from ``desktop/sidecar/autotest_core/engines/yaml_min.py`` (the sidecar
is stdlib-only too). The v2 analyzer runs with the *project's* interpreter so it
can import the project's pytest and conftest; a pytest-only virtualenv has no
PyYAML, and importing it there used to crash the analyzer before it could even
answer ``hello``. ``semantic.data`` therefore prefers PyYAML when installed and
falls back to this parser otherwise.

This module implements exactly the subset those files need:

* block mappings and block sequences, nested by indentation;
* single-line flow collections (``[a, b]`` / ``{a: b}``), nested;
* single- and double-quoted scalars plus plain scalars;
* ``null`` / ``~``, ``true`` / ``false``, integers, floats;
* comments and one leading ``---``.

Everything else -- anchors, aliases, tags, block scalars (``|`` / ``>``),
multiple documents, tabs used for indentation -- raises :class:`YamlError`
with a line number. Rejecting loudly is deliberate: a descriptor this loader
does not fully understand must never be interpreted "almost right".

The reader also accepts plain JSON, because the registry is written as JSON
(JSON is a YAML subset) to avoid needing a dumper.
"""

from __future__ import annotations

import math
import re
from typing import Any

__all__ = ["YamlError", "loads"]

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_EXP_RE = re.compile(r"^[+-]?[0-9]+[eE][+-]?[0-9]+$")

#: Hard limits: a descriptor is small; anything larger is a resource attack or
#: a file that is not what this subset promises to parse.
MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_SCALAR_CHARS = 100_000
MAX_DEPTH = 100

#: Characters before which a quote may start a quoted scalar. A quote anywhere
#: else (``it's``) is just part of a plain scalar, exactly like PyYAML.
_QUOTE_STARTERS = frozenset(":-[{,")

_DOUBLE_ESCAPES = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
}


class YamlError(ValueError):
    """A descriptor could not be parsed by the supported YAML subset."""

    def __init__(self, message: str, line: int | None = None) -> None:
        self.line = line
        super().__init__(f"第 {line} 行：{message}" if line else message)


class _Line:
    __slots__ = ("number", "indent", "text")

    def __init__(self, number: int, indent: int, text: str) -> None:
        self.number = number
        self.indent = indent
        self.text = text


def loads(text: str) -> Any:
    """Parse ``text`` into Python objects, or raise :class:`YamlError`."""
    if not isinstance(text, str):
        raise YamlError("输入必须是字符串")
    if len(text) > MAX_TEXT_BYTES:
        raise YamlError(f"YAML 超过 {MAX_TEXT_BYTES} 字符上限")
    text = text.lstrip("\ufeff")
    lines = _prepare(text)
    if not lines:
        return None
    parser = _Parser(lines)
    try:
        return parser.parse()
    except RecursionError as exc:
        raise YamlError(f"YAML 嵌套超过 {MAX_DEPTH} 层") from exc
    except ValueError as exc:
        if isinstance(exc, YamlError):
            raise
        raise YamlError(str(exc)) from exc


def _quote_starts(text: str, index: int) -> bool:
    """True when the quote at ``index`` opens a quoted scalar, not plain text."""
    if index == 0:
        return True
    before = text[:index].rstrip()
    if not before:
        return True
    return before[-1] in _QUOTE_STARTERS


# ---------------------------------------------------------------------------
# line preparation
# ---------------------------------------------------------------------------
def _strip_comment(text: str) -> str:
    """Drop a trailing ``# comment`` that is outside quotes.

    A quote only opens a quoted scalar at a token boundary; inside it a doubled
    single quote (``''``) is an escaped quote, not the end.
    """
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\" and quote == '"':
                escaped = True
            elif char == quote:
                if quote == "'" and index + 1 < len(text) and text[index + 1] == "'":
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in ("'", '"') and _quote_starts(text, index):
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] in " \t"):
            return text[:index].rstrip()
        index += 1
    return text.rstrip()


def _prepare(text: str) -> list[_Line]:
    lines: list[_Line] = []
    seen_document = False
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        content = _strip_comment(raw)
        if not content.strip():
            continue
        body = content.strip()
        if body == "---":
            if content != "---":
                raise YamlError("文档分隔符必须顶格", number)
            if seen_document:
                raise YamlError("只支持单文档 YAML", number)
            seen_document = True
            continue
        if body == "...":
            raise YamlError("不支持多文档 YAML（... 结束标记）", number)
        if body.startswith("%"):
            raise YamlError("不支持 YAML 指令行", number)
        lead = content[: len(content) - len(content.lstrip(" \t"))]
        if "\t" in lead:
            raise YamlError("缩进不能用制表符", number)
        lines.append(_Line(number, len(lead), body))
    return lines


# ---------------------------------------------------------------------------
# block parser
# ---------------------------------------------------------------------------
class _Parser:
    def __init__(self, lines: list[_Line]) -> None:
        self.lines = lines
        self.index = 0
        self.depth = 0

    def parse(self) -> Any:
        first = self.lines[0]
        if first.text.startswith(("[", "{")):
            # The whole document is one flow collection; this is the shape the
            # JSON-written registry file takes, pretty-printed or not.
            value = _flow(self._join_flow(), first.number)
            self.index = len(self.lines)
        elif (
            first.indent == 0
            and _split_mapping(first.text) is None
            and not (first.text == "-" or first.text.startswith("- "))
        ):
            value = _value(first.text, first.number)
            self.index = 1
        else:
            value = self._block(first.indent)
        if self.index < len(self.lines):
            raise YamlError("缩进不一致或存在多余内容", self.lines[self.index].number)
        return value

    def _join_flow(self) -> str:
        """Join a multi-line flow document into one string.

        Pretty-printed JSON spans many lines; the flow parser needs one. Brackets
        and quotes are counted so a ``]`` inside a string does not end it.
        """
        parts: list[str] = []
        depth = 0
        quote: str | None = None
        escaped = False
        for line in self.lines[self.index :]:
            parts.append(line.text)
            self.index += 1
            for index, char in enumerate(line.text):
                if quote is not None:
                    if escaped:
                        escaped = False
                    elif char == "\\" and quote == '"':
                        escaped = True
                    elif char == quote:
                        quote = None
                    continue
                if char in ("'", '"') and _quote_starts(line.text, index):
                    quote = char
                elif char in "[{":
                    depth += 1
                elif char in "]}":
                    depth -= 1
            if depth <= 0 and quote is None:
                break
        return " ".join(parts)

    # -- blocks -----------------------------------------------------------
    def _block(self, indent: int) -> Any:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            self.depth -= 1
            raise YamlError(f"嵌套超过 {MAX_DEPTH} 层", self.lines[self.index].number)
        try:
            line = self.lines[self.index]
            if line.indent != indent:
                raise YamlError("缩进不一致", line.number)
            if line.text == "-" or line.text.startswith("- "):
                return self._sequence(indent)
            return self._mapping(indent)
        finally:
            self.depth -= 1

    def _sequence(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise YamlError("序列项的缩进不一致", line.number)
            if not (line.text == "-" or line.text.startswith("- ")):
                break
            rest = line.text[1:]
            if not rest.strip():
                self.index += 1
                if (
                    self.index < len(self.lines)
                    and self.lines[self.index].indent > indent
                ):
                    items.append(self._block(self.lines[self.index].indent))
                else:
                    items.append(None)
                continue
            gap = len(rest) - len(rest.lstrip(" "))
            value_text = rest.strip()
            # Rewrite in place so "- key: value" parses as a mapping whose
            # indent is the column where "key" starts; the following lines of
            # that mapping are already indented like it.
            self.lines[self.index] = _Line(line.number, indent + 1 + gap, value_text)
            if _split_mapping(value_text) is not None:
                items.append(self._mapping(indent + 1 + gap))
            else:
                items.append(_value(value_text, line.number))
                self.index += 1
        return items

    def _mapping(self, indent: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise YamlError("映射项的缩进不一致", line.number)
            split = _split_mapping(line.text)
            if split is None:
                raise YamlError("映射项缺少 'key:'", line.number)
            key_text, value_text = split
            if not key_text:
                raise YamlError("映射项的键为空", line.number)
            key = _key(key_text, line.number)
            self.index += 1
            if value_text:
                result[key] = _value(value_text, line.number)
                continue
            if self.index < len(self.lines):
                following = self.lines[self.index]
                if following.indent > indent:
                    result[key] = self._block(following.indent)
                    continue
                if following.indent == indent and (
                    following.text == "-" or following.text.startswith("- ")
                ):
                    result[key] = self._sequence(indent)
                    continue
            result[key] = None
        return result


def _split_mapping(text: str) -> tuple[str, str] | None:
    """Split ``key: value`` at the first top-level ``:`` followed by space/EOL."""
    quote: str | None = None
    escaped = False
    depth = 0
    for index, char in enumerate(text):
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\" and quote == '"':
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"') and _quote_starts(text, index):
            quote = char
            continue
        if char in "[{":
            depth += 1
            continue
        if char in "]}":
            depth -= 1
            continue
        if (
            char == ":"
            and depth == 0
            and (index + 1 == len(text) or text[index + 1] in " \t")
        ):
            return text[:index].strip(), text[index + 1 :].strip()
    return None


# ---------------------------------------------------------------------------
# scalars and flow collections
# ---------------------------------------------------------------------------
def _value(text: str, number: int) -> Any:
    if not text:
        return None
    if text[0] in "[{":
        return _flow(text, number)
    return _scalar(text, number)


def _key(text: str, number: int) -> str:
    value = _scalar(text, number)
    if isinstance(value, str):
        return value
    if value is None:
        raise YamlError("映射的键为 null", number)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _scalar(text: str, number: int) -> Any:
    if not text:
        return None
    if len(text) > MAX_SCALAR_CHARS:
        raise YamlError(f"标量超过 {MAX_SCALAR_CHARS} 字符", number)
    if text[0] in ("'", '"'):
        value, end = _quoted(text, 0, number)
        if end != len(text):
            raise YamlError("引号后存在多余字符", number)
        return value
    if text[0] in "|>":
        raise YamlError("不支持块标量（| / >）", number)
    if text[0] in ("&", "*", "!"):
        raise YamlError("不支持锚点/别名/标签", number)
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.match(text):
        try:
            return int(text, 10)
        except ValueError as exc:
            raise YamlError("整数超出可解析范围", number) from exc
    if _FLOAT_RE.match(text) or _EXP_RE.match(text):
        try:
            parsed = float(text)
        except (ValueError, OverflowError) as exc:
            raise YamlError("浮点数非法", number) from exc
        if not math.isfinite(parsed):
            raise YamlError("浮点数必须是有限值", number)
        return parsed
    return text


def _quoted(text: str, start: int, number: int) -> tuple[str, int]:
    quote = text[start]
    position = start + 1
    out: list[str] = []
    while position < len(text):
        char = text[position]
        if quote == "'":
            if char == "'":
                if position + 1 < len(text) and text[position + 1] == "'":
                    out.append("'")
                    position += 2
                    continue
                return "".join(out), position + 1
            out.append(char)
            position += 1
            continue
        if char == "\\":
            position += 1
            if position >= len(text):
                raise YamlError("字符串以转义符结尾", number)
            escape = text[position]
            if escape == "u":
                digits = text[position + 1 : position + 5]
                if len(digits) != 4 or any(
                    item not in "0123456789abcdefABCDEF" for item in digits
                ):
                    raise YamlError("\\u 转义需要 4 位十六进制", number)
                out.append(chr(int(digits, 16)))
                position += 5
                continue
            replacement = _DOUBLE_ESCAPES.get(escape)
            if replacement is None:
                raise YamlError(f"不支持的转义 \\{escape}", number)
            out.append(replacement)
            position += 1
            continue
        if char == '"':
            return "".join(out), position + 1
        out.append(char)
        position += 1
    raise YamlError("字符串未闭合", number)


class _Flow:
    """Recursive-descent parser for one line of flow collection."""

    def __init__(self, text: str, number: int) -> None:
        self.text = text
        self.number = number
        self.position = 0
        self.depth = 0

    def parse(self) -> Any:
        value = self._item()
        self._skip()
        if self.position != len(self.text):
            raise YamlError("flow 值后存在多余字符", self.number)
        return value

    def _skip(self) -> None:
        while self.position < len(self.text) and self.text[self.position] in " \t":
            self.position += 1

    def _item(self) -> Any:
        self._skip()
        if self.position >= len(self.text):
            raise YamlError("flow 集合未闭合", self.number)
        char = self.text[self.position]
        if char in "[{":
            self.depth += 1
            if self.depth > MAX_DEPTH:
                self.depth -= 1
                raise YamlError(f"flow 嵌套超过 {MAX_DEPTH} 层", self.number)
            try:
                return self._sequence() if char == "[" else self._mapping()
            finally:
                self.depth -= 1
        if char in ("'", '"'):
            value, end = _quoted(self.text, self.position, self.number)
            self.position = end
            return value
        raw = self._plain(",]}")
        return _scalar(raw, self.number)

    def _plain(self, stops: str) -> str:
        start = self.position
        while self.position < len(self.text) and self.text[self.position] not in stops:
            self.position += 1
        return self.text[start : self.position].strip()

    def _sequence(self) -> list[Any]:
        items: list[Any] = []
        self.position += 1
        while True:
            self._skip()
            if self.position >= len(self.text):
                raise YamlError("flow 序列缺少 ']'", self.number)
            if self.text[self.position] == "]":
                self.position += 1
                return items
            items.append(self._item())
            self._skip()
            if self.position >= len(self.text):
                raise YamlError("flow 序列缺少 ']'", self.number)
            char = self.text[self.position]
            self.position += 1
            if char == ",":
                continue
            if char == "]":
                return items
            raise YamlError(f"flow 序列中出现意外字符 {char!r}", self.number)

    def _mapping(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        self.position += 1
        while True:
            self._skip()
            if self.position >= len(self.text):
                raise YamlError("flow 映射缺少 '}'", self.number)
            if self.text[self.position] == "}":
                self.position += 1
                return result
            if self.text[self.position] in ("'", '"'):
                key_raw, end = _quoted(self.text, self.position, self.number)
                self.position = end
            else:
                key_raw = self._plain(":,}")
            self._skip()
            if self.position >= len(self.text) or self.text[self.position] != ":":
                raise YamlError("flow 映射缺少 ':'", self.number)
            self.position += 1
            result[_key(key_raw.strip(), self.number)] = self._item()
            self._skip()
            if self.position >= len(self.text):
                raise YamlError("flow 映射缺少 '}'", self.number)
            char = self.text[self.position]
            self.position += 1
            if char == ",":
                continue
            if char == "}":
                return result
            raise YamlError(f"flow 映射中出现意外字符 {char!r}", self.number)


def _flow(text: str, number: int) -> Any:
    return _Flow(text, number).parse()
