# -*- coding: utf-8 -*-
"""Relatório visual de QA: um único HTML autocontido (sem internet), gerado a partir do último QA.

Veredito, mapa por prancha x categoria (Erros, Apontamentos, Melhoria), achados com a alteração a fazer, onde foi
marcado no desenho e o item da norma, painel de aprovações e a aba Projeto. Dados entram como JSON escapado e a
página usa textContent (nada do modelo vira HTML).
"""
import json
from pathlib import Path

from .nbr9050 import RULES

# (chave, rótulo) de cada checagem, na ordem em que aparecem
CHECK_META = [
    ("elevation_tags", "Cotas de nível"),
    ("rooms", "Ambientes"),
    ("tag_values", "Tags com ?"),
    ("overlaps", "Sobreposições"),
    ("revision_table", "Revisões"),
    ("count_mismatch", "Contagens"),
    ("sheet_numbers", "Nº de pranchas"),
    ("export_names", "Nomes de exportação"),
    ("revit_warnings", "Avisos do Revit"),
] + [(r.key, r.label) for r in RULES]
MAX_IDS = 50
MAX_ITEMS = 200
_TEMPLATE = Path(__file__).with_name("report_template.html")


def _norm_refs():
    """Norma, item e regra em palavras próprias. O texto e as figuras da norma não são reproduzidos."""
    return {r.key: {"title": r.norm, "item": r.item, "measures": r.measures, "limit": r.limit} for r in RULES}


def build_report(data, live=None):
    """live = {'token', 'run'} só quando a página é servida por viewer.py; sem ele o botão 'Mostrar no Revit' não aparece."""
    payload = {
        "project": data.get("project") or {},
        "source": data.get("source"),
        "generated": data.get("generated"),
        "levels": data.get("levels") or [],
        "sheets": data.get("sheets") or [],
        "header": data.get("header") or {},
        "facts": data.get("facts") or [],
        "stage_labels": data.get("stage_labels") or {},
        "info": data.get("info") or {},
        "ran": data.get("ran") or [],
        "norms": _norm_refs(),
        "coverage": data.get("coverage") or [],
        "marked": data.get("marked"),
        "checks": [{"key": k, "label": label} for k, label in CHECK_META],
        "findings": [
            {
                "id": f.get("id"), "check": f.get("check"), "severity": f.get("severity"),
                "message": f.get("message"), "level": f.get("level"), "view_id": f.get("view_id"),
                "category": f.get("category") or "apontamento", "sheet": f.get("sheet"),
                "ids": (f.get("ids") or [])[:MAX_IDS], "group": f.get("group"),
                "count": f.get("count") or 1, "items": (f.get("items") or [])[:MAX_ITEMS],
                "sheets": f.get("sheets") or ([f["sheet"]] if f.get("sheet") else []), "explain": f.get("explain"),
            }
            for f in data.get("findings", [])
        ],
    }
    if live:
        payload["live"] = {"token": live["token"], "run": live["run"]}
    blob = json.dumps(payload, ensure_ascii=False)
    # evita fechar o <script> ou quebrar o parser com texto vindo do modelo
    blob = blob.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", blob)
