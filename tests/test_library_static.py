# -*- coding: utf-8 -*-
import pytest

from revit_qa_mcp.library import LibraryError
from revit_qa_mcp.staticcheck import check_source


def rules(findings):
    return {f["rule"] for f in findings}


def test_index_flags(wf):
    by_id = {e["id"]: e for e in wf.lib.list_all()}
    assert by_id["verified/Exemplo__Programa_externo.py"]["dry_run"] == "none"
    assert by_id["verified/Exemplo__Janela_WPF.py"]["headless"] == "no"
    renum = by_id["verified/Pranchas__Renumerar.py"]
    assert renum["headless"] == "needs_answers" and renum["dry_run"] == "full" and renum["writes_model"]
    assert by_id["verified/Links__Procurar_links.py"]["dry_run"] == "partial"


def test_search_finds_by_portuguese_words(wf):
    top = wf.search_scripts("renumerar pranchas")[0]
    assert top["id"] == "verified/Pranchas__Renumerar.py"
    assert wf.search_scripts("links vinculo", limit=3)
    assert wf.search_scripts("zzzz nada") == []


def test_search_is_compact(wf):
    for r in wf.search_scripts("pranchas"):
        assert set(r) <= {"id", "status", "summary", "dry_run", "headless", "functions", "score"}


def test_read_range_and_cap(wf):
    r = wf.read_script("verified/Exemplo__Longo.py", 52, 60)
    assert r["start"] == 52 and r["end"] == 60 and "linha_50 = 50" in r["text"]
    big = wf.read_script("verified/Exemplo__Longo.py", 1)
    assert big["truncated"] and big["end"] == wf.cfg.max_read_lines


@pytest.mark.parametrize("bad", ["../secret.py", "verified/../../x.py", "/etc/passwd.py", "verified\\x.py", "other/x.py", "verified/x.txt"])
def test_path_traversal_rejected(wf, bad):
    with pytest.raises(LibraryError):
        wf.read_script(bad)


def test_static_py3_only():
    src = "# -*- coding: utf-8 -*-\nx = f'{1}'\ndef f(a: int) -> int:\n    return a\n"
    assert {"PY3_FSTRING", "PY3_ANNOTATION"} <= rules(check_source(src))


def test_static_coding_cookie():
    assert "NO_CODING_COOKIE" in rules(check_source("x = 'ação'\n"))
    assert "NO_CODING_COOKIE" not in rules(check_source("# -*- coding: utf-8 -*-\nx = 'ação'\n"))


def test_static_revit_api_by_version():
    src = "# -*- coding: utf-8 -*-\nv = e.Id.IntegerValue\n"
    assert "REVIT_INTEGERVALUE" in rules(check_source(src, 2025))
    assert "REVIT_INTEGERVALUE" not in rules(check_source(src, 2022))


def test_static_transactions():
    assert "TXN_NO_COMMIT" in rules(check_source("t = Transaction(doc, 'x')\nt.Start()\n"))
    ok = "t = Transaction(doc, 'x')\nt.Start()\nt.Commit()\n"
    assert not rules(check_source(ok)) & {"TXN_NO_COMMIT", "TXN_UNBALANCED"}


def test_static_user_scripts_known_findings(wf):
    sep = wf.static_check("verified/Exemplo__Sem_cabecalho.py")
    assert any(f["rule"] == "NO_CODING_COOKIE" for f in sep["findings"])
    area = wf.static_check("verified/Exemplo__API_antiga.py")
    assert any(f["rule"] == "REVIT_INTEGERVALUE" for f in area["findings"])


def _fake_pyrevit(tmp_path):
    base = tmp_path / "extensions"
    btn = base / "pyRevitTools.extension" / "pyRevit.tab" / "Modify.panel" / "edit2.stack" / "ReNumber.pushbutton"
    btn.mkdir(parents=True)
    (btn / "script.py").write_text('"""Renumber."""\nfrom pyrevit import forms\nBIC = 1\ncat = BIC.OST_Parking\ndef pick_and_renumber():\n    forms.ask_for_string()\n', encoding="utf-8")
    (btn / "bundle.yaml").write_text("title:\n  en_us: Renumber\n  pt_br: Renumerar\ntooltip:\n  en_us: ReNumber in order of selection.\n  pt_br: Renumerar elementos numerados na ordem de seleção.\n", encoding="utf-8")
    (btn / "helper.py").write_text("x = 1\n", encoding="utf-8")                                  # só script.py de botões entra
    (base / "pyRevitTools.extension" / "lib").mkdir()
    (base / "pyRevitTools.extension" / "lib" / "util.py").write_text("y = 2\n", encoding="utf-8")
    return base


def test_pyrevit_native_buttons_are_searchable_and_read_only(cfg, tmp_path):
    from revit_qa_mcp.workflow import Workflow, WorkflowError
    cfg.pyrevit_extensions = _fake_pyrevit(tmp_path)
    w = Workflow(cfg)
    try:
        sid = "pyrevit/pyRevitTools.extension/pyRevit.tab/Modify.panel/edit2.stack/ReNumber.pushbutton/script.py"
        hits = w.search_scripts("renumerar vagas", status="pyrevit")
        assert [h["id"] for h in hits] == [sid] and "Renumerar" in hits[0]["summary"]
        assert all(h["id"].startswith("pyrevit/") for h in hits)
        assert "pick_and_renumber" in w.read_script(sid)["text"]
        with pytest.raises(LibraryError):
            w.lib.write_source(sid, "x = 1\n")
        with pytest.raises(LibraryError):
            w.read_script("pyrevit/../../segredo.py")
        with pytest.raises(WorkflowError):
            w.propose_run(sid)
        p = w.propose_change(sid, edits=[{"old": "BIC = 1", "new": "BIC = 2"}], reason="adaptar")
        assert p["target"] == "drafts/pyRevit__Modify__ReNumber.py"                       # cópia com nome legível, nunca 'script.py'
    finally:
        w.close()
