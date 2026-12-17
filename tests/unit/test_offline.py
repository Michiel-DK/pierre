"""README, "Run it": `make test` runs the unit tests with "no network, no database, no API key". Each half, held."""
from __future__ import annotations

import ast
import re
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# The guard is tests/unit/conftest.py (pytest imports it under its own module name, so its error class is matched by text).


def test_the_readme_says_it():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert "make test # unit tests: no network, no database, no API key" in readme


@pytest.mark.parametrize("host", ["example.com", "api.anthropic.com", "generativelanguage.googleapis.com"])
def test_a_connection_off_this_machine_is_refused(host):
    with pytest.raises(OSError, match="make test is offline"):
        socket.create_connection((host, 443), timeout=1)


def test_a_connection_to_a_public_address_is_refused_without_a_lookup():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(OSError, match="make test is offline"):
            s.connect(("93.184.216.34", 443))
        with pytest.raises(OSError, match="make test is offline"):
            s.connect_ex(("8.8.8.8", 53))
    finally:
        s.close()


def test_loopback_stays_open():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        with socket.create_connection(("localhost", server.getsockname()[1]), timeout=2):
            pass
    finally:
        server.close()


DB_DRIVERS = {"psycopg2", "psycopg", "sqlalchemy", "asyncpg", "pgvector", "sqlite3", "pymongo", "redis", "duckdb"}


def test_no_test_and_no_module_imports_a_database_driver():
    found = []
    for base in ("pierre", "scripts", "tests"):
        for path in sorted((ROOT / base).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                found += [f"{path.relative_to(ROOT)}: {n}" for n in names if n.split(".")[0] in DB_DRIVERS]
    assert found == []


def test_make_test_runs_with_no_api_key():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = re.search(r"^test:\n\t(.*)\n", text, re.M).group(1)
    assert recipe.startswith("GOOGLE_API_KEY= env -u ANTHROPIC_API_KEY ")
    assert recipe.endswith(" -m pytest -q")
