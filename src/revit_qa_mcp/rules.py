# -*- coding: utf-8 -*-
"""Regras configuráveis (JSON): padrão de nome das pranchas, limites das normas e filtros."""
import json
import re
from pathlib import Path


def load_rules(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _f(check, severity, message, **extra):
    out = {"check": check, "severity": severity, "message": message}
    out.update(extra)
    return out


def parse_export_name(name, rules):
    """Valida um nome (sem extensão). Devolve (findings, valores_por_segmento)."""
    spec = rules["export_name"]
    segments = spec["segments"]
    parts = name.split(spec["separator"])
    findings, values = [], {}
    if len(parts) != len(segments):
        findings.append(_f("export_names", "error",
                           "'{}' tem {} segmentos; esperado {} (ex.: {}).".format(name, len(parts), len(segments), spec.get("example", "")),
                           name=name))
        return findings, values
    for i, (seg, value) in enumerate(zip(segments, parts), 1):
        if not re.fullmatch(seg["pattern"], value):
            findings.append(_f("export_names", "error",
                               "'{}': segmento {} ({}) = '{}' não casa com {}.".format(name, i, seg["label"], value, seg["pattern"]),
                               name=name))
        elif seg.get("allowed") and value not in seg["allowed"]:
            findings.append(_f("export_names", "error",
                               "'{}': segmento {} ({}) = '{}' fora da lista permitida {}.".format(name, i, seg["label"], value, seg["allowed"]),
                               name=name))
        values[seg["key"]] = value
    return findings, values

