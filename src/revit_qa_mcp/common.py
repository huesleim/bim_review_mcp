# -*- coding: utf-8 -*-
"""Funções pequenas usadas por vários módulos."""
import unicodedata


def norm_text(text):
    """Minúsculas e sem acento: 'Sobrepõem' -> 'sobrepoem'. Serve para comparar textos do Revit em pt/en."""
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


def plan_for_level(snap, level):
    """Primeira planta (FloorPlan) daquele nível no snapshot: é a vista que o Revit abre para mostrar um achado."""
    for v in snap.get("views", []):
        if v.get("type") == "FloorPlan" and v.get("level") == level:
            return v["id"]
    return None
