"""textio: LF 视图、版本口径与写回时的换行恢复。"""

from __future__ import annotations

import unittest

from autotest_core.services import textio


class DecodeTests(unittest.TestCase):
    def test_crlf_is_normalized_and_endings_recorded(self) -> None:
        decoded = textio.decode(b"a\r\nb\r\n")
        self.assertEqual(decoded.text, "a\nb\n")
        self.assertEqual(decoded.endings, ("\r\n", "\r\n", ""))
        self.assertEqual(decoded.eol, "crlf")
        self.assertFalse(decoded.bom)

    def test_bom_is_stripped_and_reported(self) -> None:
        decoded = textio.decode(b"\xef\xbb\xbfa\n")
        self.assertEqual(decoded.text, "a\n")
        self.assertTrue(decoded.bom)

    def test_mixed_endings_keep_their_kind(self) -> None:
        decoded = textio.decode(b"a\r\nb\nc\rd")
        self.assertEqual(decoded.text, "a\nb\nc\nd")
        self.assertEqual(decoded.endings, ("\r\n", "\n", "\r", ""))

    def test_empty_file(self) -> None:
        decoded = textio.decode(b"")
        self.assertEqual(decoded.text, "")
        self.assertEqual(decoded.endings, ("",))
        self.assertEqual(decoded.eol, "lf")

    def test_no_trailing_newline(self) -> None:
        decoded = textio.decode(b"a\nb")
        self.assertEqual(decoded.text, "a\nb")
        self.assertEqual(decoded.endings, ("\n", ""))

    def test_normalize_newlines_handles_lone_cr(self) -> None:
        self.assertEqual(textio.normalize_newlines("a\r\nb\rc"), "a\nb\nc")
        self.assertEqual(textio.normalize_newlines("a\nb"), "a\nb")


class VersionTests(unittest.TestCase):
    def test_version_ignores_line_endings_and_bom(self) -> None:
        lf = textio.decode(b"a\nb\n")
        crlf = textio.decode(b"a\r\nb\r\n")
        bom = textio.decode(b"\xef\xbb\xbfa\nb\n")
        self.assertEqual(textio.text_version(lf.text), textio.text_version(crlf.text))
        self.assertEqual(textio.text_version(lf.text), textio.text_version(bom.text))


class AlignEndingsTests(unittest.TestCase):
    def test_same_line_count_keeps_each_position(self) -> None:
        endings = textio.align_endings(
            ["a", "b", "c"], ("\r\n", "\n", ""), ["a", "B", "c"], "\r\n"
        )
        self.assertEqual(endings, ["\r\n", "\n", ""])

    def test_added_line_uses_dominant_and_fixes_the_last_line(self) -> None:
        endings = textio.align_endings(
            ["a", "b"], ("\r\n", ""), ["a", "b", "c"], "\r\n"
        )
        self.assertEqual(endings, ["\r\n", "\r\n", ""])

    def test_removed_line_keeps_the_remaining_endings(self) -> None:
        endings = textio.align_endings(
            ["a", "b", "c"], ("\r\n", "\n", ""), ["a", "b"], "\r\n"
        )
        self.assertEqual(endings, ["\r\n", ""])

    def test_empty_result_has_no_ending(self) -> None:
        self.assertEqual(textio.align_endings(["a"], ("",), [""], "\n"), [""])

    def test_middle_insert_uses_dominant(self) -> None:
        endings = textio.align_endings(
            ["a", "b", "c", "d"],
            ("\r\n", "\n", "\r\n", ""),
            ["a", "b", "x", "c", "d"],
            "\r\n",
        )
        self.assertEqual(endings, ["\r\n", "\n", "\r\n", "\r\n", ""])


class RestoreTests(unittest.TestCase):
    def test_new_file_is_lf(self) -> None:
        self.assertEqual(textio.restore_endings("a\nb\n", None), "a\nb\n")

    def test_previous_crlf_is_restored(self) -> None:
        previous = textio.decode(b"a\r\nb\r\n")
        self.assertEqual(
            textio.restore_endings("a\nB\n", previous),
            "a\r\nB\r\n",
        )

    def test_restored_text_decodes_back_to_the_same_lf_text(self) -> None:
        previous = textio.decode(b"a\r\nb\nc\r\n")
        body = textio.restore_endings("a\nB\nc\n", previous)
        self.assertEqual(textio.decode(body.encode()).text, "a\nB\nc\n")


if __name__ == "__main__":
    unittest.main()
