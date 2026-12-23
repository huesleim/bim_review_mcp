# -*- coding: utf-8 -*-
"""NBR 9050:2020: fichas de acessibilidade medidas sobre o snapshot e marcações para a planta.

Lógica pura, testável sem Revit (metros, coordenadas de planta). Fichas em RULES, no fim do bloco de medições:
  - door_clearance  6.11.2.2  espaço livre junto à maçaneta: 0,60 m no lado de abertura, 0,30 m no lado oposto;
  - door_width      6.11.2.4  vão livre da porta >= 0,80 m (admite-se 20 mm a menos);
  - turning_circle  4.3.4     círculo de Ø 1,50 m inteiro dentro do ambiente;
  - ramp_slope      6.6.2.1   inclinação máxima conforme o desnível de cada segmento de rampa.
Os limites ficam em data/example_rules.json. Aqui entram só o nº do item e a regra em palavras próprias: o texto e as
figuras da norma são da ABNT. É apoio à revisão, não laudo de conformidade.
"""
import heapq
import math

from .common import norm_text
from .normcheck import FAIL, PASS, UNVERIFIED, Result, Rule, run_rule

NORM_TITLE = "ABNT NBR 9050:2020"


def _m(value):
    return "{:.2f}".format(value).replace(".", ",") + " m"


def _ignored(text, words):
    return any(w in norm_text(text) for w in words)


# ---------------------------------------------------------------- portas

def _door_geom(d):
    if not d.get("pt") or not d.get("hand") or not d.get("facing"):
        return None
    return {"pt": d["pt"], "hand": d["hand"], "facing": d["facing"], "width": d.get("width_m"), "wall_w": d.get("wall_w") or 0.15}


# Só espelha a maçaneta: a porta continua abrindo para dentro do mesmo ambiente (nunca inverte a abertura).
FLIP_MODES = (
    ("hand", "espelhar a maçaneta"),
)


def flip_outcome(d, pull_min=0.60, push_min=0.30):
    """Testa virar a porta: hand = flipHand (maçaneta vai para o outro batente, abre para o mesmo ambiente);
    facing = flipFacing (mesmo batente, abre para o outro ambiente); both = os dois.
    Devolve a primeira opção que atende os dois lados (mode); None = o snapshot não mediu o outro batente."""
    if "flip_pull_clear_m" not in d and "flip_push_clear_m" not in d:
        return None
    # (pull, push) depois de virar; ao inverter a abertura, o lado de abertura passa a ser o lado oposto de antes
    options = {
        "hand": (d.get("flip_pull_clear_m"), d.get("flip_push_clear_m")),
        "facing": (d.get("push_clear_m"), d.get("pull_clear_m")),
        "both": (d.get("flip_push_clear_m"), d.get("flip_pull_clear_m")),
    }
    tried = []
    for mode, text in FLIP_MODES:
        if mode in ("hand", "both") and d.get("can_flip") is False:
            tried.append("{}: a família não permite espelhar a maçaneta".format(text))
            continue
        pull, push = options[mode]
        after = [{"side": "pull", "clear": pull, "min": pull_min}, {"side": "push", "clear": push, "min": push_min}]
        short = ["no {} sobra {} (mín. {})".format(label, _m(v), _m(mn))
                 for label, v, mn in (("lado de abertura", pull, pull_min), ("lado oposto", push, push_min)) if v is not None and v < mn]
        if not short:
            why = "{} deixa espaço livre suficiente nos dois lados".format(text[0].upper() + text[1:])
            if mode != "hand":
                why += " (a folha passa a abrir para o outro ambiente)"
            return {"resolves": True, "mode": mode, "action": text, "why": why, "after": after}
        tried.append("{}: {}".format(text, "; ".join(short)))
    return {"resolves": False, "mode": None, "action": None, "why": "nenhuma posição atende. " + " | ".join(tried), "after": []}


def _door_name(d):
    return "Porta {}".format(d.get("mark") or d["id"])


def _checked_doors(snap, cfg):
    ignore = [norm_text(w) for w in cfg.get("ignore_types_containing", [])]
    return [d for d in snap.get("doors", []) if not _ignored(d.get("type"), ignore)]


