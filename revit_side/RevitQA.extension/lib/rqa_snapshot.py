# -*- coding: utf-8 -*-
"""Coleta um snapshot SOMENTE LEITURA do modelo, para o servidor revit-qa-mcp analisar.

ATENÇÃO: só parte deste arquivo rodou em Revit real (ver docs/snapshot_schema.md). As coletas novas (categoria da prancha, informações do projeto, vínculos) não.
IronPython 2.7: sem f-strings. Esquema do resultado: docs/snapshot_schema.md
"""
import re

from Autodesk.Revit.DB import (
    BuiltInCategory,
    BuiltInParameter,
    Dimension,
    ElementId,
    FilteredElementCollector,
    IndependentTag,
    Level,
    Revision,
    SpotDimension,
    TextNote,
    ViewSchedule,
    ViewSheet,
)

try:
    from Autodesk.Revit.DB import RoomTag
except ImportError:  # pragma: no cover
    RoomTag = None

try:
    from Autodesk.Revit.DB import RevitLinkInstance, RevitLinkType
except ImportError:  # pragma: no cover
    RevitLinkInstance = RevitLinkType = None

try:
    from Autodesk.Revit.DB import CADLinkType, ImportInstance
except ImportError:  # pragma: no cover
    CADLinkType = ImportInstance = None

try:
    from Autodesk.Revit.DB import BrowserOrganization, StorageType
except ImportError:  # pragma: no cover
    BrowserOrganization = StorageType = None

# Se o navegador de projeto das pranchas não puder ser lido, agrupe por este parâmetro de prancha (nome exato), ex.: "Pasta".
SHEET_GROUP_PARAMETER = None

FT2_TO_M2 = 0.09290304
FT_TO_M = 0.3048

# NBR 9050 6.11.2.2 (portas): espaço livre ao lado da maçaneta, medido ao longo da parede a partir do batente.
# Os sentidos dependem da família da porta: CONFIRA no modelo de teste com uma porta conhecida e troque o sinal se preciso.
DOOR_LATCH_SIGN = 1        # +1: maçaneta do lado de HandOrientation; -1: do lado oposto
DOOR_SWING_SIGN = -1       # +1: a folha abre para o lado de FacingOrientation; -1: para o lado oposto
DOOR_RAY_HEIGHT_M = 1.0    # altura do raio acima do nível (passa por cima de rodapé, abaixo de janelas altas)
DOOR_RAY_OFFSET_M = 0.10   # distância da face da parede onde o raio corre
DOOR_RAY_MAX_M = 1.5       # além disso o lado é considerado livre
DOOR_OBSTACLES = ("OST_Walls", "OST_Columns", "OST_StructuralColumns", "OST_Casework")
MAX_ANNOTATIONS_PER_VIEW = 800
MAX_WARNINGS = 3000

# AJUSTE ao padrão de nome do seu script de exportação: o snapshot mostra
# o nome que o script geraria, para conferir ANTES de exportar.
NAMING_PARTS = [
    ("project", "Número do projeto", "", ""),
    ("project", "Disciplina (Sigla)", "-", ""),
    ("project", "Etapa", "-", ""),
    ("sheet", BuiltInParameter.SHEET_NUMBER, "-", ""),
    ("sheet", BuiltInParameter.SHEET_CURRENT_REVISION, "-", ""),
]


def eid(element_or_id):
    i = getattr(element_or_id, "Id", element_or_id)
    try:
        return int(i.Value)
    except AttributeError:
        return int(getattr(i, "IntegerValue"))


def _text(param):
    if param is None:
        return None
    return param.AsString() or param.AsValueString()


def _project_value(doc, key):
    return _text(doc.ProjectInformation.LookupParameter(key))


def build_export_name(doc, sheet):
    pieces = []
    for source, key, prefix, suffix in NAMING_PARTS:
        if source == "project":
            param = doc.ProjectInformation.LookupParameter(key)
        else:
            param = sheet.get_Parameter(key)
        value = _text(param)
        if value:
            pieces.append((prefix if pieces else "") + value + suffix)
    return re.sub(r'[\\/:*?"<>|]', "_", "".join(pieces))


