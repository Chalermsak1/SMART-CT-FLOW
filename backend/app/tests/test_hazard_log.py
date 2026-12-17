"""The hazard log (docs/HAZARD_LOG.md) cites the tests that check each control: keep those citations true."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
LOG = TESTS.parents[2] / "docs" / "HAZARD_LOG.md"

pytestmark = pytest.mark.skipif(not LOG.exists(), reason="docs/ is not part of this checkout (e.g. the API image)")


def _test_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")}


def test_every_test_the_hazard_log_cites_exists():
    cited = re.findall(r"`(test_\w+\.py)::(test_\w+)`", LOG.read_text(encoding="utf-8"))
    assert len(cited) >= 40
    missing = [f"{f}::{t}" for f, t in cited if not (TESTS / f).exists() or t not in _test_names(TESTS / f)]
    assert not missing, f"the hazard log cites tests that do not exist: {missing}"


def test_every_hazard_and_action_in_the_hazard_log_is_described():
    text = LOG.read_text(encoding="utf-8")
    summary = set(re.findall(r"^\| (H-\d\d) \|", text, re.MULTILINE))
    sections = set(re.findall(r"^### (H-\d\d) ", text, re.MULTILINE))
    assert summary and summary == sections
    actions = set(re.findall(r"^\| (A-\d\d) \|", text, re.MULTILINE))
    assert actions and set(re.findall(r"\bA-\d\d\b", text)) == actions
