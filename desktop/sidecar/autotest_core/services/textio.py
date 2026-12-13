"""文本边界：解码、换行归一、内容版本与写回时的换行恢复。

桌面端的编辑契约只有一条：**线上文本恒为 LF**。磁盘文件的换行符与 UTF-8 BOM
属于文件本身，由这里在写入时按「被覆盖的那份文件」逐行恢复——客户端不需要
`eolPlan`，也不需要 `bom` 参数，更不会出现「state 里还是 CRLF、textarea 已经
归一成 LF」这种两份文本互相打架的情况。

这个模块同时是 ``fs.readText`` / ``fs.writeText`` / ``edit.undo`` 的版本口径：
``text_version`` 永远对 LF 文本取 hash，读、写、撤销三处必须一致，否则保存完
紧接着的下一次保存就会撞 ``E_CONFLICT``。

纯函数，便于单测（``tests/test_textio.py``）。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

__all__ = [
    "DecodedText",
    "UTF8_BOM",
    "align_endings",
    "decode",
    "dominant_ending",
    "eol_of",
    "normalize_newlines",
    "restore_endings",
    "text_version",
]

UTF8_BOM = b"\xef\xbb\xbf"

_LF = "\n"
_CRLF = "\r\n"
_CR = "\r"


@dataclass(frozen=True)
class DecodedText:
    """一份磁盘文本的 LF 视图，以及恢复换行所需的逐行信息。"""

    #: 归一后的文本：只含 ``\n``。
    text: str
    #: 每一行之后的换行符；``endings[i]`` 对应 ``text.split("\n")[i]``。
    #: 最后一行没有换行时是空串（保留「文件末尾无换行」）。
    endings: tuple[str, ...]
    #: 主导换行（按「出现过」判定，与旧的 ``_eol_of`` 一致）：lf / crlf / cr。
    eol: str
    #: 文件是否带 UTF-8 BOM（BOM 不参与 ``text`` 与版本号）。
    bom: bool


def eol_of(text: str) -> str:
    """按「出现过」判定主导换行；混合换行文件沿用旧口径。"""
    if _CRLF in text:
        return "crlf"
    if _CR in text:
        return "cr"
    return "lf"


def dominant_ending(eol: str) -> str:
    if eol == "crlf":
        return _CRLF
    if eol == "cr":
        return _CR
    return _LF


def normalize_newlines(text: str) -> str:
    """``\r\n`` / 孤立 ``\r`` → ``\n``；没有 CR 时原样返回（避免无谓复制）。"""
    if _CR not in text:
        return text
    return text.replace(_CRLF, _LF).replace(_CR, _LF)


def text_version(lf_text: str) -> str:
    """内容版本：对 ``readText`` 返回的那份 LF 文本取前 16 位 hash。"""
    return hashlib.sha1(lf_text.encode()).hexdigest()[:16]


def decode(raw: bytes) -> DecodedText:
    """把磁盘字节解成 LF 文本 + 逐行换行 + BOM 标记。"""
    bom = raw.startswith(UTF8_BOM)
    body = raw[len(UTF8_BOM) :] if bom else raw
    decoded = body.decode("utf-8", errors="replace")
    lines, endings = _split_lines(decoded)
    return DecodedText(
        text=_LF.join(lines),
        endings=tuple(endings),
        eol=eol_of(decoded),
        bom=bom,
    )


def restore_endings(
    new_lf: str,
    previous: DecodedText | None,
    *,
    eol: str | None = None,
) -> str:
    """把 LF 文本按旧文件的换行写回。

    ``previous is None``（新文件）时全部用 LF：新文件没有历史，选择最通用的
    换行，客户端看到的也就是它自己发上来的那份文本。
    """
    if previous is None:
        return new_lf
    dominant = dominant_ending(eol or previous.eol)
    next_lines = new_lf.split(_LF)
    endings = align_endings(
        previous.text.split(_LF),
        previous.endings,
        next_lines,
        dominant,
    )
    return "".join(
        line + ending for line, ending in zip(next_lines, endings, strict=True)
    )


def align_endings(
    previous_lines: list[str] | tuple[str, ...],
    previous_endings: tuple[str, ...] | list[str],
    next_lines: list[str],
    dominant: str,
) -> list[str]:
    """保留「没动过的行」的换行。

    行数相同：按位置沿用（最常见的「就地改几个字」）。
    行数不同：公共前缀 / 后缀按位置沿用，中间新增或改写的行用主导换行。
    无论哪条路径，最后一行都没有换行符，中间行必须有。
    """
    result = [dominant] * len(next_lines)
    previous_count = len(previous_lines)
    next_count = len(next_lines)

    if previous_count == next_count:
        for index in range(next_count):
            if index < len(previous_endings):
                result[index] = previous_endings[index]
    else:
        prefix = 0
        while (
            prefix < previous_count
            and prefix < next_count
            and previous_lines[prefix] == next_lines[prefix]
        ):
            prefix += 1
        suffix = 0
        while (
            suffix < previous_count - prefix
            and suffix < next_count - prefix
            and previous_lines[previous_count - 1 - suffix]
            == next_lines[next_count - 1 - suffix]
        ):
            suffix += 1
        for index in range(prefix):
            if index < len(previous_endings):
                result[index] = previous_endings[index]
        for index in range(suffix):
            source = previous_count - 1 - index
            target = next_count - 1 - index
            if source < len(previous_endings):
                result[target] = previous_endings[source]

    for index in range(len(result) - 1):
        if result[index] == "":
            result[index] = dominant
    if result:
        result[-1] = ""
    return result


def _split_lines(text: str) -> tuple[list[str], list[str]]:
    """按 CRLF/CR/LF 切行，返回 (行内容, 每行后的换行符)。"""
    lines: list[str] = []
    endings: list[str] = []
    start = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == _CR:
            lines.append(text[start:index])
            if index + 1 < length and text[index + 1] == _LF:
                endings.append(_CRLF)
                index += 2
            else:
                endings.append(_CR)
                index += 1
            start = index
            continue
        if char == _LF:
            lines.append(text[start:index])
            endings.append(_LF)
            index += 1
            start = index
            continue
        index += 1
    lines.append(text[start:])
    endings.append("")
    return lines, endings