def _bbox(element, view):
    box = element.get_BoundingBox(view)
    if box is None:
        return None
    return [box.Min.X, box.Min.Y, box.Max.X, box.Max.Y]


def _tag_text(tag):
    try:
        return tag.TagText
    except Exception:
        return None


def _folder_name(info):
    """Nome da pasta de um item do navegador de projeto. A API muda entre versões: tenta os nomes conhecidos."""
    for attr in ("GetName", "GetFolderName", "Name", "FolderName"):
        try:
            value = getattr(info, attr)
            value = value() if callable(value) else value
            if value and "Autodesk" not in str(value):
                return str(value)
        except Exception:
            continue
    return None


def _sheet_group_reader(doc, notes):
    """Devolve read(sheet) -> categoria da prancha (pasta do navegador de projeto), ou None. Nunca derruba o snapshot."""
    org = None
    if BrowserOrganization is not None:
        try:
            org = BrowserOrganization.GetCurrentBrowserOrganizationForSheets(doc)
        except Exception as exc:
            notes.append("navegador de pranchas ilegível: {}".format(exc))

    def read(sheet):
        if org is not None:
            try:
                names = [n for n in (_folder_name(i) for i in org.GetFolderItems(sheet.Id)) if n]
                if names:
                    return " / ".join(names)
            except Exception:
                pass
        if SHEET_GROUP_PARAMETER:
            try:
                return _text(sheet.LookupParameter(SHEET_GROUP_PARAMETER)) or None
            except Exception:
                return None
        return None
    return read


def collect(doc):
    snap = {"schema": 1, "mock": False}
    notes = snap["collect_notes"] = []

    snap["project"] = {
        "number": _project_value(doc, "Número do projeto"),
        "discipline": _project_value(doc, "Disciplina (Sigla)"),
        "stage": _project_value(doc, "Etapa"),
        "title": doc.Title,
    }
    snap["levels"] = [
        {"name": l.Name, "elevation_m": round(l.Elevation * FT_TO_M, 3)}
        for l in FilteredElementCollector(doc).OfClass(Level).ToElements()
    ]

    # revisões
    revisions = {}
    for rev_id in Revision.GetAllRevisionIds(doc):
        rev = doc.GetElement(rev_id)
        try:
            rev_number = rev.RevisionNumber
        except Exception:  # numeração por prancha: o Revit não dá um número único, ele vem de cada prancha
            rev_number = None
        revisions[eid(rev)] = {
            "id": eid(rev), "seq": rev.SequenceNumber, "number": rev_number,
            "date": rev.RevisionDate, "description": rev.Description, "sheets": [], "sheet_numbers": {},
        }

    sheets, views, tags, annotations = [], [], [], []
    read_group = _sheet_group_reader(doc, notes)
    for sheet in FilteredElementCollector(doc).OfClass(ViewSheet).ToElements():
        if sheet.IsPlaceholder:
            continue
        number = sheet.SheetNumber
        for rev_id in sheet.GetAllRevisionIds():
            if eid(rev_id) in revisions:
                revisions[eid(rev_id)]["sheets"].append(number)
                try:
                    revisions[eid(rev_id)]["sheet_numbers"][number] = sheet.GetRevisionNumberOnSheet(rev_id)
                except Exception:
                    pass
        sheets.append({
            "id": eid(sheet), "number": number, "name": sheet.Name,
            "revision": _text(sheet.get_Parameter(BuiltInParameter.SHEET_CURRENT_REVISION)) or "",
            "export_name": build_export_name(doc, sheet),
            "group": read_group(sheet),
        })
        for view_id in sheet.GetAllPlacedViews():
            view = doc.GetElement(view_id)
            if view is None:
                continue
            level = getattr(view, "GenLevel", None)
            views.append({
                "id": eid(view), "name": view.Name, "type": str(view.ViewType),
                "level": level.Name if level is not None else None, "sheet": number,
            })
            _collect_view_items(doc, view, tags, annotations)

    snap["sheets"], snap["views"], snap["tags"], snap["annotations"] = sheets, views, tags, annotations
    snap["revisions"] = list(revisions.values())
    snap["rooms"] = _collect_rooms(doc)
    snap["schedules"] = _collect_schedules(doc)
    snap["warnings"] = _collect_warnings(doc)
    snap["links"] = _collect_links(doc)
    snap["project_params"] = _collect_project_params(doc)
    snap["project_values"] = _collect_project_values(doc)
    snap["counts"] = _collect_counts(doc)
    snap["model_file"] = _model_file(doc)
    snap["doors"] = _collect_doors(doc, notes)
    snap["ramps"] = _collect_ramps(doc, notes)
    if sheets and not any(sh["group"] for sh in sheets):
        notes.append("nenhuma prancha veio com categoria (pasta do navegador); defina SHEET_GROUP_PARAMETER em rqa_snapshot.py")
    return snap