def measure_door_clearance(snap, rules):
    """No snapshot, None = nada encontrado até o alcance do raio (livre); chave ausente = lado não medido."""
    cfg = rules.get("nbr9050_doors", {})
    pull_min, push_min = cfg.get("pull_side_min_m", 0.60), cfg.get("push_side_min_m", 0.30)
    out = []
    for d in _checked_doors(snap, cfg):
        base = {"subject": _door_name(d), "level": d.get("level")}
        problems, missing = [], []
        for side, name, minimum in (("pull", "lado de abertura", pull_min), ("push", "lado oposto", push_min)):
            if side + "_clear_m" not in d:
                missing.append(name)
                continue
            value = d[side + "_clear_m"]
            if value is not None and value < minimum:
                problems.append((side, name, value, minimum, d.get(side + "_by")))
        if not problems:
            out.append(Result(UNVERIFIED, ids=[d["id"]], reason="espaço não medido no " + " e no ".join(missing), **base) if missing
                       else Result(PASS, ids=[d["id"]], **base))
            continue
        sides = [{"side": s, "clear": v, "min": mn} for s, _, v, mn, _ in problems]
        geom = _door_geom(d)
        if geom:
            geom["sides"] = sides
        extra = {"door_id": d["id"], "mark": d.get("mark") or "", "type": d.get("type") or ""}
        flip = flip_outcome(d, pull_min, push_min)
        if flip is not None:
            extra["flip"] = flip
        out.append(Result(
            FAIL, ids=[d["id"]] + [by for *_, by in problems if by and by != d["id"]],
            label="{}: {}".format(base["subject"], ", ".join("{} {} (mín. {})".format(n, _m(v), _m(mn)) for _, n, v, mn, _ in problems)),
            fix="; ".join("Liberar {} junto à maçaneta no {} (hoje {})".format(_m(mn), n, _m(v)) for _, n, v, mn, _ in problems),
            sketch={"type": "door", "width": d.get("width_m") or 0.8, "wall_w": d.get("wall_w") or 0.15, "sides": sides},
            geom=geom, extra=extra, **base))
    return out


def measure_door_width(snap, rules):
    """Usa a largura da folha (parâmetro Largura da porta)."""
    cfg = rules.get("nbr9050_doors", {})
    minimum, tolerance = cfg.get("min_width_m", 0.80), cfg.get("width_tolerance_m", 0.02)
    out = []
    for d in _checked_doors(snap, cfg):
        base = {"subject": _door_name(d), "level": d.get("level"), "ids": [d["id"]]}
        width = d.get("leaf_width_m") or d.get("width_m")
        if width is None:
            out.append(Result(UNVERIFIED, reason="porta sem largura legível", **base))
        elif width + 1e-6 >= minimum - tolerance:
            out.append(Result(PASS, **base))
        else:
            out.append(Result(
                FAIL, label="{}: vão {} (mín. {})".format(base["subject"], _m(width), _m(minimum)),
                fix="Trocar por porta com vão livre de pelo menos {} (hoje {})".format(_m(minimum), _m(width)),
                sketch={"type": "door_width", "width": width, "min": minimum, "wall_w": d.get("wall_w") or 0.15},
                geom=_door_geom(d), **base))
    return out


# ---------------------------------------------------------------- ambientes: círculo de giro

