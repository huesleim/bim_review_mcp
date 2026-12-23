# -*- coding: utf-8 -*-
from datetime import date

import pytest

from revit_qa_mcp.config import DEFAULT_RULES
from revit_qa_mcp.checks import run_checks
from revit_qa_mcp.demo_data import clean_snapshot, demo_snapshot
from revit_qa_mcp.rules import load_rules, parse_export_name


TODAY = date(2026, 10, 26)


@pytest.fixture(scope="module")
def rules():
    return dict(load_rules(DEFAULT_RULES), disabled_checks=[], only_checks=[])  # testes cobrem todas as checagens


def test_example_name_is_valid(rules):
    findings, vals = parse_export_name(rules["export_name"]["example"], rules)
    assert findings == [] and vals["project"] == "P016" and vals["stage"] == "EP" and vals["revision"] == "R01"


@pytest.mark.parametrize("name", [
    "P016-ARQ-EP-0001",        # segmentos a menos
    "P016-ARQ-EP-001-R01",     # prancha com 3 dígitos
    "P016-ARQ-XX-0001-R01",    # etapa inválida
    "P016-arq-EP-0001-R01",    # minúsculas
    "P016-ARQ-EP-0001-R1",     # revisão curta
    "planta (A REVISAR)",
])
def test_bad_names_flagged(rules, name):
    assert parse_export_name(name, rules)[0]


def test_demo_snapshot_seeded_errors_are_found(rules):
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=50)
    s = res["summary"]
    assert s["elevation_tags"]["warn"] == 1
    assert s["rooms"]["error"] == 1 and s["rooms"]["warn"] == 2          # o ambiente não colocado deixou de ser achado
    assert s["tag_values"]["error"] == 1
    assert s["revision_table"]["error"] == 2
    assert s["count_mismatch"]["error"] == 1
    assert s["overlaps"]["warn"] == 2
    assert s["sheet_numbers"]["error"] == 1
    assert s["export_names"]["error"] == 2
    msgs = " ".join(f["message"] for f in res["findings"])
    assert "Pav 03" in msgs and "300 na tabela vs 290 no desenho" in msgs


def test_clean_snapshot_has_no_false_positives(rules):
    res = run_checks(clean_snapshot(), rules, today=TODAY)
    assert sum(sum(c.values()) for c in res["summary"].values()) == 0


def test_per_sheet_revision_numbering(rules):
    """Com numeração por prancha o Revit não dá um número por revisão (number=None): vale o número em cada prancha."""
    snap = clean_snapshot()
    snap["sheets"] = [dict(s, revision="A") for s in snap["sheets"][:2]]
    first, second = snap["sheets"][0]["number"], snap["sheets"][1]["number"]
    snap["revisions"] = [{"id": 1, "seq": 1, "number": None, "date": "2026-09-05", "description": "",
                          "sheets": [first, second], "sheet_numbers": {first: "A", second: "B"}}]
    res = run_checks(snap, rules, ["revision_table"], today=TODAY)
    msgs = [f["message"] for f in res["findings"]]
    assert len(msgs) == 1 and second in msgs[0] and "'B'" in msgs[0] and "None" not in msgs[0]


def test_rule_filters_for_real_models(rules):
    """Filtros das regras: checagens desligadas não rodam por padrão (mas rodam se pedidas), tabelas fora da lista não são
    comparadas, vistas ignoradas não geram sobreposição e ambientes não colocados não geram achado."""
    cfg = dict(rules, disabled_checks=["sheet_numbers", "export_names"])
    assert "sheet_numbers" not in run_checks(demo_snapshot(), cfg, today=TODAY)["ran"]
    assert "sheet_numbers" in run_checks(demo_snapshot(), cfg, ["sheet_numbers"], today=TODAY)["ran"]

    snap = clean_snapshot()
    snap["schedules"] = [{"id": 1, "name": "QUADRO DE ÁREA", "schedule_total": 12, "drawing_count": 23},
                         {"id": 2, "name": "Vagas de garagem", "schedule_total": 300, "drawing_count": 290},
                         {"id": 3, "name": "QUADRO PORTAS", "schedule_total": 5, "drawing_count": None}]
    cfg = dict(rules, count_mismatch={"only_names_containing": ["vaga"]})
    msgs = [f["message"] for f in run_checks(snap, cfg, ["count_mismatch"], today=TODAY)["findings"]]
    assert len(msgs) == 1 and "Vagas de garagem" in msgs[0]

    snap = clean_snapshot()
    snap["rooms"] = [{"id": i, "number": str(i), "name": "Sala {}".format(i), "area_m2": 0, "placed": False, "enclosed": False, "level": "TÉRREO"} for i in range(1, 8)]
    assert run_checks(snap, rules, ["rooms"], today=TODAY)["findings"] == []   # ambiente não colocado não é achado

    demo = demo_snapshot()
    view = next(v for v in demo["views"] if any(a["view"] == v["id"] for a in demo["annotations"]))
    cfg = dict(rules, overlap=dict(rules["overlap"], ignore_views=[view["name"].upper()]))
    assert not [f for f in run_checks(demo, cfg, ["overlaps"], today=TODAY)["findings"] if view["name"] in f["message"]]


def test_findings_are_capped(rules):
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=1)
    per_check = {}
    for f in res["findings"]:
        per_check[f["check"]] = per_check.get(f["check"], 0) + 1
    assert max(per_check.values()) == 1 and res["omitted"]


def test_unknown_check_name(rules):
    with pytest.raises(ValueError):
        run_checks(demo_snapshot(), rules, ["nope"])