def _collect_warnings(doc):
    """Avisos do próprio Revit (Revisar avisos). Falha aqui nunca derruba o snapshot."""
    out = []
    try:
        for warning in doc.GetWarnings():
            out.append({"text": warning.GetDescriptionText(), "ids": [eid(i) for i in warning.GetFailingElements()][:20]})
            if len(out) >= MAX_WARNINGS:
                break
    except Exception:
        return []
    return out


def _instance_counts(doc, cls):
    counts = {}
    if cls is None:
        return counts
    try:
        for inst in FilteredElementCollector(doc).OfClass(cls).ToElements():
            key = eid(inst.GetTypeId())
            counts[key] = counts.get(key, 0) + 1
    except Exception:
        pass
    return counts


def _link_status(link, doc, cad=False):
    try:
        if cad:
            from Autodesk.Revit.DB import ExternalFileUtils
            return str(ExternalFileUtils.GetExternalFileReference(doc, link.Id).GetLinkedFileStatus())
        return str(link.GetLinkedFileStatus())
    except Exception:
        return None


def _collect_links(doc):
    """Vínculos Revit e DWG: carregado?, arquivo achado? e quantas instâncias existem (0 = sem referência no modelo)."""
    out = []
    try:
        if RevitLinkType is not None:
            counts = _instance_counts(doc, RevitLinkInstance)
            for link in FilteredElementCollector(doc).OfClass(RevitLinkType).ToElements():
                out.append({"name": link.Name, "kind": "revit", "loaded": bool(RevitLinkType.IsLoaded(doc, link.Id)),
                            "status": _link_status(link, doc), "instances": counts.get(eid(link), 0)})
    except Exception:
        pass
    try:
        if CADLinkType is not None:
            counts = _instance_counts(doc, ImportInstance)
            for link in FilteredElementCollector(doc).OfClass(CADLinkType).ToElements():
                try:
                    if not link.IsExternalFileReference():
                        continue  # DWG importado (não vinculado) não tem arquivo para perder
                except Exception:
                    pass
                status = _link_status(link, doc, cad=True)
                out.append({"name": link.Name, "kind": "cad", "loaded": status is None or "Loaded" in status and "Unloaded" not in status,
                            "status": status, "instances": counts.get(eid(link), 0)})
    except Exception:
        pass
    return out


def _collect_project_params(doc):
    """Campos de texto das Informações do Projeto (nome, número, cliente, endereço, parâmetros próprios...)."""
    out = []
    try:
        for param in doc.ProjectInformation.Parameters:
            try:
                if StorageType is not None and param.StorageType != StorageType.String:
                    continue
                out.append({"key": str(eid(param.Id)), "name": param.Definition.Name,
                            "value": param.AsString() or "", "readonly": bool(param.IsReadOnly)})
            except Exception:
                continue
    except Exception:
        return []
    out.sort(key=lambda row: row["name"].lower())
    return out[:120]


def _collect_project_values(doc):
    """Todos os campos das Informações do Projeto como texto exibido (inclui números e áreas), só para leitura no painel."""
    out = {}
    try:
        for param in doc.ProjectInformation.Parameters:
            try:
                value = param.AsValueString() or param.AsString()
                if value:
                    out[param.Definition.Name] = value
            except Exception:
                continue
    except Exception:
        return {}
    return out


