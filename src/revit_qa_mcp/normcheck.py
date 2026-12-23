# -*- coding: utf-8 -*-
"""Motor de regras: cada exigência de norma é uma ficha (Rule) com o mesmo formato.

A ficha diz a norma, o item, o que mede e o limite, e tem uma função measure(snap, rules) que devolve um Result por
elemento conferido. O motor não conhece nenhuma regra: norma nova = ficha nova, sem mexer aqui.

Cada elemento termina em um de três estados:
  - PASS        atende;
  - FAIL        não atende (vira achado do relatório);
  - UNVERIFIED  não deu para verificar: falta um dado no modelo. Nunca conta como aprovado.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from .common import plan_for_level

PASS, FAIL, UNVERIFIED = "pass", "fail", "unverified"
MAX_ITEMS = 200


@dataclass(frozen=True)
class Rule:
    key: str            # nome da checagem (qa_check, only_checks, categories)
    norm: str           # "ABNT NBR 9050:2020"
    item: str           # "6.11.2.4"
    label: str          # rótulo curto no relatório
    measures: str       # o que é medido
    limit: str          # limite exigido, em palavras próprias
    explain: str        # por que importa, para quem lê o relatório
    headline: str       # começo da mensagem do achado
    measure: Callable   # (snap, rules) -> [Result]


@dataclass
class Result:
    status: str
    subject: str                    # "Porta P01"
    level: str = None
    ids: list = field(default_factory=list)
    label: str = ""                 # FAIL: medida encontrada x mínimo
    fix: str = ""                   # FAIL: o que alterar
    reason: str = ""                # UNVERIFIED: que dado faltou
    sketch: dict = None
    geom: dict = None
    extra: dict = field(default_factory=dict)


def _sheets_for_level(snap, level):
    """Pranchas com planta daquele nível (o mesmo achado aparece em cada prancha que mostra o pavimento)."""
    out = []
    for v in snap.get("views", []):
        if v.get("type") == "FloorPlan" and v.get("level") == level and v.get("sheet") and v["sheet"] not in out:
            out.append(v["sheet"])
    return out


def _findings(rule, snap, failed):
    """Um achado por pavimento, com uma ocorrência por elemento reprovado."""
    by_level = defaultdict(list)
    for r in failed:
        by_level[r.level].append(r)
    out = []
    for level, rows in sorted(by_level.items(), key=lambda kv: str(kv[0])):
        view_id, sheets = plan_for_level(snap, level), _sheets_for_level(snap, level)
        more = " e mais {}.".format(len(rows) - 3) if len(rows) > 3 else "."
        items = [dict({"ids": r.ids, "view_id": view_id, "label": r.label, "sketch": r.sketch, "geom": r.geom,
                       "subject": r.subject, "fix": r.fix}, **r.extra) for r in rows[:MAX_ITEMS]]
        out.append({
            "check": rule.key, "severity": "error",
            "message": "{} {} em {}. {}{}".format(rule.headline, len(rows), level or "nível ?", "; ".join(r.label for r in rows[:3]), more),
            "ids": [i for r in rows for i in r.ids[:1]], "level": level, "view_id": view_id, "count": len(rows),
            "sheet": sheets[0] if sheets else None, "sheets": sheets, "explain": rule.explain, "items": items,
        })
    return out


def run_rule(rule, snap, rules):
    """Devolve (achados, cobertura). A cobertura conta os três estados e lista o que não deu para verificar."""
    results = rule.measure(snap, rules)
    groups = {s: [r for r in results if r.status == s] for s in (PASS, FAIL, UNVERIFIED)}
    coverage = {
        "check": rule.key, "norm": rule.norm, "item": rule.item, "label": rule.label, "limit": rule.limit,
        PASS: len(groups[PASS]), FAIL: len(groups[FAIL]), UNVERIFIED: len(groups[UNVERIFIED]),
        "unverified_items": [{"subject": r.subject, "level": r.level, "reason": r.reason, "ids": r.ids}
                             for r in groups[UNVERIFIED][:MAX_ITEMS]],
    }
    return _findings(rule, snap, groups[FAIL]), coverage
