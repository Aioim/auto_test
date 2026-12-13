"""The stdlib YAML subset parser used for descriptors."""

from __future__ import annotations

import unittest

from autotest_core.engines.yaml_min import YamlError, loads


class YamlMinTests(unittest.TestCase):
    def test_block_mapping_and_sequence(self) -> None:
        text = """
schemaVersion: 1
name: "内置 pytest 引擎"
capabilities:
  - catalog
  - run
results:
  format: allure
  dir: output/allure-results
"""
        self.assertEqual(
            loads(text),
            {
                "schemaVersion": 1,
                "name": "内置 pytest 引擎",
                "capabilities": ["catalog", "run"],
                "results": {"format": "allure", "dir": "output/allure-results"},
            },
        )

    def test_sequence_of_mappings(self) -> None:
        text = """
roots:
  - rootKind: testCase
    include: ["**/*.py"]
  - { rootKind: testData, include: ["**/*.yaml"], exclude: [] }
"""
        self.assertEqual(
            loads(text),
            {
                "roots": [
                    {"rootKind": "testCase", "include": ["**/*.py"]},
                    {"rootKind": "testData", "include": ["**/*.yaml"], "exclude": []},
                ]
            },
        )

    def test_flow_nesting_and_scalars(self) -> None:
        text = "retention: { maxRuns: 50, maxBytes: 2e9, flag: true, none: null }\n"
        self.assertEqual(
            loads(text),
            {
                "retention": {
                    "maxRuns": 50,
                    "maxBytes": 2000000000.0,
                    "flag": True,
                    "none": None,
                }
            },
        )

    def test_quotes_and_comments(self) -> None:
        text = """
plain: a#b
quoted: 'it''s # not a comment'
double: "tab\\there"
trailing: value   # real comment
"""
        self.assertEqual(
            loads(text),
            {
                "plain": "a#b",
                "quoted": "it's # not a comment",
                "double": "tab\there",
                "trailing": "value",
            },
        )

    def test_single_line_json_document(self) -> None:
        self.assertEqual(
            loads('{"schemaVersion": 1, "engines": [{"id": "a", "enabled": true}]}'),
            {"schemaVersion": 1, "engines": [{"id": "a", "enabled": True}]},
        )

    def test_leading_document_marker_and_blank_input(self) -> None:
        self.assertEqual(loads("---\na: 1\n"), {"a": 1})
        self.assertIsNone(loads(""))
        self.assertIsNone(loads("# only a comment\n"))

    def test_rejects_unsupported_constructs(self) -> None:
        cases = {
            "tab": "\ta: 1\n",
            "two documents": "---\na: 1\n---\nb: 2\n",
            "block scalar": "a: |\n  x\n",
            "block scalar at eof": "a: |",
            "folded scalar at eof": "a: >",
            "document end": "a: 1\n...\n",
            "indented document marker": "  ---\na: 1\n",
            "bad indent": "a: 1\n   b: 2\n",
            "unclosed flow": "a: [1, 2\n",
            "anchor": "a: &x 1\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name), self.assertRaises(YamlError):
                loads(text)

    def test_quotes_inside_plain_scalars_are_not_quote_delimiters(self) -> None:
        self.assertEqual(loads("name: it's # note\n"), {"name": "it's"})
        self.assertEqual(loads("path: C:/it's/a.py\n"), {"path": "C:/it's/a.py"})

    def test_bom_is_stripped(self) -> None:
        self.assertEqual(loads("\ufeffschemaVersion: 1\n"), {"schemaVersion": 1})

    def test_yes_no_are_strings_not_booleans(self) -> None:
        # YAML 1.1 (PyYAML) reads ``yes`` as True; this subset is documented as
        # YAML 1.2-ish: only true/false are booleans.
        self.assertEqual(loads("a: yes\nb: no\n"), {"a": "yes", "b": "no"})

    def test_resource_limits_raise_yaml_error(self) -> None:
        with self.assertRaises(YamlError):
            loads("a: " + "9" * 5000 + "\n")
        with self.assertRaises(YamlError):
            loads("a: " + "[" * 200 + "]" * 200 + "\n")
        with self.assertRaises(YamlError):
            loads("a: " + "x" * 200_000 + "\n")
        with self.assertRaises(YamlError):
            loads("a: 1\n" + "b: " + "x" * (1024 * 1024) + "\n")


if __name__ == "__main__":
    unittest.main()
