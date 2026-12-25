"""Python 3.10 compatibility gate: no 3.11+/3.12+ APIs in src/."""

import ast
import builtins
import importlib
import sys
import types
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src" / "dashboard"
PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

BANNED_NAMES = {
    "StrEnum",
    "Self",
    "Never",
    "assert_never",
    "ExceptionGroup",
    "BaseExceptionGroup",
}
BANNED_IMPORTS = {
    "datetime": {"UTC"},
    "typing": {"Self", "Never", "assert_never"},
    "enum": {"StrEnum"},
    "asyncio": {"TaskGroup", "timeout"},
    "itertools": {"batched"},
    "hashlib": {"file_digest"},
    "contextlib": {"chdir"},
}
BANNED_ATTRS = {
    ("datetime", "UTC"),
    ("asyncio", "timeout"),
    ("asyncio", "TaskGroup"),
    ("itertools", "batched"),
    ("hashlib", "file_digest"),
    ("contextlib", "chdir"),
}
BANNED_ATTR_NAMES = {"autocommit"}


def find_violations(source: str, filename: str = "<string>") -> list[str]:
    """Return human-readable violations found in one Python source string."""
    tree = ast.parse(source, filename=filename)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in BANNED_IMPORTS:
            for alias in node.names:
                if alias.name in BANNED_IMPORTS[node.module]:
                    found.append(
                        f"{filename}:{node.lineno}: import {node.module}.{alias.name}"
                    )
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and (node.value.id, node.attr) in BANNED_ATTRS
            ):
                found.append(
                    f"{filename}:{node.lineno}: {node.value.id}.{node.attr}"
                )
            elif node.attr in BANNED_ATTR_NAMES:
                found.append(f"{filename}:{node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            found.append(f"{filename}:{node.lineno}: {node.id}")
    return found


def test_sources_have_no_python311_plus_apis():
    violations: list[str] = []
    files = sorted(SOURCE_DIR.rglob("*.py"))
    assert files
    for path in files:
        source = path.read_text(encoding="utf-8")
        violations.extend(find_violations(source, str(path.relative_to(SOURCE_DIR))))
    assert violations == []


def test_guard_detects_banned_apis_and_ignores_comments_and_strings():
    bad_sources = [
        "import datetime\nvalue = datetime.UTC\n",
        "from enum import StrEnum\n",
        "import asyncio\nasyncio.timeout(1)\n",
        "from typing import Self\n",
        "from itertools import batched\n",
        "import sqlite3\nconn.autocommit = True\n",
        "import sqlite3\nraise ExceptionGroup('x', [])\n",
    ]
    for source in bad_sources:
        assert find_violations(source), source
    clean = 'text = "datetime.UTC"\n# asyncio.timeout\nvalue = 1\n'
    assert find_violations(clean) == []


def test_tomli_fallback_import_when_tomllib_is_missing(monkeypatch):
    fake = types.ModuleType("tomli")
    fake.loads = lambda text: {}  # type: ignore[attr-defined]
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "tomllib":
            raise ModuleNotFoundError("No module named 'tomllib'")
        return real_import(name, *args, **kwargs)

    package = importlib.import_module("dashboard")
    original = sys.modules.get("dashboard.watchlist")
    try:
        monkeypatch.setitem(sys.modules, "tomli", fake)
        monkeypatch.setattr(builtins, "__import__", fake_import)
        sys.modules.pop("dashboard.watchlist", None)
        reloaded = importlib.import_module("dashboard.watchlist")
        assert reloaded.tomllib is fake
    finally:
        if original is not None:
            sys.modules["dashboard.watchlist"] = original
            setattr(package, "watchlist", original)


def test_pyproject_declares_conditional_tomli_dependency():
    text = PYPROJECT.read_text(encoding="utf-8")
    assert "tomli>=2.0; python_version < '3.11'" in text
