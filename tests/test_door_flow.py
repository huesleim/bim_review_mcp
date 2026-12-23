# -*- coding: utf-8 -*-
"""De ponta a ponta contra o Revit falso: QA de portas -> espelhar a maçaneta -> clique -> QA refeito."""
import pytest

from revit_qa_mcp.demo_data import demo_snapshot
from revit_qa_mcp.project import build_project_info, project_facts, project_header, sheet_stage
from revit_qa_mcp.rules import load_rules
from revit_qa_mcp.config import DEFAULT_RULES
from revit_qa_mcp.workflow import Workflow

from fake_routes import FakeRevit


@pytest.fixture
def revit(cfg):
    fake = FakeRevit()
    cfg.bridge = fake.start()
    w = Workflow(cfg)
    yield w, fake
    w.close()
    fake.stop()


def test_door_fix_end_to_end(revit):
    w, fake = revit
    w.qa_check(["door_clearance"])
    door = w._load_last_qa()["findings"][0]
    assert door["sheets"] == ["0002"] and [it["flip"]["resolves"] for it in door["items"]] == [True, False]

    fix = w.propose_door_fix("0" + door["id"])
    assert [r["door"] for r in fix["resolves"]] == ["Porta P01"]
    assert [r["door"] for r in fix["does_not_resolve"]] == ["Porta P02"] and "nenhuma posição" in fix["does_not_resolve"][0]["why"]
    assert fix["revit"]["selected"] == 1 and fake.calls[-1][2]["ids"] == [6001]
    card = w.review_card(fix["proposal_id"])
    assert card["can_apply"] and "flipHand" in card["diff"]

    res = w.approve_from_card(fix["proposal_id"])
    assert res["ok"] and "1 ocorrência(s) de erro restante(s)" in res["message"]
    left = w._load_last_qa()["findings"]
    assert len(left) == 1 and [it["subject"] for it in left[0]["items"]] == ["Porta P02"]


def test_finding_number_with_leading_zero_and_occurrence(revit):
    w, _ = revit
    w.qa_check(["door_clearance"])
    fid = w._load_last_qa()["findings"][0]["id"]
    assert w.show_in_revit("0" + fid)["finding"] == fid
    assert w.show_in_revit(fid + ".2")["elements"] == 2      # porta P02 + o elemento que limita


def test_door_fix_refuses_other_checks(wf):
    wf.qa_check(["revit_warnings"])
    with pytest.raises(Exception, match="maçaneta"):
        wf.propose_door_fix("1")


def test_sheet_stage_from_browser_folder():
    rules = load_rules(DEFAULT_RULES)
    for group, stage in (("02_ESTUDO", "EP"), ("03_LEGAL", "PL"), ("ANTEPROJETO", "AP"), ("EX - EXECUTIVO", "EX"), ("DETALHES", None), (None, None)):
        assert sheet_stage(group, rules) == stage


def test_header_facts_and_points():
    rules, snap = load_rules(DEFAULT_RULES), demo_snapshot()
    assert project_header(snap)["project"] == "Torre demo"
    facts = {f["key"]: f for f in project_facts(snap, rules)}
    assert facts["parking"]["value"] == "96" and facts["parking"]["source"] == "contagem no modelo"
    assert facts["towers"]["value"] is None                                  # sem dado: o relatório mostra "a definir"
    whys = " ".join(p["why"] for p in build_project_info(snap, rules)["points"])
    assert "TOPOGRAFIA.dwg (descarregado)" in whys and "ANTIGO.rvt" in whys
