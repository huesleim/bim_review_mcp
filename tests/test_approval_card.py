# -*- coding: utf-8 -*-
"""Card de aprovação no chat (MCP Apps): só o botão aprova; o servidor decide com dados gravados por ele."""
import asyncio
import json

import pytest

from revit_qa_mcp.server import APPROVE_URI, approve_html, create_server
from revit_qa_mcp.workflow import WorkflowError


def _draft(wf, name="drafts/TESTES__Ola.py"):
    pid = wf.propose_change(name, new_content="print('oi')\n", reason="teste")["proposal_id"]
    wf.dry_run(pid)
    return pid


def test_card_data_comes_from_server_records(wf):
    pid = _draft(wf)
    card = wf.review_card(pid)
    assert card["proposal_id"] == pid and card["can_apply"] and card["status"] == "proposed"
    assert set(card["totals"]) == {"added", "modified", "deleted"}


def test_approve_from_card_applies_once(wf):
    pid = _draft(wf)
    res = wf.approve_from_card(pid)
    assert res["ok"] and res["status"] == "applied"
    assert wf.lib.exists("drafts/TESTES__Ola.py")
    with pytest.raises(WorkflowError):                       # segundo clique não reaplica
        wf.approve_from_card(pid)


def test_reject_from_card_blocks_apply(wf):
    pid = _draft(wf)
    assert wf.reject_from_card(pid)["status"] == "rejected"
    assert not wf.review_card(pid)["can_apply"]
    with pytest.raises(WorkflowError):
        wf.approve_from_card(pid)


def test_run_on_model_needs_real_dry_run(wf):
    pid = wf.propose_run("verified/Pranchas__Renumerar.py", reason="x")["proposal_id"]
    card = wf.review_card(pid)
    assert not card["can_apply"] and "teste a seco" in card["blocked"]
    with pytest.raises(WorkflowError):
        wf.approve_from_card(pid)


def test_content_change_after_proposal_is_refused(wf, tmp_path):
    pid = _draft(wf)
    p = wf.store.get(pid)
    p["payload"]["new_content"] = "print('outra coisa')\n"    # alguém mexe no arquivo da proposta
    wf.store._write(p)
    with pytest.raises(Exception):
        wf.approve_from_card(pid)
    assert not wf.lib.exists("drafts/TESTES__Ola.py")


def test_html_is_self_contained():
    html = approve_html()
    assert "__BUNDLE__" not in html and "const App = (() =>" in html
    assert "http://" not in html.split("<script")[0] and "unpkg" not in html


def test_mcp_surface_hides_button_tools_from_model(cfg):
    from mcp.shared.memory import create_connected_server_and_client_session as conn
    made = create_server(cfg)
    srv = made[0] if isinstance(made, tuple) else made

    async def run():
        async with conn(srv._mcp_server) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert tools["review_proposal"].meta["ui"]["resourceUri"] == APPROVE_URI
            for name in ("approve_and_apply", "reject_from_card"):
                assert tools[name].meta["ui"]["visibility"] == ["app"]
            res = await c.read_resource(APPROVE_URI)
            assert res.contents[0].mimeType == "text/html;profile=mcp-app"
    asyncio.run(run())


def test_publish_button_writes_pushbutton_in_triage_panel(wf, tmp_path):
    wf.cfg.buttons_root = tmp_path / "ext_root"
    pid = _draft(wf, "drafts/Vagas__Numerar_vagas.py")
    wf.approve_from_card(pid)                                                     # salva o rascunho
    with pytest.raises(WorkflowError):
        wf.propose_button("drafts/Vagas__Numerar_vagas.py", "Numerar/vagas")      # nome com barra recusado
    wf.dry_run("drafts/Vagas__Numerar_vagas.py")
    prop = wf.propose_button("drafts/Vagas__Numerar_vagas.py", "Numerar vagas", "Numera vagas por pavimento.")
    folder = tmp_path / "ext_root" / "RevitQATools.extension" / "Revit QA.tab" / "FERRAMENTAS TRIAGEM.panel" / "Numerar vagas.pushbutton"
    assert prop["folder"] == str(folder) and not folder.exists()                 # nada escrito antes do clique
    res = wf.approve_from_card(prop["proposal_id"])
    assert res["ok"] and "FERRAMENTAS TRIAGEM" in res["message"] and "Reload" in res["message"]
    script = (folder / "script.py").read_text(encoding="utf-8")
    assert "TRIAGEM" in script and "print('oi')" in script
    assert '"Numerar vagas"' in (folder / "bundle.yaml").read_text(encoding="utf-8")
    again = wf.propose_button("drafts/Vagas__Numerar_vagas.py", "Numerar vagas")  # republicar o próprio botão é permitido
    assert any("substitui" in w for w in again["warnings"])