def _collect_counts(doc):
    """Contagens baratas para o painel do projeto (vagas = família de Estacionamento)."""
    out = {}
    try:
        out["parking"] = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Parking).WhereElementIsNotElementType().GetElementCount()
    except Exception:
        pass
    return out


def _model_file(doc):
    path = doc.PathName
    if not path:
        return None
    info = {"path": path, "modified": None}
    try:
        import datetime
        import os
        info["modified"] = datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return info


def _door_view3d(doc):
    """Vista 3D sem caixa de corte: o ReferenceIntersector só enxerga o que está visível na vista."""
    from Autodesk.Revit.DB import View3D
    for view in FilteredElementCollector(doc).OfClass(View3D).ToElements():
        try:
            if not view.IsTemplate and not view.IsSectionBoxActive:
                return view
        except Exception:
            continue
    return None


DOOR_WIDTH_NAMES = ("largura da folha", "largura", "width", "l folha")


def _door_width(door):
    """Largura da folha: parâmetro de instância ou de tipo (Largura / Width); senão, qualquer parâmetro de comprimento
    cujo nome tenha 'largura'/'width' (famílias com parâmetro próprio)."""
    sources = (door, door.Symbol)
    for source in sources:
        for bip in (BuiltInParameter.DOOR_WIDTH, BuiltInParameter.FAMILY_WIDTH_PARAM):
            try:
                param = source.get_Parameter(bip)
                if param is not None and param.AsDouble() > 0:
                    return param.AsDouble()
            except Exception:
                continue
    for wanted in DOOR_WIDTH_NAMES:
        for source in sources:
            try:
                for param in source.Parameters:
                    name = (param.Definition.Name or "").lower()
                    if wanted in name and StorageType is not None and param.StorageType == StorageType.Double:
                        value = param.AsDouble()
                        if 0.3 / FT_TO_M < value < 3.0 / FT_TO_M:
                            return value
            except Exception:
                continue
    return None


