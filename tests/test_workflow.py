# -*- coding: utf-8 -*-
import json

import pytest

from revit_qa_mcp.approvals import ApprovalError
from revit_qa_mcp.bridge import BridgeError
from revit_qa_mcp.workflow import WorkflowError

RENUM = "verified/Pranchas__Renumerar.py"
EDIT = [{"old": 'default="0001"', "new": 'default="0100"'}]


def test_propose_from_verified_creates_draft_copy_and_leaves_original(wf):
    before, _ = wf.lib.source(RENUM)
    res = wf.propose_change(RENUM, edits=EDIT, reason="número inicial 0100")
    assert res["target"] == "drafts/Pranchas__Renumerar.py"
    assert "-" in res["diff"] and '+    default="0100"' in res["diff"]
    assert wf.lib.source(RENUM)[0] == before                       # original intacto
    assert not wf.lib.exists(res["target"])                        # nada salvo antes de aprovar/aplicar


def test_edit_must_match_exactly_once(wf):
    with pytest.raises(WorkflowError, match="0x"):
        wf.propose_change(RENUM, edits=[{"old": "texto que não existe", "new": "x"}])
    with pytest.raises(WorkflowError, match=r"\d+x"):
        wf.propose_change(RENUM, edits=[{"old": "sheet", "new": "x"}])      # aparece várias vezes
    with pytest.raises(WorkflowError):
        wf.propose_change(RENUM)                                            # nem edits nem content
    with pytest.raises(WorkflowError):
        wf.propose_change(RENUM, edits=EDIT, new_content="x")               # os dois


def test_static_new_findings_only_for_introduced_issues(wf):
    res = wf.propose_change(RENUM, edits=[{"old": "doc = uidoc.Document", "new": "doc = uidoc.Document\nlabel = f'{doc}'"}])
    assert [f["rule"] for f in res["static_new"]] == ["PY3_FSTRING"]


def test_apply_requires_human_approval(wf):
    pid = wf.propose_change(RENUM, edits=EDIT)["proposal_id"]
    with pytest.raises(ApprovalError, match="não está aprovada"):
        wf.apply(pid)
    wf.store.approve(pid)                                                   # ato humano (CLI)
    out = wf.apply(pid)
    assert out["status"] == "applied"
    assert 'default="0100"' in wf.lib.source("drafts/Pranchas__Renumerar.py")[0]
    assert wf.lib.source(RENUM)[0].count('default="0001"') == 1             # verified continua igual
    with pytest.raises(ApprovalError):                                      # não reaplica
        wf.apply(pid)


def test_tampering_after_approval_is_blocked(wf, cfg):
    pid = wf.propose_change(RENUM, edits=EDIT)["proposal_id"]
    wf.store.approve(pid)
    path = cfg.state_dir / "proposals" / (pid + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["payload"]["new_content"] += "\nimport os; os.remove('x')\n"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ApprovalError, match="difere do que foi aprovado"):
        wf.apply(pid)
    assert not wf.lib.exists("drafts/Pranchas__Renumerar.py")


def test_stale_when_draft_changed_after_proposal(wf):
    first = wf.propose_change(RENUM, edits=EDIT)["proposal_id"]
    wf.store.approve(first)
    wf.apply(first)
    draft = "drafts/Pranchas__Renumerar.py"
    p2 = wf.propose_change(draft, edits=[{"old": 'default="0100"', "new": 'default="0200"'}])["proposal_id"]
    wf.store.approve(p2)
    wf.lib.write_source(draft, wf.lib.source(draft)[0] + "\n# mudança por fora\n")
    out = wf.apply(p2)
    assert out["status"] == "stale"


def test_new_script_only_in_drafts(wf):
    ok = wf.propose_change("drafts/novo.py", new_content="# -*- coding: utf-8 -*-\nprint('oi')\n", reason="teste")
    assert ok["target"] == "drafts/novo.py"
    with pytest.raises(WorkflowError):
        wf.propose_change("verified/novo.py", new_content="x = 1\n")
    with pytest.raises(WorkflowError):
        wf.propose_change(RENUM, new_content="x = 1\n", new_name="../fora.py")


def test_dry_run_on_proposal_and_static_gate(wf):
    pid = wf.propose_change(RENUM, edits=EDIT)["proposal_id"]
    rep = wf.dry_run(pid)
    assert rep["ok"] and rep["mock"] and rep["executed"] is False and rep["scope"] == "full"
    assert wf.store.get(pid)["dry_run"]["mock"] is True
    bad = wf.propose_change("drafts/ruim.py", new_content="# -*- coding: utf-8 -*-\nx = f'{1}'\n")["proposal_id"]
    res = wf.dry_run(bad)
    assert res["ok"] is False and res["stage"] == "static"


def test_dry_run_unsupported_for_wpf_script(wf):
    res = wf.dry_run("verified/Exemplo__Janela_WPF.py")
    assert res["ok"] is False and res["stage"] == "unsupported"


def test_promote_flow(wf, cfg):
    draft = "drafts/Exemplo__Rascunho_A.py"
    with pytest.raises(WorkflowError, match="dry run"):
        wf.propose_promote(draft)                                           # sem dry run
    wf.dry_run(draft)
    res = wf.propose_promote(draft, reason="testado")
    assert any("MOCK" in w for w in res["warnings"])
    wf.store.approve(res["proposal_id"])
    wf.apply(res["proposal_id"])
    assert wf.lib.exists("verified/Exemplo__Rascunho_A.py") and not wf.lib.exists(draft)
    cfg.allow_mock_dry_runs = False
    wf.dry_run("drafts/Exemplo__Rascunho_B.py")
    with pytest.raises(WorkflowError, match="MOCK"):
        wf.propose_promote("drafts/Exemplo__Rascunho_B.py")


def test_run_on_model_needs_approval_and_mock_bridge_cannot_execute(wf):
    res = wf.propose_run(RENUM, params={"answers": ["0100"]})
    assert any("nenhum dry run" in w for w in res["warnings"])
    with pytest.raises(ApprovalError):
        wf.apply(res["proposal_id"])
    wf.store.approve(res["proposal_id"])
    with pytest.raises(BridgeError):
        wf.apply(res["proposal_id"])
    assert wf.store.get(res["proposal_id"])["status"] == "failed"


def test_run_warnings_for_drafts_and_unsupported(wf):
    assert any("rascunho" in w for w in wf.propose_run("drafts/Exemplo__Rascunho_A.py")["warnings"])
    assert any("impossível" in w for w in wf.propose_run("verified/Exemplo__Programa_externo.py")["warnings"])
    with pytest.raises(WorkflowError):
        wf.propose_run("reference/Exemplo__Referencia.py")


def test_qa_reports_the_three_states_per_norm(wf):
    qa = wf.qa_check(["ramp_slope", "tag_values"])
    assert qa["source"].startswith("mock")
    assert [(n["item"], n["pass"], n["fail"], n["unverified"]) for n in qa["norms"]] == [("6.6.2.1", 1, 1, 1)]


def test_ramps_have_no_place_in_plan_so_marks_are_refused(wf):
    wf.qa_check(["ramp_slope"])
    with pytest.raises(WorkflowError, match="não tem ocorrências"):
        wf.propose_marks()
