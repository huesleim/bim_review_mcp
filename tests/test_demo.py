# -*- coding: utf-8 -*-
"""O comando demo roda sem Revit, sem Claude e sem tocar na biblioteca; e o repositório não traz dado de fora."""
from conftest import PROJECT

from revit_qa_mcp.demo import run_demo


def test_demo_saves_a_standalone_report(tmp_path, capsys):
    target = tmp_path / "relatorio.html"
    assert run_demo(["--save", str(target)]) == 0
    html = target.read_text(encoding="utf-8")
    assert "Torre demo" in html and "6.6.2.1" in html
    out = capsys.readouterr().out
    assert "item" not in out.split("\n")[0] and "não verificado(s)" in out


def test_no_pdf_model_or_image_from_a_norm_in_the_package():
    bad = [p for p in (PROJECT / "src").rglob("*") if p.suffix.lower() in (".pdf", ".rvt", ".rfa", ".dwg", ".png")]
    assert bad == []
