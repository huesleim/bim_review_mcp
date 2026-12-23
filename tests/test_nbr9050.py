# -*- coding: utf-8 -*-
"""NBR 9050 na base: maçaneta 0,60/0,30, vão 0,80 e giro Ø 1,50, rampa por desnível, os três estados e as marcações para a planta."""
import re

import pytest

from revit_qa_mcp.config import DEFAULT_RULES
from revit_qa_mcp.checks import run_checks
from revit_qa_mcp.demo_data import clean_snapshot, demo_snapshot
from revit_qa_mcp.nbr9050 import RULE_BY_KEY, check, max_inscribed_circle, plan_marks, ramp_limit
from revit_qa_mcp.rules import load_rules



@pytest.fixture(scope="module")
def rules():
    return dict(load_rules(DEFAULT_RULES), only_checks=[])


def test_inscribed_circle_rectangle_L_and_hole():
    assert max_inscribed_circle([[[0, 0], [3.5, 0], [3.5, 4], [0, 4]]])[2] == pytest.approx(1.75, abs=0.01)
    assert max_inscribed_circle([[[0, 0], [1.3, 0], [1.3, 2.4], [0, 2.4]]])[2] == pytest.approx(0.65, abs=0.01)
    with_pillar = [[[0, 0], [4, 0], [4, 4], [0, 4]], [[1.5, 1.5], [2.5, 1.5], [2.5, 2.5], [1.5, 2.5]]]   # pilar no meio
    assert max_inscribed_circle(with_pillar)[2] < 1.0                                                  # o furo conta


def test_turning_circle_flags_small_rooms_and_ignores_shafts(rules):
    snap = demo_snapshot()
    found = check("turning_circle", snap, rules)
    assert len(found) == 1 and found[0]["count"] == 2 and found[0]["view_id"] == 101
    wc = found[0]["items"][0]
    assert "WC PCD" in wc["label"] and "Ø 1,30 m (mín. Ø 1,50 m)" in wc["label"]
    assert wc["sketch"]["type"] == "room" and wc["sketch"]["fit"] == pytest.approx(0.65, abs=0.01)
    snap["rooms"][1]["name"] = "SHAFT"
    assert check("turning_circle", snap, rules)[0]["count"] == 1
    assert check("turning_circle", clean_snapshot(), rules) == []


def test_door_width_with_the_20mm_tolerance(rules):
    snap = {"views": [], "doors": [
        {"id": 1, "level": "L", "mark": "A", "type": "x", "width_m": 0.70},
        {"id": 2, "level": "L", "mark": "B", "type": "x", "width_m": 0.78},     # 0,80 - 20 mm: passa
        {"id": 3, "level": "L", "mark": "C", "type": "Porta shaft", "width_m": 0.60}]}
    found = check("door_width", snap, rules)
    assert len(found) == 1 and [i["ids"] for i in found[0]["items"]] == [[1]]
    assert "vão 0,70 m (mín. 0,80 m)" in found[0]["items"][0]["label"]


def test_every_rule_runs_in_the_qa_as_errors(rules):
    res = run_checks(demo_snapshot(), rules)
    nbr = {f["check"] for f in res["all_findings"] if f["check"] in RULE_BY_KEY}
    assert nbr == set(RULE_BY_KEY)
    assert all(f["category"] == "erro" for f in res["all_findings"] if f["check"] in nbr)


def test_plan_marks_one_set_per_problem(rules):
    res = run_checks(demo_snapshot(), rules)
    marks = plan_marks(res["all_findings"])
    by = lambda kind: [m for m in marks if m["kind"] == kind]
    assert {m["level"] for m in marks} == {"Pav 01"}
    assert len(by("circle")) == 2 and by("circle")[0]["r"] == 0.75                 # o círculo exigido, para ver que não cabe
    dims = by("dim")
    assert len(dims) == 2                                                           # um por lado reprovado (P01 abertura, P02 oposto)
    p01 = dims[0]
    assert p01["a"] == pytest.approx([2.4, 3.175]) and p01["b"] == pytest.approx([2.85, 3.175])   # 0,45 m a partir do batente
    assert len(by("cloud")) == 5 and all(len(m["pts"]) == 4 for m in by("cloud"))
    assert all(re.fullmatch(r"\d+(\.\d+)?", m["text"]) for m in by("text"))         # só o nº do achado/ocorrência
    assert plan_marks(run_checks(clean_snapshot(), rules)["all_findings"]) == []