def _collect_doors(doc, notes):
    """Para cada porta em parede: espaço livre junto à maçaneta nos dois lados da parede (m), e quem limita.

    pull_clear_m = lado para onde a folha abre (NBR: 0,60 m); push_clear_m = lado oposto (NBR: 0,30 m).
    None = nada encontrado até DOOR_RAY_MAX_M (livre). Só lê o modelo; elementos de vínculos não contam."""
    try:
        from Autodesk.Revit.DB import ElementMulticategoryFilter, FindReferenceTarget, LocationCurve, ReferenceIntersector, Wall, XYZ
        from System.Collections.Generic import List
    except ImportError:
        return []
    view = _door_view3d(doc)
    if view is None:
        notes.append("portas: nenhuma vista 3D sem caixa de corte; a checagem NBR 9050 de portas não rodou")
        return []
    cats = List[BuiltInCategory]([getattr(BuiltInCategory, c) for c in DOOR_OBSTACLES])
    finder = ReferenceIntersector(ElementMulticategoryFilter(cats), FindReferenceTarget.Element, view)
    finder.FindReferencesInRevitLinks = False
    out, skipped, reasons = [], 0, {}
    doors = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Doors).WhereElementIsNotElementType().ToElements()
    for door in doors:
        try:
            host = door.Host
            width = _door_width(door)
            why = None
            if not isinstance(host, Wall):
                why = "sem parede hospedeira"
            elif not isinstance(host.Location, LocationCurve):
                why = "parede sem linha de locação"
            elif width is None:
                why = "sem parâmetro de largura"
            if why:
                skipped += 1
                key = "{} ({})".format(why, door.Symbol.FamilyName if door.Symbol is not None else "?")
                reasons[key] = reasons.get(key, 0) + 1
                continue
            point = host.Location.Curve.Project(door.Location.Point).XYZPoint
            level = doc.GetElement(door.LevelId)
            z = (level.Elevation if level is not None else point.Z) + DOOR_RAY_HEIGHT_M / FT_TO_M
            hand = XYZ(door.HandOrientation.X, door.HandOrientation.Y, 0).Normalize().Multiply(DOOR_LATCH_SIGN)
            facing = XYZ(door.FacingOrientation.X, door.FacingOrientation.Y, 0).Normalize().Multiply(DOOR_SWING_SIGN)
            jamb = XYZ(point.X, point.Y, z).Add(hand.Multiply(width / 2.0))
            row = {"id": eid(door), "level": level.Name if level is not None else None,
                   "mark": _text(door.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)) or "",
                   "type": "{}: {}".format(door.Symbol.FamilyName, door.Name), "width_m": round(width * FT_TO_M, 3),
                   "host": eid(host),
                   # geometria em metros para o croqui e as marcações (hand = lado da maçaneta, facing = lado de abertura)
                   "pt": [round(point.X * FT_TO_M, 3), round(point.Y * FT_TO_M, 3)],
                   "hand": [round(hand.X, 4), round(hand.Y, 4)], "facing": [round(facing.X, 4), round(facing.Y, 4)],
                   "wall_w": round(host.Width * FT_TO_M, 3)}
            # lado da maçaneta hoje (jamb, +hand) e, para saber se espelhar resolve, o lado das dobradiças (-hand):
            # espelhar a maçaneta (flipHand) mantém o lado para onde a folha abre, só troca o batente da maçaneta.
            hinge = XYZ(point.X, point.Y, z).Add(hand.Multiply(-width / 2.0))
            for prefix, start, direction in (("", jamb, hand), ("flip_", hinge, hand.Negate())):
                for key, side in (("pull", facing), ("push", facing.Negate())):
                    origin = start.Add(side.Multiply(host.Width / 2.0 + DOOR_RAY_OFFSET_M / FT_TO_M))
                    hit = finder.FindNearest(origin, direction)
                    dist = hit.Proximity * FT_TO_M if hit is not None else None
                    if dist is not None and dist <= DOOR_RAY_MAX_M:
                        row[prefix + key + "_clear_m"] = round(dist, 3)
                        row[prefix + key + "_by"] = eid(hit.GetReference().ElementId)
                    else:
                        row[prefix + key + "_clear_m"] = None
            try:
                row["can_flip"] = bool(door.CanFlipHand)
            except Exception:
                row["can_flip"] = None
            out.append(row)
        except Exception as exc:
            skipped += 1
            if skipped <= 3:
                notes.append("porta {} ignorada: {}".format(eid(door), exc))
    if skipped:
        detail = "; ".join("{} x {}".format(n, k) for k, n in sorted(reasons.items(), key=lambda kv: -kv[1])[:4])
        notes.append("portas: {} não conferidas{}".format(skipped, (": " + detail) if detail else ""))
    return out


def _solids(geometry):
    from Autodesk.Revit.DB import GeometryInstance, Solid
    for item in geometry or []:
        if isinstance(item, Solid):
            yield item
        elif isinstance(item, GeometryInstance):
            for solid in _solids(item.GetInstanceGeometry()):
                yield solid


def _collect_ramps(doc, notes):
    """Segmentos de rampa (categoria Rampas): cada face plana inclinada voltada para cima é um segmento entre patamares.

    AINDA NÃO RODOU em Revit real: confira com uma rampa de medidas conhecidas. Rampa em curva ou modelada como piso
    não é medida; a primeira sai sem valor, para o relatório dizer que não deu para verificar."""
    out = []
    try:
        from Autodesk.Revit.DB import Options, PlanarFace
        ramps = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Ramps).WhereElementIsNotElementType().ToElements()
    except Exception as exc:
        notes.append("rampas não lidas: {}".format(exc))
        return out
    for ramp in ramps:
        try:
            level = doc.GetElement(ramp.LevelId)
            mark = _text(ramp.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)) or str(eid(ramp))
            base = {"id": eid(ramp), "level": level.Name if level is not None else None}
            segments = []
            for solid in _solids(ramp.get_Geometry(Options())):
                for face in solid.Faces:
                    if not isinstance(face, PlanarFace) or not 0.85 < face.FaceNormal.Z < 0.99999:
                        continue
                    slope = (1.0 - face.FaceNormal.Z ** 2) ** 0.5 / face.FaceNormal.Z
                    heights = [p.Z for p in face.Triangulate().Vertices]
                    rise = max(heights) - min(heights)
                    segments.append((min(heights), rise * FT_TO_M, rise / slope * FT_TO_M))
            segments.sort()
            for n, (_, rise, length) in enumerate(segments, 1):
                out.append(dict(base, mark="{}.{}".format(mark, n) if len(segments) > 1 else mark,
                                rise_m=round(rise, 3), length_m=round(length, 3)))
            if not segments:
                out.append(dict(base, mark=mark, rise_m=None, length_m=None, note="rampa sem face plana inclinada (em curva?)"))
        except Exception as exc:
            notes.append("rampa {} ignorada: {}".format(eid(ramp), exc))
    return out