def _seg_dist2(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2


def _signed_dist(x, y, loops):
    """Distância até o contorno; positiva dentro (regra par-ímpar, então furos contam como fora)."""
    inside, best = False, float("inf")
    for loop in loops:
        n = len(loop)
        for i in range(n):
            ax, ay = loop[i]
            bx, by = loop[(i + 1) % n]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
            best = min(best, _seg_dist2(x, y, ax, ay, bx, by))
    return (1 if inside else -1) * math.sqrt(best)


def max_inscribed_circle(loops, precision=0.01):
    """Maior círculo dentro do polígono (com furos): algoritmo 'polylabel'. Devolve (x, y, raio) em metros."""
    pts = [p for loop in loops for p in loop]
    if len(pts) < 3:
        return None
    minx, miny = min(p[0] for p in pts), min(p[1] for p in pts)
    maxx, maxy = max(p[0] for p in pts), max(p[1] for p in pts)
    size = min(maxx - minx, maxy - miny)
    if size <= 0:
        return (minx, miny, 0.0)
    h = size / 2.0
    queue = []

    def push(x, y, half):
        d = _signed_dist(x, y, loops)
        heapq.heappush(queue, (-(d + half * math.sqrt(2)), d, x, y, half))

    x = minx
    while x < maxx:
        y = miny
        while y < maxy:
            push(x + h, y + h, h)
            y += size
        x += size
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    best = (_signed_dist(cx, cy, loops), cx, cy)
    while queue:
        _, d, x, y, half = heapq.heappop(queue)
        if d > best[0]:
            best = (d, x, y)
        if d + half * math.sqrt(2) - best[0] <= precision:
            continue
        half /= 2.0
        for ox in (-half, half):
            for oy in (-half, half):
                push(x + ox, y + oy, half)
    return (round(best[1], 3), round(best[2], 3), round(max(best[0], 0.0), 3))


def measure_turning_circle(snap, rules):
    """Contorno do ambiente pelas faces de acabamento; mobiliário não conta."""
    cfg = rules.get("nbr9050_rooms", {})
    radius = cfg.get("turning_radius_m", 0.75)
    ignore = [norm_text(w) for w in cfg.get("ignore_names_containing", [])]
    out = []
    for r in snap.get("rooms", []):
        if not r.get("placed", True) or _ignored(r.get("name"), ignore):
            continue
        base = {"subject": "Ambiente {} '{}'".format(r.get("number") or "s/n", r.get("name") or "sem nome"),
                "level": r.get("level"), "ids": [r["id"]]}
        loops = r.get("boundary")
        found = max_inscribed_circle(loops) if loops else None
        if found is None:
            out.append(Result(UNVERIFIED, reason="ambiente sem contorno legível", **base))
            continue
        x, y, fit = found
        if fit + 1e-6 >= radius:
            out.append(Result(PASS, **base))
            continue
        shape = {"loops": loops, "center": [x, y], "fit": fit, "need": radius}
        out.append(Result(
            FAIL, label="{}: cabe Ø {} (mín. Ø {})".format(base["subject"], _m(2 * fit), _m(2 * radius)),
            fix="Ampliar ou liberar o ambiente até caber o giro de Ø {} (hoje cabe Ø {})".format(_m(2 * radius), _m(2 * fit)),
            sketch=dict(shape, type="room"), geom=dict(shape), **base))
    return out


# ---------------------------------------------------------------- rampas

RAMP_LIMITS = ({"max_rise_m": 0.80, "ratio": 12}, {"max_rise_m": 1.00, "ratio": 16}, {"max_rise_m": 1.50, "ratio": 20})
RAMP_MIN_SLOPE = 0.05       # abaixo de 5% a NBR 9050 trata como piso, não como rampa
RAMP_TOLERANCE_M = 0.001


def _pct(value):
    return "{:.2f}".format(value * 100).replace(".", ",") + "%"


def ramp_limit(rise, limits=RAMP_LIMITS):
    """Relação 1:n admitida para o desnível do segmento, ou None se ele passa do maior desnível permitido."""
    for row in sorted(limits, key=lambda r: r["max_rise_m"]):
        if rise <= row["max_rise_m"] + RAMP_TOLERANCE_M:
            return row["ratio"]
    return None


def measure_ramp_slope(snap, rules):
    """Um resultado por segmento (trecho entre patamares). length_m é a projeção horizontal."""
    limits = (rules.get("nbr9050_ramps") or {}).get("limits") or RAMP_LIMITS
    max_rise = max(row["max_rise_m"] for row in limits)
    out = []
    for r in snap.get("ramps", []):
        base = {"subject": "Rampa {}".format(r.get("mark") or r["id"]), "level": r.get("level"), "ids": [r["id"]]}
        rise, length = r.get("rise_m"), r.get("length_m")
        if not rise or not length:
            out.append(Result(UNVERIFIED, reason=r.get("note") or "rampa sem desnível ou comprimento legível", **base))
            continue
        slope = rise / length
        if slope < RAMP_MIN_SLOPE - 1e-6:
            out.append(Result(PASS, **base))
            continue
        ratio = ramp_limit(rise, limits)
        if ratio is not None and rise * ratio <= length + RAMP_TOLERANCE_M:
            out.append(Result(PASS, **base))
            continue
        if ratio is None:
            label = "{}: desnível {} num só segmento (máx. {})".format(base["subject"], _m(rise), _m(max_rise))
            fix = "Dividir a rampa com patamar: nenhum segmento pode vencer mais de {}".format(_m(max_rise))
        else:
            label = "{}: {} para vencer {} (máx. {})".format(base["subject"], _pct(slope), _m(rise), _pct(1.0 / ratio))
            fix = "Alongar o segmento para pelo menos {} (hoje {})".format(_m(math.ceil(rise * ratio * 100 - 1e-6) / 100), _m(length))
        out.append(Result(FAIL, label=label, fix=fix, sketch={"type": "ramp", "rise": rise, "length": length,
                                                             "need": rise * ratio if ratio else None}, **base))
    return out


# ---------------------------------------------------------------- fichas

RULES = (
    Rule(key="door_clearance", norm=NORM_TITLE, item="6.11.2.2", label="NBR 9050 · maçaneta",
         measures="faixa livre ao longo da parede, a partir do batente da maçaneta",
         limit="0,60 m no lado para onde a folha abre e 0,30 m no lado oposto",
         explain="Junto à maçaneta é preciso deixar uma faixa livre ao longo da parede: 0,60 m no lado para onde a porta "
                 "abre e 0,30 m no lado oposto. É o espaço para quem usa cadeira de rodas se aproximar, alcançar a "
                 "maçaneta e abrir a porta sem a folha bater nela.",
         headline="NBR 9050 (6.11.2.2): portas sem espaço livre junto à maçaneta:", measure=measure_door_clearance),
    Rule(key="door_width", norm=NORM_TITLE, item="6.11.2.4", label="NBR 9050 · largura de porta",
         measures="largura da folha", limit="vão livre de 0,80 m, com tolerância de 20 mm",
         explain="A porta precisa de vão livre de pelo menos 0,80 m para a passagem de uma cadeira de rodas.",
         headline="NBR 9050 (6.11.2.4): portas com vão livre menor que 0,80 m:", measure=measure_door_width),
    Rule(key="turning_circle", norm=NORM_TITLE, item="4.3.4", label="NBR 9050 · giro Ø 1,50",
         measures="maior círculo que cabe no contorno do ambiente", limit="círculo de Ø 1,50 m",
         explain="O ambiente precisa de uma área livre onde caiba um círculo de Ø 1,50 m, para a cadeira de rodas girar 360°.",
         headline="NBR 9050 (4.3.4): ambientes onde não cabe o giro de Ø 1,50 m:", measure=measure_turning_circle),
    Rule(key="ramp_slope", norm=NORM_TITLE, item="6.6.2.1", label="NBR 9050 · inclinação de rampa",
         measures="desnível ÷ comprimento de cada segmento",
         limit="8,33% até 0,80 m de desnível, 6,25% até 1,00 m e 5% até 1,50 m",
         explain="Quanto maior o desnível de um segmento, mais suave a rampa precisa ser: até 8,33% para vencer 0,80 m, até "
                 "6,25% para 1,00 m e 5% para 1,50 m. Acima disso, é preciso dividir com um patamar.",
         headline="NBR 9050 (6.6.2.1): rampas mais inclinadas que o permitido:", measure=measure_ramp_slope),
)
RULE_BY_KEY = {r.key: r for r in RULES}
NBR_CHECKS = tuple(RULE_BY_KEY)


def check(key, snap, rules):
    """Só os achados de uma ficha (atalho para testes e scripts)."""
    return run_rule(RULE_BY_KEY[key], snap, rules)[0]


# ---------------------------------------------------------------- marcações na planta

def _add(a, b, k=1.0):
    return [a[0] + b[0] * k, a[1] + b[1] * k]


def _rect(origin, u, v, du, dv):
    a = origin
    return [a, _add(a, u, du), _add(_add(a, u, du), v, dv), _add(a, v, dv)]


def plan_marks(findings):
    """Marcações (em metros) a partir das ocorrências NBR 9050 do último QA. Cada uma diz o nível; o Revit agrupa por vista."""
    marks = []
    for f in findings:
        if f.get("check") not in NBR_CHECKS:
            continue
        items = f.get("items") or []
        for n, it in enumerate(items, 1):
            # só o número, igual ao dashboard: "3" (uma ocorrência) ou "3.2" (achado 3, ocorrência 2); a explicação fica no relatório
            tag = str(f.get("id") or "?") + ("." + str(n) if len(items) > 1 else "")
            g, level, text = it.get("geom"), f.get("level"), tag
            if not g or not level:
                continue
            if f["check"] == "turning_circle":
                c, need = g["center"], g["need"]
                marks.append({"level": level, "kind": "circle", "c": c, "r": need})
                marks.append({"level": level, "kind": "cloud", "pts": _rect([c[0] - need - 0.1, c[1] - need - 0.1], [1, 0], [0, 1],
                                                                           2 * need + 0.2, 2 * need + 0.2), "comment": text})
                marks.append({"level": level, "kind": "text", "p": [c[0] - need, c[1] - need - 0.25], "text": text})
                continue
            hand, facing, pt = g["hand"], g["facing"], g["pt"]
            width, wall = g.get("width") or 0.8, g.get("wall_w") or 0.15
            if f["check"] == "door_width":
                corner = _add(_add(pt, hand, -(width / 2 + 0.15)), facing, -(wall / 2 + 0.3))
                marks.append({"level": level, "kind": "cloud", "pts": _rect(corner, hand, facing, width + 0.3, wall + 0.6), "comment": text})
                marks.append({"level": level, "kind": "text", "p": _add(corner, facing, wall + 0.75), "text": text})
                continue
            jamb = _add(pt, hand, width / 2)
            for s in g.get("sides") or []:
                side = facing if s["side"] == "pull" else [-facing[0], -facing[1]]
                start = _add(jamb, side, wall / 2 + 0.10)
                marks.append({"level": level, "kind": "dim", "a": start, "b": _add(start, hand, s["clear"]), "offset": side})
                corner = _add(_add(start, hand, -0.15), side, -0.05)
                marks.append({"level": level, "kind": "cloud", "pts": _rect(corner, hand, side, max(s["clear"], s["min"]) + 0.3, 0.75),
                              "comment": text})
            marks.append({"level": level, "kind": "text", "p": _add(_add(jamb, facing, wall / 2 + 0.9), hand, 0.1), "text": text})
    return marks