def test_findings_carry_category_and_sheet(rules):
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=50)
    by = lambda check: [f for f in res["all_findings"] if f["check"] == check]
    assert {f["category"] for f in res["all_findings"]} <= {"erro", "apontamento", "melhoria"}
    assert by("tag_values")[0]["category"] == "erro" and by("tag_values")[0]["sheet"] == "0003"     # vista Pav 02 está na prancha 0003
    assert by("elevation_tags")[0]["category"] == "apontamento" and by("elevation_tags")[0]["sheet"] == "0004"
    assert by("overlaps")[0]["category"] == "apontamento" and by("overlaps")[0]["sheet"] is not None
    assert by("count_mismatch")[0]["sheet"] is None                                                   # tabela sem prancha: "Projeto inteiro"
    assert by("rooms")[0]["sheet"] == "0002"                                                          # ambiente do Pav 01 -> planta do Pav 01 -> prancha 0002
    changed = run_checks(demo_snapshot(), dict(rules, categories={"overlaps": "melhoria"}), ["overlaps"], today=TODAY)
    assert {f["category"] for f in changed["all_findings"]} == {"melhoria"}


def test_revit_warnings_keep_only_important_ones_with_each_occurrence(rules):
    """Só sobreposição, duplicado e ambiente não delimitado (PT ou EN, com ou sem acento); o resto é ruído do Revit."""
    snap = clean_snapshot()
    snap["warnings"] = [
        {"text": "Os elementos têm valores \"Marca de tipo\" duplicados.", "ids": [1, 2]},
        {"text": "Pisos realçadas se sobrepõem.", "ids": [3, 4]},
        {"text": "Pisos realçadas se sobrepõem.", "ids": [5, 6]},
        {"text": "Room is not in a properly enclosed region.", "ids": [9]},
        {"text": "A linha no croqui está ligeiramente fora da linha central e pode causar imprecisões.", "ids": [7]},
        {"text": "Highlighted walls are attached to, but miss, the highlighted targets.", "ids": [8]},
        {"text": "Os elementos têm valores \"Marca\" duplicados.", "ids": [10, 11]},
        {"text": "Uma parede e uma linha de separação de ambiente se sobrepõem.", "ids": [12, 13]},
    ]
    found = run_checks(snap, rules, ["revit_warnings"], today=TODAY)["all_findings"]
    assert sorted(f["message"] for f in found) == sorted([                    # Marca / Marca de tipo / linha de separação: fora
        "Pisos realçadas se sobrepõem.", "Room is not in a properly enclosed region."])
    floors = next(f for f in found if "Pisos" in f["message"])
    assert floors["count"] == 2 and floors["category"] == "erro" and floors["severity"] == "error"
    assert floors["items"] == [{"ids": [3, 4]}, {"ids": [5, 6]}] and floors["ids"] == [3, 4, 5, 6]
    assert run_checks(clean_snapshot(), rules, ["revit_warnings"], today=TODAY)["all_findings"] == []


def test_ids_are_a_plain_count_in_display_order(rules):
    """1, 2, 3... na ordem da lista: Erros, depois Apontamentos, depois Melhoria."""
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=50)
    allf = res["all_findings"]
    assert [f["id"] for f in allf] == [str(i) for i in range(1, len(allf) + 1)]
    ranks = [{"erro": 0, "apontamento": 1, "melhoria": 2}[f["category"]] for f in allf]
    assert ranks == sorted(ranks)


def test_grouped_findings_list_each_occurrence_and_sheet_group(rules):
    res = run_checks(demo_snapshot(), rules, today=TODAY, max_per_check=50)
    tag = next(f for f in res["all_findings"] if f["check"] == "tag_values")
    assert tag["count"] == len(tag["items"]) == 3 and all(len(i["ids"]) == 1 for i in tag["items"])
    assert tag["group"] == "03_LEGAL"                                           # prancha 0003 está em 03_LEGAL
    overlap = next(f for f in res["all_findings"] if f["check"] == "overlaps")
    assert overlap["items"] and all(len(i["ids"]) == 2 for i in overlap["items"])
    single = next(f for f in res["all_findings"] if f["check"] == "elevation_tags")
    assert single["items"] == [] and single["count"] == 1


def test_door_clearance_nbr9050_pull_and_push_sides():
    from revit_qa_mcp.nbr9050 import check
    from revit_qa_mcp.demo_data import clean_snapshot, demo_snapshot
    rules = load_rules(DEFAULT_RULES)
    found = check("door_clearance", demo_snapshot(), rules)
    assert len(found) == 1                                                        # um achado por pavimento
    f = found[0]
    assert f["level"] == "Pav 01" and f["count"] == 2 and f["view_id"] == 101       # abre a planta do Pav 01
    assert "lado de abertura 0,45 m (mín. 0,60 m)" in f["message"] and "lado oposto 0,12 m (mín. 0,30 m)" in f["message"]
    assert f["items"][0]["ids"] == [6001, 6101]                                    # porta + parede que limita o lado que falhou
    assert f["items"][1]["ids"] == [6002, 6102]                                    # o lado de abertura da P02 passou: só o obstáculo do lado oposto
    assert f["items"][0]["label"].startswith("Porta P01")
    assert check("door_clearance", clean_snapshot(), rules) == []                     # sem falso positivo; shaft ignorado
    exact = {"doors": [{"id": 1, "level": "L", "pull_clear_m": 0.60, "push_clear_m": 0.30}], "views": []}
    assert check("door_clearance", exact, rules) == []                                # no limite passa


def test_door_clearance_runs_in_qa_as_error():
    from revit_qa_mcp.checks import run_checks
    from revit_qa_mcp.demo_data import demo_snapshot
    rules = load_rules(DEFAULT_RULES)
    res = run_checks(demo_snapshot(), rules)
    door = [f for f in res["all_findings"] if f["check"] == "door_clearance"]
    assert door and door[0]["category"] == "erro" and door[0]["sheet"] == "0002"