# ------------------------------------------------------------ rampas (6.6.2.1)
@pytest.mark.parametrize("rise, ratio", [(0.10, 12), (0.80, 12), (0.81, 16), (1.00, 16), (1.01, 20), (1.50, 20), (1.51, None)])
def test_ramp_limit_depends_on_the_rise(rise, ratio):
    assert ramp_limit(rise) == ratio


@pytest.mark.parametrize("rise, length, ok", [
    (0.80, 9.60, True),       # 1:12 exato (8,33%)
    (0.80, 9.50, False),
    (0.90, 11.00, False),     # 8,18% serviria até 0,80 m; com 0,90 m o limite é 6,25%
    (0.90, 14.40, True),      # 1:16 exato
    (1.50, 30.00, True),      # 1:20 exato
    (1.50, 28.00, False),
    (1.80, 36.00, False),     # 5%, mas o desnível pede patamar
    (1.80, 40.00, True),      # 4,5%: abaixo de 5% é piso, não rampa
])
def test_ramp_slope(rules, rise, length, ok):
    snap = {"views": [], "ramps": [{"id": 1, "mark": "R", "level": "L", "rise_m": rise, "length_m": length}]}
    assert (check("ramp_slope", snap, rules) == []) is ok


def test_ramp_message_says_what_to_do(rules):
    item = check("ramp_slope", demo_snapshot(), rules)[0]["items"][0]
    assert item["label"] == "Rampa RP2: 8,18% para vencer 0,90 m (máx. 6,25%)"
    assert item["fix"] == "Alongar o segmento para pelo menos 14,40 m (hoje 11,00 m)"
    tall = {"views": [], "ramps": [{"id": 1, "level": "L", "rise_m": 1.8, "length_m": 36.0}]}
    assert "patamar" in check("ramp_slope", tall, rules)[0]["items"][0]["fix"]


# ------------------------------------------------------------ três estados
def coverage(snap, rules):
    return {c["check"]: c for c in run_checks(snap, rules, list(RULE_BY_KEY))["coverage"]}


def test_missing_data_is_unverified_never_approved(rules):
    snap = {"views": [], "doors": [{"id": 1, "level": "L", "type": "x"}],
            "rooms": [{"id": 2, "number": "1", "name": "Sala", "level": "L"}],
            "ramps": [{"id": 3, "level": "L", "rise_m": None, "length_m": None}]}
    for key, c in coverage(snap, rules).items():
        assert (c["pass"], c["fail"], c["unverified"]) == (0, 0, 1), key
        assert c["unverified_items"][0]["reason"]


def test_open_space_beside_the_door_is_a_pass_not_missing_data(rules):
    snap = {"views": [], "doors": [{"id": 1, "level": "L", "type": "x", "width_m": 0.9, "pull_clear_m": None, "push_clear_m": None}]}
    assert coverage(snap, rules)["door_clearance"]["pass"] == 1


def test_a_failed_side_counts_as_fail_even_if_the_other_was_not_measured(rules):
    snap = {"views": [], "doors": [{"id": 1, "level": "L", "type": "x", "pull_clear_m": 0.1}]}
    assert coverage(snap, rules)["door_clearance"]["fail"] == 1


def test_demo_coverage_adds_up(rules):
    snap = demo_snapshot()
    c = coverage(snap, rules)
    assert [c["ramp_slope"][k] for k in ("pass", "fail", "unverified")] == [1, 1, 1]
    assert sum(c["door_width"][k] for k in ("pass", "fail", "unverified")) == len(snap["doors"]) - 1     # o shaft fica fora
    assert all(x["fail"] == 0 for x in coverage(clean_snapshot(), rules).values())


def test_a_new_rule_needs_no_engine_change():
    from revit_qa_mcp.normcheck import FAIL, PASS, Result, Rule, run_rule
    rule = Rule(key="x", norm="NORMA", item="1", label="x", measures="altura", limit="2,00 m", explain="porque sim", headline="Baixos:",
                measure=lambda snap, rules: [Result(PASS if h >= 2 else FAIL, subject=str(h), level="L", ids=[i], label="baixo") for i, h in enumerate(snap["h"])])
    findings, cover = run_rule(rule, {"h": [1.9, 2.0, 2.5]}, {})
    assert findings[0]["count"] == 1 and (cover["pass"], cover["fail"]) == (2, 1)
