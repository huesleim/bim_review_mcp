# -*- coding: utf-8 -*-
"""Snapshot de demonstração (sem Revit) com erros plantados, usado pelo MockBridge e pelos testes."""
import copy


def demo_snapshot(n_levels=6):
    """n_levels=6 é a versão dos testes; valores maiores desenham uma torre mais alta para a demonstração."""
    levels = ["Térreo"] + ["Pav {:02d}".format(k) for k in range(1, n_levels)]
    views, sheets, tags, rooms = [], [], [], []
    vid = 100
    for i, level in enumerate(levels, 1):
        number = "{:04d}".format(i)
        views.append({"id": vid, "name": "Planta {}".format(level), "type": "FloorPlan", "level": level, "sheet": number})
        sheets.append({
            "id": 10 + i, "number": number, "name": "Planta {}".format(level), "revision": "R01",
            "export_name": "P016-ARQ-EP-{}-R01".format(number),
            "group": "02_ESTUDO" if i <= 2 else "03_LEGAL",
        })
        # cota de nível em todas as plantas, exceto o Pav 03
        if level != "Pav 03":
            tags.append({"id": 1000 + i, "view": vid, "category": "Spot Elevation", "text": "+{:.2f}".format(i * 3.0)})
        tags.append({"id": 2000 + i, "view": vid, "category": "Etiquetas de ambiente", "text": "Sala {}".format(i)})
        vid += 1
    # tags com '?' e vazia no Pav 02
    tags += [
        {"id": 3001, "view": 102, "category": "Etiquetas de porta", "text": "?"},
        {"id": 3002, "view": 102, "category": "Etiquetas de porta", "text": "P-?"},
        {"id": 3003, "view": 102, "category": "Etiquetas de janela", "text": ""},
    ]
    # duas pranchas com o mesmo número e nomes de exportação errados
    sheets.append({"id": 20, "number": "0004", "name": "Detalhes", "revision": "R01", "export_name": "P016-ARQ-XX-0004-R01", "group": "03_LEGAL"})
    sheets.append({"id": 21, "number": "0007" if n_levels < 7 else "0099", "name": "Cortes", "revision": "R00",
                   "export_name": "P016-ARQ-EP-0007-R1", "group": None})
    if n_levels > 8:   # problemas espalhados em andares altos (só na versão maior)
        tags.append({"id": 3004, "view": 108, "category": "Etiquetas de porta", "text": "?"})
    if n_levels > 11:
        tags.append({"id": 3005, "view": 111, "category": "Etiquetas de janela", "text": "J-?"})

    for n in range(1, 13):
        rooms.append({"id": 5000 + n, "number": str(100 + n), "name": "Ambiente {}".format(n), "area_m2": 12.5, "placed": True, "enclosed": True, "level": "Pav 01"})
    rooms[3]["placed"] = False       # ambiente não colocado
    rooms[4]["area_m2"] = 0.0        # ambiente não delimitado
    rooms[4]["enclosed"] = False
    rooms[5]["number"] = rooms[6]["number"]  # número repetido
    rooms[7]["name"] = ""            # sem nome
    rooms[0]["boundary"] = [[[0, 0], [3.5, 0], [3.5, 4.0], [0, 4.0]]]                 # sala 3,50 x 4,00: cabe o giro
    rooms[1]["boundary"] = [[[4, 0], [5.3, 0], [5.3, 2.4], [4, 2.4]]]                 # WC 1,30 x 2,40: não cabe Ø 1,50
    rooms[1]["name"] = "WC PCD"
    rooms[2]["boundary"] = [[[6, 0], [9, 0], [9, 1.2], [7.2, 1.2], [7.2, 3], [6, 3]]]  # em L: braços de 1,20 m

    revisions = [
        {"id": 7001, "seq": 1, "number": "R00", "date": "2026-09-20", "description": "Emissão inicial", "sheets": ["0001", "0002", "0003", "0007"]},
        {"id": 7002, "seq": 2, "number": "R01", "date": "2026-09-05", "description": "Ajustes", "sheets": ["0001", "0002", "0003", "0004", "0005", "0006"]},  # data anterior à R00
        {"id": 7003, "seq": 3, "number": "R02", "date": "2027-01-10", "description": "Futura", "sheets": ["0004"]},       # no futuro
        {"id": 7004, "seq": 4, "number": "R03", "date": "31/02/2026", "description": "Data inválida", "sheets": []},
    ]

    annotations = [
        {"id": 8001, "view": 102, "kind": "text", "bbox": [0.0, 0.0, 4.0, 1.0]},
        {"id": 8002, "view": 102, "kind": "text", "bbox": [1.0, 0.2, 5.0, 1.2]},     # texto sobre texto
        {"id": 8003, "view": 102, "kind": "text", "bbox": [10.0, 10.0, 12.0, 11.0]},
        {"id": 8004, "view": 103, "kind": "dimension", "bbox": [0.0, 0.0, 6.0, 0.5]},
        {"id": 8005, "view": 103, "kind": "dimension", "bbox": [0.5, 0.0, 6.5, 0.5]},  # cota sobre cota
    ]
    if n_levels > 9:
        annotations += [
            {"id": 8006, "view": 109, "kind": "text", "bbox": [0.0, 0.0, 3.0, 1.0]},
            {"id": 8007, "view": 109, "kind": "text", "bbox": [0.5, 0.1, 3.5, 1.1]},    # texto sobre texto
        ]

    return {
        "schema": 1,
        "mock": True,
        "project": {"number": "P016", "discipline": "ARQ", "stage": "EP", "title": "Torre demo"},
        "levels": [{"name": l, "elevation_m": i * 3.0} for i, l in enumerate(levels)],
        "views": views,
        "sheets": sheets,
        "tags": tags,
        "rooms": rooms,
        "revisions": revisions,
        "schedules": [
            {"id": 9001, "name": "Vagas de garagem", "schedule_total": 300, "drawing_count": 290},
            {"id": 9002, "name": "Unidades", "schedule_total": 48, "drawing_count": 48},
        ],
        "annotations": annotations,
        "warnings": [
            {"text": "Os elementos têm valores \"Marca de tipo\" duplicados.", "ids": [9101, 9102]},
            {"text": "Pisos realçadas se sobrepõem.", "ids": [9201, 9202]},
            {"text": "Pisos realçadas se sobrepõem.", "ids": [9203, 9204]},
            {"text": "A linha no croqui está ligeiramente fora da linha central e pode causar imprecisões.", "ids": [9301]},
        ],
        "links": [
            {"name": "ESTRUTURA.rvt", "kind": "revit", "loaded": True, "status": "Loaded", "instances": 1},
            {"name": "TOPOGRAFIA.dwg", "kind": "cad", "loaded": False, "status": "Unloaded", "instances": 1},
            {"name": "ANTIGO.rvt", "kind": "revit", "loaded": True, "status": "Loaded", "instances": 0},
        ],
        "doors": [   # NBR 9050: duas portas sem o espaço junto à maçaneta no Pav 01 (lado de abertura e lado oposto)
            {"id": 6001, "pt": [2.0, 3.0], "hand": [1.0, 0.0], "facing": [0.0, 1.0], "wall_w": 0.15, "level": "Pav 01", "mark": "P01", "type": "Porta 1 folha: 80x210", "width_m": 0.8, "host": 6100,
             "pull_clear_m": 0.45, "pull_by": 6101, "push_clear_m": None,
             "flip_pull_clear_m": None, "flip_push_clear_m": 0.5, "flip_push_by": 6108, "can_flip": True},   # espelhar resolve
            {"id": 6002, "pt": [6.0, 3.0], "hand": [-1.0, 0.0], "facing": [0.0, -1.0], "wall_w": 0.15, "level": "Pav 01", "mark": "P02", "type": "Porta 1 folha: 80x210", "width_m": 0.8, "host": 6100,
             "pull_clear_m": 0.9, "pull_by": 6103, "push_clear_m": 0.12, "push_by": 6102,
             "flip_pull_clear_m": 0.35, "flip_pull_by": 6109, "flip_push_clear_m": 0.2, "flip_push_by": 6110, "can_flip": True},  # não resolve
            {"id": 6003, "pt": [3.0, 5.0], "hand": [0.0, 1.0], "facing": [1.0, 0.0], "wall_w": 0.15, "level": "Pav 02", "mark": "P03", "type": "Porta 1 folha: 90x210", "width_m": 0.9, "host": 6104,
             "pull_clear_m": 0.75, "pull_by": 6105, "push_clear_m": 0.4, "push_by": 6106},
            {"id": 6004, "pt": [8.0, 5.0], "hand": [0.0, 1.0], "facing": [1.0, 0.0], "wall_w": 0.15, "level": "Pav 02", "mark": "P04", "type": "Porta shaft: 60x210", "width_m": 0.6, "host": 6104,
             "pull_clear_m": 0.05, "pull_by": 6107, "push_clear_m": None},                    # shaft: fora da regra
            {"id": 6005, "pt": [10.0, 3.0], "hand": [1.0, 0.0], "facing": [0.0, 1.0], "wall_w": 0.15, "level": "Pav 01",
             "mark": "P05", "type": "Porta 1 folha: 70x210", "width_m": 0.7, "host": 6100,
             "pull_clear_m": None, "push_clear_m": None},                                       # vão 0,70 < 0,80
        ],
        "ramps": [   # NBR 9050 6.6.2.1: uma passa, uma é inclinada demais para o desnível, uma sem medida
            {"id": 6501, "mark": "RP1", "level": "Térreo", "rise_m": 0.60, "length_m": 7.50},     # 8,00% até 0,80 m: passa
            {"id": 6502, "mark": "RP2", "level": "Térreo", "rise_m": 0.90, "length_m": 11.00},    # 8,18%, mas acima de 0,80 m o limite é 6,25%
            {"id": 6503, "mark": "RP3", "level": "Térreo", "rise_m": None, "length_m": None, "note": "rampa em curva: inclinação não medida"},
        ],
        "project_values": {"Endereço do projeto": "Rua das Flores, 100 - Cidade Exemplo", "Área do terreno": "2.450,00 m²",
                           "Tipologia": "Residencial multifamiliar"},
        "counts": {"parking": 96},
        "project_params": [
            {"key": "-1001", "name": "Nome do empreendimento", "value": "Torre demo", "readonly": False},
            {"key": "-1002", "name": "Número do projeto", "value": "P016", "readonly": False},
            {"key": "-1003", "name": "Cliente", "value": "", "readonly": False},
        ],
    }