def test_publish_button_refuses_foreign_button_and_changed_script(wf, tmp_path):
    wf.cfg.buttons_root = tmp_path / "ext_root"
    foreign = tmp_path / "ext_root" / "RevitQATools.extension" / "Revit QA.tab" / "FERRAMENTAS TRIAGEM.panel" / "Meu.pushbutton"
    foreign.mkdir(parents=True)
    (foreign / "script.py").write_text("x = 1\n")
    pid = _draft(wf)
    wf.approve_from_card(pid)
    wf.dry_run("drafts/TESTES__Ola.py")
    with pytest.raises(WorkflowError):
        wf.propose_button("drafts/TESTES__Ola.py", "Meu")                         # botão que não é do revit-qa-mcp
    prop = wf.propose_button("drafts/TESTES__Ola.py", "Ola")
    wf.lib.write_source("drafts/TESTES__Ola.py", "print('mudou')\n")
    assert wf.approve_from_card(prop["proposal_id"])["status"] == "stale"


def _post(url, body, origin=None):
    import urllib.request, urllib.error
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    if origin:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_dashboard_approval_panel_applies_only_on_click(wf):
    wf.cfg.live_report = True
    wf.qa_report(open_browser=False)
    pid = _draft(wf)
    base = wf.viewer.url.rstrip("/")
    assert _post(base + "/pending", {"token": "errado"})[0] == 403
    code, res = _post(base + "/pending", {"token": wf.viewer.token}, origin=base)
    assert code == 200 and [c["proposal_id"] for c in res["proposals"]] == [pid] and res["version"] == wf.viewer.version
    assert wf.viewer.page_open                                                          # a página aberta se atualiza; não abrir outra
    assert _post(base + "/decide", {"token": "errado", "proposal": pid, "decision": "apply"})[0] == 403
    assert _post(base + "/decide", {"token": wf.viewer.token, "proposal": pid, "decision": "apply"}, origin="http://evil.example")[0] == 403
    assert not wf.lib.exists("drafts/TESTES__Ola.py")                                  # nada aplicado sem o clique certo
    code, res = _post(base + "/decide", {"token": wf.viewer.token, "proposal": pid, "decision": "apply"}, origin=base)
    assert code == 200 and res["status"] == "applied" and wf.lib.exists("drafts/TESTES__Ola.py")
    code, res = _post(base + "/decide", {"token": wf.viewer.token, "proposal": pid, "decision": "apply"}, origin=base)
    assert code != 200                                                                   # segundo clique não reaplica


def test_mark_plan_goes_from_qa_to_revit_only_after_click():
    from revit_qa_mcp.config import Config
    from revit_qa_mcp.workflow import Workflow
    from fake_routes import FakeRevit
    import tempfile, shutil
    from pathlib import Path
    from conftest import PROJECT, full_rules_path
    tmp = Path(tempfile.mkdtemp())
    shutil.copytree(PROJECT / "library", tmp / "library")
    fake = FakeRevit()
    cfg = Config(library_root=tmp / "library", state_dir=tmp / "state", rules_path=full_rules_path(tmp),
                 bridge=fake.start(), live_report=False)
    w = Workflow(cfg)
    try:
        w.qa_check()
        prop = w.propose_marks()
        assert prop["levels"] == ["Pav 01"] and prop["marks"] > 0
        assert not [c for c in fake.calls if c[1].endswith("/mark")]                        # nada desenhado antes do clique
        card = w.review_card(prop["proposal_id"])
        assert card["can_apply"] and "porta(s) estreita(s)" in card["summary"] and "ambiente(s) sem giro" in card["summary"]
        res = w.approve_from_card(prop["proposal_id"])
        assert res["ok"] and "Planta Pav 01 (prancha A-101 - Planta Pav 01)" in res["message"]
        marked = json.loads((w.store.root / "last_qa.json").read_text(encoding="utf-8"))["marked"]
        assert marked["views"][0]["sheet"] == "A-101 - Planta Pav 01"                       # o relatório mostra onde foi desenhado
        sent = [c for c in fake.calls if c[1].endswith("/mark")][0][2]
        kinds = {m["kind"] for m in sent["marks"]}
        assert kinds == {"cloud", "dim", "text", "circle"} and sent["document"] == "Torre demo"
    finally:
        w.close()
        fake.stop()
