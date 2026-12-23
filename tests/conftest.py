# -*- coding: utf-8 -*-
import json
import shutil
from pathlib import Path

import pytest

from revit_qa_mcp.config import DEFAULT_RULES, Config
from revit_qa_mcp.workflow import Workflow

PROJECT = Path(__file__).resolve().parents[1]


def full_rules_path(tmp_path):
    """As regras de exemplo sem 'only_checks': os testes cobrem todas as checagens."""
    rules = json.loads((DEFAULT_RULES).read_text(encoding="utf-8"))
    rules.pop("only_checks", None)
    path = tmp_path / "example_rules.json"
    path.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _isolated_token_file(tmp_path, monkeypatch):
    """Nenhum teste pode criar ~/.revit_qa_mcp/token no computador de quem roda pytest."""
    monkeypatch.setenv("REVIT_QA_TOKEN_FILE", str(tmp_path / "token_home" / "token"))


@pytest.fixture
def cfg(tmp_path):
    lib_root = tmp_path / "library"
    shutil.copytree(PROJECT / "library", lib_root)
    shutil.copytree(PROJECT / "tests" / "library", lib_root, dirs_exist_ok=True)   # scripts só de teste
    return Config(
        library_root=lib_root,
        state_dir=tmp_path / "state",
        rules_path=full_rules_path(tmp_path),
        allow_mock_dry_runs=True,
        live_report=False,  # os testes do servidor local ligam isto explicitamente
    )


@pytest.fixture
def wf(cfg):
    w = Workflow(cfg)
    yield w
    w.close()
