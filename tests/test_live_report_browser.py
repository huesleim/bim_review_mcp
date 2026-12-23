# -*- coding: utf-8 -*-
"""Clique de verdade num navegador (Chromium via Playwright): página -> servidor local -> ponte -> rotas (Revit falso).

Pulado automaticamente se o Playwright/Chromium não estiver instalado.
"""
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from revit_qa_mcp.workflow import Workflow

from fake_routes import FakeRevit


@pytest.fixture
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:  # pragma: no cover
            pytest.skip("Chromium indisponível: {}".format(exc))
        yield b
        b.close()


def toast_text(page, contains):
    page.wait_for_function(
        "t => document.getElementById('toast').textContent.includes(t)", arg=contains, timeout=5000)
    return page.locator("#toast").text_content()


def test_click_in_demo_mode_says_nothing_changed(cfg, browser):
    cfg.live_report = True
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(out["url"] + "#arquivo")
        assert page.locator("button.show").count() > 0
        page.locator("button.show").first.click()
        assert "Demonstração" in toast_text(page, "Demonstração")
        assert errors == []
    finally:
        w.close()


def test_click_drives_the_routes_through_the_whole_chain(cfg, browser):
    fake = FakeRevit()
    cfg.bridge, cfg.live_report = fake.start(), True
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page()
        page.goto(out["url"] + "#arquivo")
        first = page.locator("article.finding", has=page.locator(".acts button.show")).first
        finding_id = first.locator(".fid").text_content()
        first.locator(".acts button.show").click()
        assert "No Revit: vista" in toast_text(page, "No Revit")
        _, path, body = fake.calls[-1]
        assert path == "/revit_qa/select" and body["view_id"] is not None
        saved = __import__("json").loads((w.store.root / "last_qa.json").read_text(encoding="utf-8"))
        expected = next(f for f in saved["findings"] if f["id"] == finding_id)
        assert body["view_id"] == expected["view_id"] and body["ids"] == expected["ids"]
    finally:
        w.close()
        fake.stop()


def test_old_tab_shows_a_clear_message_and_file_copy_has_no_live_button(cfg, browser):
    cfg.live_report = True
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page()
        page.goto(out["url"] + "#arquivo")
        w.qa_check(["rooms"])                                       # outro QA depois de aberta a página
        page.locator("button.show").first.click()
        assert "anterior" in toast_text(page, "anterior")

        static = browser.new_page()
        static.goto(Path(out["report"]).as_uri() + "#arquivo")
        assert static.locator("button.show").count() == 0 and static.locator("#markbar").is_hidden()   # arquivo: sem Revit
        assert static.locator("button.copy", has_text="Croqui").count() > 0                              # o croqui ainda abre
    finally:
        w.close()


def test_server_gone_shows_connection_message(cfg, browser):
    cfg.live_report = True
    w = Workflow(cfg)
    out = w.qa_report(open_browser=False)
    page = browser.new_page()
    page.goto(out["url"] + "#arquivo")
    w.close()                                                       # o Claude foi fechado
    page.locator("button.show").first.click()
    assert "Sem conexão" in toast_text(page, "Sem conexão")


def test_tree_groups_sheets_by_stage_and_tabs_switch(cfg, browser):
    """Layout do dashboard: cabeçalho (projeto, arquivo, endereço), etapa > prancha > erros, dados do projeto à direita."""
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(Path(out["report"]).as_uri())
        assert page.locator("#projTitle").text_content() == "Torre demo.rvt"
        assert "Rua das Flores" in page.locator("#projAddr").text_content()
        codes = page.locator(".stagehead .code").all_text_contents()
        assert codes[:2] == ["EP", "PL"]
        bad = page.locator("li.sheet", has=page.locator(".no svg")).first                 # nuvem nas pranchas com erro
        head = bad.locator("button.sheethead")
        assert head.get_attribute("aria-expanded") == "true" and bad.locator("article.finding").count() > 0
        head.click()
        assert head.get_attribute("aria-expanded") == "false" and bad.locator(".sheetbody").is_hidden()
        facts = page.locator("#facts .fact").all_text_contents()
        assert any("Tipologia" in f and "Residencial multifamiliar" in f for f in facts) and any("a definir" in f for f in facts)

        page.locator("#tabProj").click()
        assert page.locator("#viewProj").is_visible() and not page.locator("#viewCheck").is_visible()
        assert page.locator("#tasks li").count() > 0
        assert errors == []
    finally:
        w.close()


