# -*- coding: utf-8 -*-
"""Checagens de QA sobre um snapshot JSON do modelo (lógica pura, testável sem Revit).

O lado Revit só EXPORTA o snapshot (somente leitura); toda a análise roda aqui.
Esquema do snapshot: docs/snapshot_schema.md
"""
import re
from collections import defaultdict
from datetime import date, datetime

from .common import norm_text, plan_for_level
from .nbr9050 import RULES
from .normcheck import run_rule
from .rules import parse_export_name

DATE_FORMATS = ("%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y")


def _f(check, severity, message, **extra):
    out = {"check": check, "severity": severity, "message": message}
    out.update(extra)
    return out


MAX_ITEMS = 200  # ocorrências listadas por achado (o resto vira só contagem)


def _items(ids, view_id=None):
    out = []
    for i in ids[:MAX_ITEMS]:
        item = {"ids": [i]}
        if view_id is not None:
            item["view_id"] = view_id
        out.append(item)
    return out


def _parse_date(text):
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime((text or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------- checks

def check_elevation_tags(snap, rules):
    """Plantas em prancha sem cota de nível, enquanto as outras têm."""
    views = [v for v in snap.get("views", []) if v.get("type") == "FloorPlan" and v.get("sheet")]
    counts = defaultdict(int)
    for t in snap.get("tags", []):
        if t.get("category") == "Spot Elevation":
            counts[t["view"]] += 1
    have = [v for v in views if counts[v["id"]] > 0]
    lack = [v for v in views if counts[v["id"]] == 0]
    if not have or not lack:
        return []
    return [
        _f("elevation_tags", "warn",
           "Planta '{}' (prancha {}) sem cota de nível; {} de {} plantas em prancha têm.".format(v["name"], v["sheet"], len(have), len(views)),
           view=v["name"], sheet=v["sheet"], ids=[], view_id=v["id"])
        for v in lack
    ]


def check_rooms(snap, rules):
    """Ambientes colocados: não delimitados, sem nome ou com número repetido. Não colocado não é achado (não está em nenhuma vista)."""
    out = []
    seen = defaultdict(list)
    for r in snap.get("rooms", []):
        if not r.get("placed", True):
            continue
        label = "Ambiente {} '{}' ({})".format(r.get("number") or "s/n", r.get("name") or "sem nome", r.get("level", "?"))
        if not r.get("enclosed", True) or not r.get("area_m2"):
            out.append(_f("rooms", "error", label + ": não delimitado (área 0).", ids=[r["id"]], level=r.get("level")))
        if not (r.get("name") or "").strip():
            out.append(_f("rooms", "warn", label + ": sem nome.", ids=[r["id"]], level=r.get("level")))
        if r.get("number"):
            seen[(r.get("level"), r["number"])].append(r["id"])
    for (level, number), ids in seen.items():
        if len(ids) > 1:
            out.append(_f("rooms", "warn", "Número de ambiente '{}' repetido {}x em {}.".format(number, len(ids), level), ids=ids, level=level,
                          items=_items(ids), count=len(ids)))
    return out


def check_tag_values(snap, rules):
    """Tags com '?' ou vazias, agrupadas por vista."""
    by_view = defaultdict(list)
    for t in snap.get("tags", []):
        text = t.get("text")
        if text is None or "?" in text or not text.strip():
            by_view[t["view"]].append(t)
    view_names = {v["id"]: v["name"] for v in snap.get("views", [])}
    out = []
    for view_id, tags in by_view.items():
        cats = sorted({t.get("category", "?") for t in tags})
        out.append(_f("tag_values", "error",
                      "Vista '{}': {} tag(s) sem valor ou com '?' ({}).".format(view_names.get(view_id, view_id), len(tags), ", ".join(cats)),
                      view=view_names.get(view_id, str(view_id)), ids=[t["id"] for t in tags][:50], view_id=view_id,
                      items=_items([t["id"] for t in tags]), count=len(tags)))
    return out


def check_revision_table(snap, rules, today=None):
    today = today or date.today()
    out = []
    revs = sorted(snap.get("revisions", []), key=lambda r: r.get("seq", 0))
    prev = None
    for r in revs:
        label = "Revisão {} (seq {})".format(r.get("number") or "por prancha", r.get("seq"))
        d = _parse_date(r.get("date"))
        if d is None:
            out.append(_f("revision_table", "error", "{}: data '{}' não reconhecida.".format(label, r.get("date")), ids=[]))
            continue
        if d > today:
            out.append(_f("revision_table", "error", "{}: data {} está no futuro.".format(label, d.isoformat()), ids=[]))
        if prev and d < prev[1]:
            out.append(_f("revision_table", "warn",
                          "{}: data {} anterior à da revisão {} ({}).".format(label, d.isoformat(), prev[0], prev[1].isoformat()), ids=[]))
        prev = (r.get("number") or "seq {}".format(r.get("seq")), d)
    # revisão corrente da prancha vs. última revisão que a lista
    latest_for = {}
    for r in revs:
        for sheet_number in r.get("sheets", []):
            latest_for[sheet_number] = (r.get("sheet_numbers") or {}).get(sheet_number) or r.get("number")
    reported = set()
    for s in snap.get("sheets", []):
        expected = latest_for.get(s["number"])
        if expected and s.get("revision") != expected and (s["number"], s.get("revision")) not in reported:
            reported.add((s["number"], s.get("revision")))
            out.append(_f("revision_table", "warn",
                          "Prancha {}: revisão corrente '{}' difere da última revisão aplicada '{}'.".format(s["number"], s.get("revision"), expected),
                          sheet=s["number"], ids=[], view_id=s.get("id")))
    return out


def check_count_mismatch(snap, rules):
    out = []
    only = [w.lower() for w in rules.get("count_mismatch", {}).get("only_names_containing", [])]
    for sc in snap.get("schedules", []):
        if only and not any(w in sc["name"].lower() for w in only):
            continue  # só compara tabelas cuja contagem é comparável com o desenho (ex.: vagas)
        total, drawn = sc.get("schedule_total"), sc.get("drawing_count")
        if total is None or drawn is None:
            if total is not None:
                out.append(_f("count_mismatch", "info", "Tabela '{}': sem contagem no desenho para comparar.".format(sc["name"])))
            continue
        if total != drawn:
            out.append(_f("count_mismatch", "error",
                          "Tabela '{}': {} na tabela vs {} no desenho (diferença {}).".format(sc["name"], total, drawn, abs(total - drawn)),
                          ids=[], view_id=sc.get("id")))
    return out


def _overlap_ratio(a, b):
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    smallest = min(area_a, area_b)
    return (ix * iy) / smallest if smallest > 0 else 0.0


def check_overlaps(snap, rules):
    """Texto sobre texto e cota sobre cota, por vista (bounding boxes 2D)."""
    cfg = rules.get("overlap", {})
    min_ratio = cfg.get("min_ratio", 0.3)
    cap = cfg.get("max_items_per_view", 400)
    view_names = {v["id"]: v["name"] for v in snap.get("views", [])}
    ignore = [w.lower() for w in cfg.get("ignore_views", [])]
    groups = defaultdict(list)
    for a in snap.get("annotations", []):
        groups[(a["view"], a["kind"])].append(a)
    out = []
    for (view_id, kind), items in groups.items():
        if any(w in str(view_names.get(view_id, "")).lower() for w in ignore):
            continue
        if len(items) > cap:
            out.append(_f("overlaps", "info", "Vista '{}': {} {} (limite {}); checagem de sobreposição pulada.".format(view_names.get(view_id, view_id), len(items), kind, cap)))
            continue
        pairs = []
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                ratio = _overlap_ratio(items[i]["bbox"], items[j]["bbox"])
                if ratio >= min_ratio:
                    pairs.append((items[i]["id"], items[j]["id"], ratio))
        if pairs:
            noun = {"text": "texto sobre texto", "dimension": "cota sobre cota"}.get(kind, kind)
            out.append(_f("overlaps", "warn",
                          "Vista '{}': {} par(es) de {} sobrepostos.".format(view_names.get(view_id, view_id), len(pairs), noun),
                          view=view_names.get(view_id, str(view_id)), ids=sorted({x for p in pairs[:25] for x in p[:2]}), view_id=view_id,
                          items=[{"ids": [a, b]} for a, b, _ in pairs[:MAX_ITEMS]], count=len(pairs)))
    return out


def check_sheet_numbers(snap, rules):
    out = []
    pattern = rules.get("sheet_number_pattern")
    seen = defaultdict(list)
    for s in snap.get("sheets", []):
        seen[s["number"]].append(s)
        if pattern and not re.fullmatch(pattern, s["number"]):
            out.append(_f("sheet_numbers", "warn", "Prancha '{}': número fora do padrão {}.".format(s["number"], pattern), sheet=s["number"], ids=[], view_id=s.get("id")))
    for number, sheets in seen.items():
        if len(sheets) > 1:
            out.append(_f("sheet_numbers", "error", "Número de prancha '{}' repetido {}x.".format(number, len(sheets)), sheet=number, ids=[], view_id=sheets[0].get("id")))
    return out


def check_export_names(snap, rules):
    out = []
    project = snap.get("project", {})
    for s in snap.get("sheets", []):
        name = s.get("export_name")
        if not name:
            continue
        findings, vals = parse_export_name(name, rules)
        for f in findings:
            f["sheet"] = s["number"]
            f["view_id"] = s["id"]
        out.extend(findings)
        if findings:
            continue
        if project.get("number") and vals.get("project") != project["number"]:
            out.append(_f("export_names", "error", "Prancha {}: projeto '{}' no nome difere de '{}' nas informações do projeto.".format(s["number"], vals.get("project"), project["number"]), sheet=s["number"], view_id=s["id"]))
        if project.get("discipline") and vals.get("discipline") != project["discipline"]:
            out.append(_f("export_names", "error", "Prancha {}: disciplina '{}' no nome difere de '{}'.".format(s["number"], vals.get("discipline"), project["discipline"]), sheet=s["number"], view_id=s["id"]))
        if project.get("stage") and vals.get("stage") != project["stage"]:
            out.append(_f("export_names", "warn", "Prancha {}: etapa '{}' no nome difere de '{}'.".format(s["number"], vals.get("stage"), project["stage"]), sheet=s["number"], view_id=s["id"]))
        if s.get("revision") and vals.get("revision") != s["revision"]:
            out.append(_f("export_names", "error", "Prancha {}: revisão '{}' no nome difere da revisão corrente '{}'.".format(s["number"], vals.get("revision"), s["revision"]), sheet=s["number"], view_id=s["id"]))
    return out


DEFAULT_WARNING_KEEP = ["sobrepo", "overlap", "duplic", "enclosed", "delimit"]


def important_warnings(snap, rules):
    """Avisos do Revit que valem atenção. O resto (linha 'ligeiramente fora do eixo' etc.) é ruído e fica de fora.

    Casa por trecho do texto, sem acento e sem maiúsculas, em português e em inglês (keep_keywords em rules)."""
    cfg = rules.get("revit_warnings", {})
    keep = [norm_text(w) for w in cfg.get("keep_keywords", DEFAULT_WARNING_KEEP)]
    drop = [norm_text(w) for w in cfg.get("drop_keywords", [])]
    return [w for w in snap.get("warnings", []) if any(k in norm_text(w.get("text")) for k in keep)
            and not any(k in norm_text(w.get("text")) for k in drop)]


def check_revit_warnings(snap, rules):
    """Avisos importantes do Revit, um achado por tipo de aviso, com cada ocorrência listada (cada uma com seus elementos)."""
    cfg = rules.get("revit_warnings", {})
    error_words = [norm_text(w) for w in cfg.get("error_keywords", DEFAULT_WARNING_KEEP)]
    groups = defaultdict(list)
    for w in important_warnings(snap, rules):
        groups[(w.get("text") or "").strip()].append(w)
    out = []
    for text, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        ids = []
        for w in items:
            ids.extend(w.get("ids") or [])
        category = "erro" if any(k in norm_text(text) for k in error_words) else "apontamento"
        out.append(_f("revit_warnings", "error" if category == "erro" else "warn", text or "(aviso sem texto)",
                      ids=ids[:400], category=category, count=len(items),
                      items=[{"ids": (w.get("ids") or [])[:20]} for w in items[:MAX_ITEMS]]))
    return out


CHECKS = {
    "elevation_tags": (check_elevation_tags, "plantas em prancha sem cota de nível enquanto as outras têm"),
    "rooms": (check_rooms, "ambientes não colocados, não delimitados, sem nome ou repetidos"),
    "tag_values": (check_tag_values, "tags sem valor ou mostrando '?'"),
    "revision_table": (check_revision_table, "datas de revisão inválidas, no futuro ou fora de ordem; revisão corrente da prancha"),
    "count_mismatch": (check_count_mismatch, "contagem da tabela vs. contagem no desenho"),
    "overlaps": (check_overlaps, "texto sobre texto e cota sobre cota"),
    "sheet_numbers": (check_sheet_numbers, "números de prancha repetidos ou fora do padrão"),
    "export_names": (check_export_names, "nomes de exportação fora do padrão ou inconsistentes com o projeto"),
    "revit_warnings": (check_revit_warnings, "avisos importantes do Revit: sobreposições, duplicados, ambientes não delimitados"),
}

# as fichas de norma entram sozinhas: ficha nova em nbr9050.RULES aparece aqui, no relatório e em list_checks
NORM_RULES = {r.key: r for r in RULES}
CHECKS.update({r.key: (r, "{} {}: {}".format(r.norm.replace("ABNT ", ""), r.item, r.limit)) for r in RULES})

# categoria de cada checagem no relatório (dá para trocar em rules["categories"])
DEFAULT_CATEGORY = {
    "elevation_tags": "apontamento", "rooms": "erro", "tag_values": "erro", "revision_table": "erro",
    "count_mismatch": "erro", "overlaps": "apontamento", "sheet_numbers": "melhoria", "export_names": "melhoria",
    "revit_warnings": "erro",
}
DEFAULT_CATEGORY.update({key: "erro" for key in NORM_RULES})


def _enrich(snap, findings):
    """Preenche level/view_id: a vista do achado define o nível; ambientes usam a planta do próprio nível."""
    views = {v["id"]: v for v in snap.get("views", [])}
    rooms = {r["id"]: r for r in snap.get("rooms", [])}
    groups = {sh["number"]: sh.get("group") for sh in snap.get("sheets", [])}
    for f in findings:
        f.setdefault("level", None)
        if f["check"] == "rooms" and f.get("ids") and f.get("view_id") is None:
            room = rooms.get(f["ids"][0])
            if room:
                f["level"] = room.get("level")
                f["view_id"] = plan_for_level(snap, room.get("level"))
        elif f.get("view_id") in views:
            f["level"] = views[f["view_id"]].get("level")
        f.setdefault("view_id", None)
        if f.get("sheet") is None and f.get("view_id") in views:
            f["sheet"] = views[f["view_id"]].get("sheet")
        f.setdefault("sheet", None)
        f["group"] = groups.get(f["sheet"])
        f.setdefault("items", [])
        f.setdefault("count", len(f["items"]) or 1)
    return findings


CATEGORY_RANK = {"erro": 0, "apontamento": 1, "melhoria": 2}
SEVERITY_RANK = {"error": 0, "warn": 1, "info": 2}


def run_checks(snap, rules, names=None, today=None, max_per_check=10):
    """Devolve achados limitados por checagem em 'findings' e TODOS em 'all_findings'.

    Os ids são a contagem 1, 2, 3... na ordem em que a lista aparece: Erros, depois Apontamentos, depois Melhoria."""
    off = rules.get("disabled_checks", [])
    only = rules.get("only_checks") or []   # foco: se preenchido, só estas rodam por padrão (útil para testar uma checagem)
    if names:
        selected = list(names)              # pedir pelo nome sempre roda
    elif only:
        selected = [n for n in only if n in CHECKS]
    else:
        selected = [n for n in CHECKS if n not in off]
    unknown = [n for n in selected if n not in CHECKS]
    if unknown:
        raise ValueError("checagens desconhecidas: {} (disponíveis: {})".format(unknown, list(CHECKS)))
    mapping = dict(DEFAULT_CATEGORY, **rules.get("categories", {}))
    summary, omitted, everything, kept, coverage = {}, {}, [], set(), []
    for position, name in enumerate(selected):
        if name in NORM_RULES:
            res, cover = run_rule(NORM_RULES[name], snap, rules)
            coverage.append(cover)
        else:
            func = CHECKS[name][0]
            res = func(snap, rules, today) if name == "revision_table" else func(snap, rules)
        res = _enrich(snap, res)
        for f in res:
            f.setdefault("category", mapping.get(name, "apontamento"))
            f["_pos"] = position
        counts = {"error": 0, "warn": 0, "info": 0}
        for f in res:
            counts[f["severity"]] += 1
        summary[name] = counts
        res.sort(key=lambda f: SEVERITY_RANK[f["severity"]])
        kept.update(id(f) for f in res[:max_per_check])
        if len(res) > max_per_check:
            omitted[name] = len(res) - max_per_check
        everything.extend(res)
    everything.sort(key=lambda f: (CATEGORY_RANK.get(f["category"], 1), SEVERITY_RANK[f["severity"]], f["_pos"]))
    for number, f in enumerate(everything, 1):
        f["id"] = str(number)
        del f["_pos"]
    return {"ran": selected, "summary": summary, "findings": [f for f in everything if id(f) in kept],
            "omitted": omitted, "all_findings": everything, "coverage": coverage}

