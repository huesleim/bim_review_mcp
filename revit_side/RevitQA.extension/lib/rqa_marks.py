# -*- coding: utf-8 -*-
"""Desenha marcações de verificação (NBR 9050) em linha vermelha nas plantas que estão nas pranchas.

Chamado pela rota /mark depois que a PESSOA aprovou a proposta (clique na página de aprovação).
Para cada nível com ocorrência, usa as plantas desse nível que estão colocadas em prancha (aparecem pelo viewport).
Tudo vira linha de detalhe/cota/texto em vermelho dentro de UM grupo de detalhe por vista: "NBR 9050 - <vista>".
Se o grupo já existir, ele é apagado e refeito (marcações sempre do último QA). Sem nuvem e sem revisão nova.
Coordenadas chegam em metros. IronPython 2.7.
"""
import datetime
import math
import traceback

from Autodesk.Revit.DB import (
    Arc, Color, Element, ElementId, ElementTypeGroup, FilteredElementCollector, GroupType, Level, Line,
    OverrideGraphicSettings, ReferenceArray, TextNote, Transaction, Viewport, ViewPlan, ViewType, XYZ,
)
from System.Collections.Generic import List

FT = 0.3048
GROUP_PREFIX = u"ANÁLISE NBR9050 - "
OLD_PREFIXES = (GROUP_PREFIX, u"NBR 9050 - ")  # grupos de execuções anteriores (inclui o nome antigo)


def _xyz(p, z):
    return XYZ(p[0] / FT, p[1] / FT, z)


def _red():
    ogs = OverrideGraphicSettings()
    ogs.SetProjectionLineColor(Color(255, 0, 0))
    ogs.SetProjectionLineWeight(6)
    return ogs


def _eid(el_id):
    return int(getattr(el_id, "Value", None) or el_id.IntegerValue)


def _sheet_views(doc, level):
    """Plantas do nível que estão em prancha: [(vista, prancha)]."""
    out = []
    for vp in FilteredElementCollector(doc).OfClass(Viewport).ToElements():
        view = doc.GetElement(vp.ViewId)
        if (isinstance(view, ViewPlan) and view.ViewType == ViewType.FloorPlan and view.GenLevel is not None
                and view.GenLevel.Id == level.Id):
            out.append((view, doc.GetElement(vp.SheetId)))
    return out


def _drop_old_groups(doc):
    """Apaga os grupos de marcação anteriores (o tipo leva junto as instâncias): vale só o último QA."""
    for gt in FilteredElementCollector(doc).OfClass(GroupType).ToElements():
        if Element.Name.__get__(gt).startswith(OLD_PREFIXES):  # ElementType.Name dá AttributeError no IronPython
            doc.Delete(gt.Id)


def _lines(doc, view, pts, z, closed):
    xs = [_xyz(p, z) for p in pts]
    n = len(xs) if closed else len(xs) - 1
    return [doc.Create.NewDetailCurve(view, Line.CreateBound(xs[i], xs[(i + 1) % len(xs)])) for i in range(n)]


def _draw(doc, view, mark, z):
    kind = mark.get("kind")
    made = []
    if kind == "cloud":  # sem nuvem de revisão: contorno em linha vermelha
        made.extend(_lines(doc, view, mark["pts"], z, True))
    elif kind == "circle":
        c, r = _xyz(mark["c"], z), mark["r"] / FT
        for a0, a1 in ((0.0, math.pi), (math.pi, 2 * math.pi)):
            made.append(doc.Create.NewDetailCurve(view, Arc.Create(c, r, a0, a1, XYZ.BasisX, XYZ.BasisY)))
    elif kind == "dim":
        a, b = _xyz(mark["a"], z), _xyz(mark["b"], z)
        side = XYZ(mark["offset"][0], mark["offset"][1], 0)
        tick = side.Multiply(0.12 / FT)
        ticks = [doc.Create.NewDetailCurve(view, Line.CreateBound(p.Subtract(tick), p.Add(tick))) for p in (a, b)]
        refs = ReferenceArray()
        for m in ticks:
            refs.Append(m.GeometryCurve.Reference)
        shift = side.Multiply(0.06 / FT)
        made.extend(ticks)
        made.append(doc.Create.NewDimension(view, Line.CreateBound(a.Add(shift), b.Add(shift)), refs))
    elif kind == "text":
        type_id = doc.GetDefaultElementTypeId(ElementTypeGroup.TextNoteType)
        made.append(TextNote.Create(doc, view.Id, _xyz(mark["p"], z), mark["text"][:250], type_id))
    return made


def apply_marks(doc, marks):
    """marks = [{"level", "kind": cloud|circle|dim|text, ...}]. Tudo ou nada (uma transação)."""
    report = {"ok": False, "views": [], "created": 0, "skipped": [], "errors": [], "module": __file__}
    levels = {l.Name: l for l in FilteredElementCollector(doc).OfClass(Level).ToElements()}
    by_level = {}
    for mark in marks or []:
        by_level.setdefault(mark.get("level"), []).append(mark)
    t = Transaction(doc, "revit-qa-mcp: marcar NBR 9050 nas pranchas")
    t.Start()
    try:
        ogs = _red()
        _drop_old_groups(doc)
        stamp = GROUP_PREFIX + datetime.datetime.now().strftime("%d-%m-%Y %Hh%M")  # ':' não é aceito em nome no Revit
        used = 0
        for name, items in sorted(by_level.items()):
            level = levels.get(name)
            if level is None:
                report["skipped"].append("nível '{}' não existe".format(name))
                continue
            targets = _sheet_views(doc, level)
            if not targets:
                report["skipped"].append("nível '{}' sem planta colocada em prancha".format(name))
                continue
            for view, sheet in targets:
                ids = List[ElementId]()
                for mark in items:
                    try:
                        for el in _draw(doc, view, mark, level.Elevation):
                            view.SetElementOverrides(el.Id, ogs)
                            ids.Add(el.Id)
                    except Exception:
                        report["errors"].append("{}: {}".format(mark.get("kind"), traceback.format_exc()))
                if ids.Count == 0:
                    continue
                group = doc.Create.NewGroup(ids)
                used += 1
                group_name = stamp if used == 1 else u"{} ({})".format(stamp, used)  # nome de grupo é único no modelo
                Element.Name.__set__(group.GroupType, group_name)
                report["created"] += ids.Count
                report["views"].append({"id": _eid(view.Id), "name": view.Name, "level": name, "group": group_name,
                                        "sheet": "{} - {}".format(sheet.SheetNumber, sheet.Name) if sheet else None})
        t.Commit()
        report["ok"] = True
    except Exception:
        t.RollBack()
        report["errors"].append(traceback.format_exc())
    return report
