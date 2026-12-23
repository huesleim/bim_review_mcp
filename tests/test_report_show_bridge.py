# -*- coding: utf-8 -*-
import json
import re
import time
from datetime import date

import pytest

from revit_qa_mcp.config import DEFAULT_RULES
from revit_qa_mcp.bridge import BridgeError, HttpBridge
from revit_qa_mcp.checks import run_checks
from revit_qa_mcp.demo_data import demo_snapshot
from revit_qa_mcp.report import build_report
from revit_qa_mcp.rules import load_rules
from revit_qa_mcp.workflow import StaleQA, Workflow, WorkflowError

from conftest import PROJECT
from fake_routes import FakeRevit

TODAY = date(2026, 10, 26)


@pytest.fixture
def rules():
    return dict(load_rules(DEFAULT_RULES), disabled_checks=[], only_checks=[])


@pytest.fixture
def fake():
    f = FakeRevit()
    f.url = f.start()
    yield f
    f.stop()


def by_check(findings, check):
    return [f for f in findings if f["check"] == check]


# ------------------------------------------------------------ achados com local
def test_finding_ids_levels_and_views(rules):
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=1)
    allf = res["all_findings"]
    assert [f["id"] for f in allf] == [str(i) for i in range(1, len(allf) + 1)]
    assert len(allf) > len(res["findings"])                       # a lista limitada é menor; ids vêm da completa
    elev = by_check(allf, "elevation_tags")[0]
    assert (elev["level"], elev["view_id"], elev["ids"]) == ("Pav 03", 103, [])
    room = by_check(allf, "rooms")[0]
    assert room["level"] == "Pav 01" and room["view_id"] == 101 and room["ids"]
    assert by_check(allf, "tag_values")[0]["view_id"] == 102 and by_check(allf, "tag_values")[0]["level"] == "Pav 02"
    assert by_check(allf, "count_mismatch")[0]["view_id"] == 9001
    assert by_check(allf, "sheet_numbers")[0]["view_id"] == 14 and by_check(allf, "sheet_numbers")[0]["level"] is None
    assert any(f["view_id"] is None and not f["ids"] for f in by_check(allf, "revision_table"))   # sem local


# ------------------------------------------------------------ qa_check e show_in_revit (mock)
def test_qa_check_is_slim_and_saves_everything(wf):
    wf.cfg.max_findings_per_check = 1
    out = wf.qa_check()
    assert all(set(f) == {"id", "category", "check", "severity", "message", "sheet", "level", "count"} for f in out["findings"])
    assert out["totals"]["error"] >= 1 and out["omitted"]
    saved = json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))
    assert len(saved["findings"]) > len(out["findings"]) and saved["source"] == "mock"


def test_show_in_revit_mock_and_errors(wf):
    with pytest.raises(WorkflowError, match="ainda não há QA"):
        wf.show_in_revit("F1")
    wf.qa_check()
    out = wf.show_in_revit("f1")                                  # minúsculas valem
    assert out["finding"] == "1" and out["revit"]["mock"] is True and "MOCK" in out["revit"]["note"]
    with pytest.raises(WorkflowError, match="exemplo '3'"):
        wf.show_in_revit("três")
    with pytest.raises(WorkflowError, match="não existe"):
        wf.show_in_revit("F999")
    saved = json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))
    nolocal = next(f for f in saved["findings"] if f["view_id"] is None and not f["ids"])
    with pytest.raises(WorkflowError, match="não tem um local"):
        wf.show_in_revit(nolocal["id"])


def test_show_in_revit_warns_when_qa_is_old(wf):
    wf.qa_check()
    path = wf.store.root / "last_qa.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["epoch"] = time.time() - 3600
    path.write_text(json.dumps(data), encoding="utf-8")
    assert "há 60 min" in wf.show_in_revit("F1")["note"]


# ------------------------------------------------------------ relatório
def test_report_is_self_contained_and_data_is_valid(wf, monkeypatch):
    opened = []
    monkeypatch.setattr("revit_qa_mcp.workflow.webbrowser.open", lambda url: opened.append(url) or True)
    out = wf.qa_report(open_browser=True)
    assert opened and opened[0].startswith("file://") and out["opened_in_browser"] and out["verdict"] == "bloqueado"
    html = open(out["report"], encoding="utf-8").read()
    assert "Pranchas" in html and "Projeto" in html and "https://" not in html and "http://" not in html
    data = json.loads(re.search(r'id="data">(.*?)</script>', html, re.S).group(1))
    assert data["source"] == "mock" and len(data["findings"]) == sum(out["totals"].values())
    assert (wf.store.root / "reports" / "latest.html").is_file()
    opened.clear()
    wf.qa_report(open_browser=False)
    assert not opened


def test_report_escapes_model_text():
    evil = "</script><img src=x onerror=alert(1)> "
    html = build_report({"project": {"title": evil}, "source": "revit", "ran": ["rooms"], "levels": [],
                         "findings": [{"id": "F1", "check": "rooms", "severity": "error", "message": evil,
                                       "level": None, "view_id": None, "ids": []}]})
    assert "</script><img" not in html and " " not in html
    data = json.loads(re.search(r'id="data">(.*?)</script>', html, re.S).group(1))
    assert data["findings"][0]["message"] == evil                # o texto chega intacto, só não vira HTML


