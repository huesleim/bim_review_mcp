# -*- coding: utf-8 -*-
"""Cabeçalho, dados do projeto e pontos de atenção do relatório. Tudo vem do snapshot do modelo; nenhuma pasta é lida."""
import re

from .checks import important_warnings
from .common import norm_text

STAGE_TOKEN = re.compile(r"(?<![A-Z])(EV|EP|AP|PL|EX)(?![A-Z])")


def sheet_stage(group, rules):
    """Etapa da prancha pela pasta do navegador do Revit: '02_ESTUDO' -> 'EP'; None se o nome não indica etapa."""
    if not group:
        return None
    key = norm_text(group).upper()
    m = STAGE_TOKEN.search(key.replace("_", " "))
    if m:
        return m.group(1)
    mapping = rules.get("sheet_stages") or {}
    for word in sorted(mapping, key=len, reverse=True):   # 'ANTEPROJETO' antes de 'PROJETO'
        if norm_text(word).upper() in key:
            return mapping[word]
    return None


def _param(values, wanted):
    """Primeiro valor não vazio cujo nome contém um dos trechos (sem acento)."""
    names = {norm_text(k): v for k, v in (values or {}).items() if v not in (None, "")}
    for w in wanted:
        for name, value in names.items():
            if norm_text(w) in name:
                return value
    return None


def _values(snap):
    out = dict(snap.get("project_values") or {})
    for p in snap.get("project_params") or []:
        if p.get("value") and p.get("name") not in out:
            out[p["name"]] = p["value"]
    return out


def project_header(snap):
    values = _values(snap)
    path = (snap.get("model_file") or {}).get("path") or ""
    project = snap.get("project") or {}
    return {
        "project": _param(values, ["nome do empreendimento", "nome do projeto"]),
        "file": re.split(r"[\\/]", path)[-1] if path else (project.get("title") or "") + ".rvt",
        "address": _param(values, ["endereco do empreendimento", "endereco do projeto", "endereco"]),
        "code": _param(values, ["codigo do projeto", "codigo"]),
        "number": project.get("number") or _param(values, ["numero do projeto"]),
    }


def project_facts(snap, rules):
    """[{key, label, value, source}]; sem dado, value = None e o relatório mostra 'a definir'."""
    values, counts, out = _values(snap), snap.get("counts") or {}, []
    for spec in rules.get("project_facts") or []:
        value = _param(values, spec.get("params") or [])
        source = "Informações do projeto" if value else None
        if value is None and spec.get("count") and counts.get(spec["count"]):
            value, source = str(counts[spec["count"]]), "contagem no modelo"
        out.append({"key": spec["key"], "label": spec["label"], "value": value, "source": source})
    return out


def link_problems(snap):
    """Vínculos não encontrados, descarregados ou sem nenhuma instância no modelo."""
    out = []
    for link in snap.get("links") or []:
        if "NotFound" in (link.get("status") or ""):
            text = "arquivo não encontrado"
        elif not link.get("loaded", True):
            text = "descarregado"
        elif link.get("instances") == 0:
            text = "sem referência: nenhuma instância no modelo"
        else:
            continue
        out.append("{} ({})".format(link.get("name"), text))
    return sorted(out, key=str.lower)


def useful_params(params, rules):
    """Campos editáveis das Informações do Projeto, na ordem de rules.project_info_fields. Sem a regra, passa tudo."""
    wanted = [norm_text(w) for w in rules.get("project_info_fields", [])]
    if not wanted:
        return params
    ranked = []
    for p in params:
        name = norm_text(p.get("name"))
        rank = next((i for i, w in enumerate(wanted) if w in name), None)
        if rank is not None:
            ranked.append((rank, name, p))
    return [p for _, _, p in sorted(ranked, key=lambda r: r[:2])]


def attention_points(snap, rules):
    points = []
    warnings = len(important_warnings(snap, rules))
    if warnings:
        points.append({"title": "Revisar {} aviso(s) importantes do Revit".format(warnings), "level": "apontamento",
                       "why": "Sobreposições, duplicados e ambientes não delimitados entram como Erros no relatório."})
    broken = link_problems(snap)
    if broken:
        points.append({"title": "Conferir {} vínculo(s)".format(len(broken)), "level": "apontamento", "why": "; ".join(broken[:3])})
    return points


def build_project_info(snap, rules):
    return {"model": {"title": (snap.get("project") or {}).get("title"), "file": snap.get("model_file"),
                      "params": useful_params(snap.get("project_params") or [], rules)},
            "points": attention_points(snap, rules)}
