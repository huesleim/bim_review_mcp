# -*- coding: utf-8 -*-
"""Token compartilhado: o servidor cria e envia; as rotas (aqui, o Revit falso) recusam POST sem ele."""
import ast
import re

import pytest

from revit_qa_mcp.bridge import BridgeError, HttpBridge, load_token, make_bridge, token_path

from conftest import PROJECT
from fake_routes import FakeRevit

STARTUP = PROJECT / "revit_side" / "RevitQA.extension" / "startup.py"


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    path = tmp_path / "home" / ".revit_qa_mcp" / "token"
    monkeypatch.setenv("REVIT_QA_TOKEN_FILE", str(path))
    return path


def test_token_is_created_once_and_reused(token_file):
    assert token_path() == token_file and not token_file.exists()
    assert load_token(create=False) is None
    first = load_token()
    assert re.fullmatch(r"[0-9a-f]{32}", first) and token_file.read_text(encoding="utf-8") == first
    assert load_token() == first and load_token(create=False) == first


def test_make_bridge_sends_the_token(token_file):
    bridge = make_bridge("http://127.0.0.1:1/revit_qa")
    assert bridge.token == load_token(create=False)
    assert make_bridge("mock").name == "mock"                    # a ponte mock não cria token


def test_routes_refuse_posts_without_or_with_wrong_token():
    fake = FakeRevit(token="segredo")
    url = fake.start()
    try:
        assert HttpBridge(url, token="segredo").snapshot()["project"]["number"] == "P016"
        assert HttpBridge(url, token="segredo").select([5001], 101)["ok"] is True
        for wrong in (None, "outro"):
            bridge = HttpBridge(url, token=wrong)
            with pytest.raises(BridgeError, match="erro 403"):
                bridge.snapshot()
            with pytest.raises(BridgeError, match="erro 403"):
                bridge.dry_run("x = 1", {}, {})
        assert HttpBridge(url).status()["connected"] is True      # /status é GET e não precisa de token
        assert [c for c in fake.calls if c[1].endswith("/dry_run") and c[2].get("token") is None]  # chegou sem token e foi recusado
    finally:
        fake.stop()


def test_revit_side_guards_every_post_route():
    """startup.py roda só no Revit; aqui conferimos pela árvore do código que todo POST chama _token_problem antes de agir."""
    tree = ast.parse(STARTUP.read_text(encoding="utf-8"))
    posts = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and any(
                        isinstance(k.value, ast.List) and any(getattr(e, "value", None) == "POST" for e in k.value.elts)
                        for k in dec.keywords if k.arg == "methods"):
                    posts.append(node)
    assert {f.name for f in posts} == {"snapshot", "select", "set_project_info", "mark", "dry_run", "run"}
    for func in posts:
        guard_line = next((n.lineno for n in ast.walk(func)
                           if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_token_problem"), None)
        first_action = next((n.lineno for n in ast.walk(func)
                             if isinstance(n, ast.Attribute) and n.attr in ("collect", "ActiveUIDocument", "run_script")), None)
        assert guard_line is not None, func.name
        assert first_action is None or guard_line < first_action, "{} age antes de checar o token".format(func.name)