def test_report_only_uses_textcontent_for_data():
    tpl = (PROJECT / "src" / "revit_qa_mcp" / "report_template.html").read_text(encoding="utf-8")
    script = tpl.split('<script>')[1]
    allowed_html = re.findall(r"insertAdjacentHTML\([^)]*\)", script)
    assert all("LEVEL_SVG" in a or "DOC_SVG" in a for a in allowed_html)   # HTML só para os SVGs fixos
    assert "innerHTML" not in script


# ------------------------------------------------------------ HttpBridge contra o Revit falso
def test_http_bridge_roundtrip(fake):
    b = HttpBridge(fake.url)
    assert b.status()["document"] == "Fake.rvt"
    assert b.snapshot()["project"]["number"] == "P016"
    assert b.select([5001], 101)["view"] == "Planta Pav 01"
    assert b.dry_run("x = 1", {}, {})["ok"] is True
    assert [c[1] for c in fake.calls] == ["/revit_qa/status", "/revit_qa/snapshot", "/revit_qa/select", "/revit_qa/dry_run"]
    assert fake.calls[2][2] == {"ids": [5001], "view_id": 101}


def test_http_bridge_errors(fake):
    b = HttpBridge(fake.url)
    with pytest.raises(BridgeError, match="erro 500"):
        b._call("/nao_existe", {})
    dead = HttpBridge("http://127.0.0.1:9/revit_qa", timeout=2)    # porta fechada
    with pytest.raises(BridgeError, match="Routes"):
        dead.status()


def test_workflow_with_real_bridge_class(cfg, fake):
    cfg.bridge = fake.url
    wf = Workflow(cfg)
    out = wf.qa_check()
    assert out["source"] == "revit"
    room = next(f for f in json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))["findings"] if f["check"] == "rooms")
    shown = wf.show_in_revit(room["id"])
    assert shown["revit"]["mock"] is False
    _, path, body = fake.calls[-1]
    assert path == "/revit_qa/select" and body["view_id"] == 101 and body["ids"] == room["ids"]
    plan = next(f for f in json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))["findings"] if f["check"] == "elevation_tags")
    assert wf.show_in_revit(plan["id"])["revit"]["view"] == "Planta Pav 03"


# ------------------------------------------------------------ ocorrências e informações do projeto
def test_show_a_single_occurrence_of_a_grouped_finding(cfg, fake):
    cfg.bridge = fake.url
    wf = Workflow(cfg)
    try:
        wf.qa_check()
        saved = json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))
        floors = next(f for f in saved["findings"] if f["check"] == "revit_warnings" and "Pisos" in f["message"])
        assert floors["count"] == 2 and floors["items"] == [{"ids": [9201, 9202]}, {"ids": [9203, 9204]}]
        wf.show_in_revit(floors["id"], item=1)
        _, path, body = fake.calls[-1]
        assert path == "/revit_qa/select" and body["ids"] == [9203, 9204]
        assert body["document"] == "Torre demo"                              # o Revit confere se é o mesmo modelo
        wf.show_in_revit("#" + floors["id"])                                 # '#3', 'F3' e '3' valem; sem 'item' mostra o grupo todo
        assert fake.calls[-1][2]["ids"] == [9201, 9202, 9203, 9204]
        with pytest.raises(WorkflowError, match="não tem a ocorrência 5"):
            wf.show_in_revit(floors["id"], item=5)
    finally:
        wf.close()


def test_project_info_is_written_only_with_matching_old_values(cfg, fake):
    cfg.bridge = fake.url
    wf = Workflow(cfg)
    try:
        wf.qa_check()
        ok = wf.set_project_info([{"key": "-1003", "value": "Cliente X", "old": ""}])
        assert ok["ok"] is True and ok["applied"][0]["new"] == "Cliente X"
        assert fake.calls[-1][1] == "/revit_qa/set_project_info" and fake.calls[-1][2]["document"] == "Torre demo"
        saved = json.loads((wf.store.root / "last_qa.json").read_text(encoding="utf-8"))
        assert {p["key"]: p["value"] for p in saved["info"]["model"]["params"]}["-1003"] == "Cliente X"
        stale = wf.set_project_info([{"key": "-1003", "value": "Outro", "old": ""}])      # o valor já não é o que a página mostrava
        assert stale["ok"] is False and "mudou" in stale["problems"][0]
        for bad in ([], [{"key": 1, "value": "x"}], [{"key": "-1003", "value": "x" * 501}], "texto"):
            with pytest.raises(WorkflowError):
                wf.set_project_info(bad)
        with pytest.raises(StaleQA):
            wf.set_project_info([{"key": "-1003", "value": "a", "old": "Cliente X"}], run="123")
    finally:
        wf.close()


def test_project_info_in_mock_mode_writes_nothing(wf):
    wf.qa_check()
    out = wf.set_project_info([{"key": "-1003", "value": "Cliente X", "old": ""}])
    assert out["mock"] is True and "nada foi gravado" in out["note"]
