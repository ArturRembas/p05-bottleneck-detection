"""Verify configurable backend URL without starting Streamlit."""

import ast
import os
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "industrial_workspace.py"


def evaluate_base_url():
    tree = ast.parse(UI.read_text())

    assignments = [
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "BASE"
            for target in node.targets
        )
    ]

    assert len(assignments) == 1

    expression = ast.Expression(body=assignments[0].value)
    code = compile(expression, str(UI), "eval")

    return eval(code, {"os": os})


def test_default_local_backend():
    with patch.dict(os.environ, {}, clear=True):
        assert evaluate_base_url() == "http://127.0.0.1:8011"


def test_compose_backend():
    with patch.dict(
        os.environ,
        {"P05_API_URL": "http://backend:8000"},
        clear=True,
    ):
        assert evaluate_base_url() == "http://backend:8000"


def test_custom_backend():
    with patch.dict(
        os.environ,
        {"P05_API_URL": "http://localhost:9000"},
        clear=True,
    ):
        assert evaluate_base_url() == "http://localhost:9000"


def test_trailing_slash_normalization():
    with patch.dict(
        os.environ,
        {"P05_API_URL": "http://backend:8000/"},
        clear=True,
    ):
        assert evaluate_base_url() == "http://backend:8000"