def test_door_finding_explains_and_says_whether_flipping_helps(cfg, browser):
    w = Workflow(cfg)
    try:
        out = w.qa_report(["door_clearance"], open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(Path(out["report"]).as_uri())
        item = page.locator("article.finding").first
        assert "cadeira de rodas" in item.locator(".explain").text_content()
        flips = item.locator(".fixes .flip").all_text_contents()
        assert flips[0].startswith("Virar resolve: Espelhar a maçaneta") and flips[1].startswith("Virar não resolve")
        assert page.locator("li.sheet[data-sheet='0002'] .errs").text_content() == "2 erros"
        assert page.locator("li.sheet button.sheethead[disabled]").count() > 0            # pranchas sem erro não abrem
    finally:
        w.close()


def test_project_form_shows_before_after_and_writes_only_after_the_click(cfg, browser):
    fake = FakeRevit()
    cfg.bridge, cfg.live_report = fake.start(), True
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(out["url"] + "#projeto")
        assert page.locator("#infoReview").is_hidden()
        field = page.get_by_label("Nome do empreendimento")
        assert field.input_value() == "Torre demo"
        field.fill("Torre Aurora")
        page.locator("#infoReview").click()
        review = page.locator("#reviewList").text_content()
        assert "Torre demo" in review and "Torre Aurora" in review and "Nome do empreendimento" in review
        assert not [c for c in fake.calls if c[1].endswith("/set_project_info")]       # conferir não grava
        page.locator("#infoCancel").click()
        assert page.locator("#review").is_hidden() and field.input_value() == "Torre Aurora"
        page.locator("#infoReview").click()
        page.locator("#infoSave").click()
        assert "Gravado no Revit" in toast_text(page, "Gravado")
        sent = [c for c in fake.calls if c[1].endswith("/set_project_info")]
        assert len(sent) == 1 and sent[0][2]["changes"] == [{"key": "-1001", "value": "Torre Aurora", "old": "Torre demo"}]
        assert {p["key"]: p["value"] for p in fake.snapshot["project_params"]}["-1001"] == "Torre Aurora"
        assert page.locator("#infoReview").is_hidden() and errors == []
        # campos vazios ficam recolhidos; vínculos com problema viram ponto de atenção (sem seção própria)
        assert "Campos vazios" in page.locator("#emptySum").text_content()
        points = " ".join(page.locator("#tasks li").all_text_contents())
        assert "vínculo" in points and "ANTIGO.rvt" in points
        assert page.locator("#links").count() == 0 and page.locator("#groups").count() == 0
    finally:
        w.close()
        fake.stop()


def test_nbr_finding_shows_numbered_fixes_norm_and_marks_from_the_page(cfg, browser):
    """Fluxo do pitch: achado NBR com nº igual ao do desenho + item da norma; marcar e aprovar sem sair da página."""
    fake = FakeRevit()
    cfg.bridge, cfg.live_report = fake.start(), True
    w = Workflow(cfg)
    try:
        out = w.qa_report(open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(out["url"])
        item = page.locator("article.finding", has=page.locator("ul.fixes")).first
        fid = item.locator(".fid").text_content()
        tags = item.locator(".fixes .tag").all_text_contents()
        assert tags and all(t.startswith(fid) for t in tags)
        assert item.locator(".fixes .fix").first.text_content().split(" ")[0] in ("Liberar", "Trocar", "Ampliar", "Alongar")
        assert "ABNT NBR 9050:2020, item" in item.locator("figure.norm figcaption").text_content()
        assert item.locator("figure.norm img").count() == 0                                   # nada do texto ou das figuras da ABNT

        page.locator("#markBtn").click()
        card = page.locator("#approvals article.card").first
        card.wait_for(timeout=5000)
        assert "Marcar no desenho" in card.text_content() and not [c for c in fake.calls if c[1].endswith("/mark")]
        assert page.url.startswith(out["url"])                                               # nenhuma página nova
        card.locator("button.primary", has_text="Aplicar").click()
        page.wait_for_function("() => document.querySelector('p.drawn')", timeout=10000)      # recarregou com o local marcado
        assert "prancha A-101" in page.locator("p.drawn").first.text_content()
        assert len([c for c in fake.calls if c[1].endswith("/mark")]) == 1
        assert "Marcado no Revit" in toast_text(page, "Marcado no Revit")
        assert errors == []
    finally:
        w.close()
        fake.stop()


def test_coverage_table_shows_what_could_not_be_verified(cfg, browser):
    w = Workflow(cfg)
    try:
        out = w.qa_report(["ramp_slope"], open_browser=False)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(Path(out["report"]).as_uri())
        assert page.locator("#covRows td.n").all_text_contents() == ["1", "1", "1"]
        page.locator("#covSum").click()
        assert "RP3" in page.locator("#covList").text_content() and "não medida" in page.locator("#covList").text_content()
        page.locator("button", has_text="Croqui").first.click()                       # croqui da rampa
        assert page.locator("#skSvg path").count() == 2 and errors == []
    finally:
        w.close()