def clean_snapshot():
    """Variante sem erros plantados (para testar que não há falso positivo)."""
    snap = copy.deepcopy(demo_snapshot())
    snap["tags"] = [t for t in snap["tags"] if t["id"] < 3000]
    snap["tags"].append({"id": 1004, "view": 103, "category": "Spot Elevation", "text": "+9.00"})
    snap["sheets"] = [s for s in snap["sheets"] if s["id"] not in (20, 21)]
    for s in snap["sheets"]:
        s["revision"] = "R01"
    snap["rooms"] = [r for r in snap["rooms"] if r["placed"] and r["area_m2"] and r["name"]]
    seen = set()
    for r in snap["rooms"]:
        while r["number"] in seen:
            r["number"] = str(int(r["number"]) + 100)
        seen.add(r["number"])
    snap["revisions"] = [
        {"id": 7001, "seq": 1, "number": "R00", "date": "2026-09-05", "description": "", "sheets": ["0001"]},
        {"id": 7002, "seq": 2, "number": "R01", "date": "2026-09-20", "description": "", "sheets": ["0001", "0002", "0003", "0004", "0005", "0006"]},
    ]
    snap["annotations"] = [a for a in snap["annotations"] if a["id"] in (8001, 8003, 8004)]
    snap["schedules"][0]["drawing_count"] = 300
    snap["warnings"] = []
    snap["links"] = snap["links"][:1]
    snap["doors"] = [d for d in snap["doors"] if d["id"] in (6003, 6004)]
    snap["ramps"] = snap["ramps"][:1]
    for r in snap["rooms"]:
        if r.get("name") in ("WC PCD",) or r["id"] == 5003:
            r.pop("boundary", None)
    return snap
