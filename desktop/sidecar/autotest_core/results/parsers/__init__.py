"""Result parsers: each format normalizes to the same entry shape."""

from __future__ import annotations

from .junit import ResultsError, count_statuses, parse_junit

__all__ = ["ResultsError", "count_statuses", "parse_junit"]