def _collect_view_items(doc, view, tags, annotations):
    classes = [IndependentTag]
    if RoomTag is not None:
        classes.append(RoomTag)
    for cls in classes:
        for tag in FilteredElementCollector(doc, view.Id).OfClass(cls).ToElements():
            tags.append({
                "id": eid(tag), "view": eid(view),
                "category": tag.Category.Name if tag.Category is not None else "?",
                "text": _tag_text(tag),
            })
    for spot in FilteredElementCollector(doc, view.Id).OfClass(SpotDimension).ToElements():
        tags.append({"id": eid(spot), "view": eid(view), "category": "Spot Elevation",
                     "text": spot.ValueString})
    count = 0
    for cls, kind in ((TextNote, "text"), (Dimension, "dimension")):
        for el in FilteredElementCollector(doc, view.Id).OfClass(cls).ToElements():
            if count >= MAX_ANNOTATIONS_PER_VIEW:
                break
            box = _bbox(el, view)
            if box is not None:
                annotations.append({"id": eid(el), "view": eid(view), "kind": kind, "bbox": box})
                count += 1


MAX_ROOM_POINTS = 400


def _room_boundary(room):
    """Contornos do ambiente em metros pela face de acabamento: [[x, y], ...] por laço (o primeiro é o externo)."""
    try:
        from Autodesk.Revit.DB import SpatialElementBoundaryLocation, SpatialElementBoundaryOptions
        opts = SpatialElementBoundaryOptions()
        opts.SpatialElementBoundaryLocation = SpatialElementBoundaryLocation.Finish
        loops, total = [], 0
        for seg_list in room.GetBoundarySegments(opts) or []:
            loop = []
            for seg in seg_list:
                pts = list(seg.GetCurve().Tessellate())
                for p in pts[:-1]:
                    loop.append([round(p.X * FT_TO_M, 3), round(p.Y * FT_TO_M, 3)])
            total += len(loop)
            if len(loop) >= 3:
                loops.append(loop)
            if total > MAX_ROOM_POINTS:
                break
        return loops or None
    except Exception:
        return None


def _collect_rooms(doc):
    rooms = []
    collector = FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Rooms).WhereElementIsNotElementType()
    for room in collector.ToElements():
        placed = room.Location is not None
        area = room.Area * FT2_TO_M2
        rooms.append({
            "id": eid(room), "number": room.Number,
            "name": _text(room.get_Parameter(BuiltInParameter.ROOM_NAME)) or "",
            "area_m2": round(area, 3), "placed": placed, "enclosed": placed and area > 0,
            "level": room.Level.Name if room.Level is not None else None,
            "boundary": _room_boundary(room) if placed and area > 0 else None,
        })
    return rooms


def _collect_schedules(doc):
    out = []
    for sched in FilteredElementCollector(doc).OfClass(ViewSchedule).ToElements():
        if sched.IsTemplate or sched.IsTitleblockRevisionSchedule:
            continue
        definition = sched.Definition
        try:
            total = FilteredElementCollector(doc, sched.Id).GetElementCount()
        except Exception:
            total = None
        drawing = None
        # só compara quando a tabela não tem filtros: aí "todos do modelo" é a referência certa
        try:
            if definition.IsItemized and definition.GetFilterCount() == 0 and definition.CategoryId != ElementId.InvalidElementId:
                drawing = FilteredElementCollector(doc).OfCategoryId(definition.CategoryId).WhereElementIsNotElementType().GetElementCount()
        except Exception:
            drawing = None
        out.append({"id": eid(sched), "name": sched.Name, "schedule_total": total, "drawing_count": drawing})
    return out
