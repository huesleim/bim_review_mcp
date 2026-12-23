# -*- coding: utf-8 -*-
"""Checagem estática heurística para scripts pyRevit/IronPython 2.7.

Roda no CPython: não prova que o script funciona, só pega erros comuns antes do dry run.
Regras de API obsoleta dependem da versão do Revit: confirme na documentação da sua versão.
"""
import ast
import re

PY3_ONLY_MODULES = {
    "pathlib", "typing", "dataclasses", "enum", "asyncio", "concurrent",
    "statistics", "secrets", "zoneinfo", "tomllib", "venv",
}

REVIT_API_RULES = [
    # (regex, desde a versão do Revit, severidade, regra, mensagem)
    (r"\.IntegerValue\b", 2024, "warn", "REVIT_INTEGERVALUE",
     "ElementId.IntegerValue é obsoleto desde o Revit 2024; use ElementId.Value."),
    (r"\b(?:UnitType|DisplayUnitType)\b", 2022, "error", "REVIT_UNITTYPE",
     "UnitType/DisplayUnitType foram removidos no Revit 2022; use ForgeTypeId (UnitTypeId/SpecTypeId)."),
    (r"\bParameterType\b", 2022, "error", "REVIT_PARAMETERTYPE",
     "ParameterType foi removido nas versões novas; use Definition.GetDataType() / SpecTypeId."),
    (r"\bBuiltInParameterGroup\b", 2024, "warn", "REVIT_PARAMGROUP",
     "BuiltInParameterGroup é obsoleto desde o Revit 2024; use GroupTypeId."),
]


def _finding(line, severity, rule, message):
    return {"line": line, "severity": severity, "rule": rule, "message": message}


def _has_coding_cookie(src):
    for line in src.split("\n")[:2]:
        if line.lstrip().startswith("#") and re.search(r"coding[:=]\s*[-\w.]+", line):
            return True
    return False


def check_source(src, revit_version=2025):
    findings = []
    lines = src.split("\n")

    # IronPython 2.7: não-ASCII sem declaração de codificação é SyntaxError
    if not _has_coding_cookie(src):
        for i, line in enumerate(lines, 1):
            if any(ord(c) > 127 for c in line):
                findings.append(_finding(i, "error", "NO_CODING_COOKIE",
                                         "caractere não-ASCII sem '# -*- coding: utf-8 -*-' nas 2 primeiras linhas (SyntaxError no IronPython 2.7)."))
                break

    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        findings.append(_finding(exc.lineno, "warn", "PARSE_PY3_FAILED",
                                 "não parseia como Python 3 ({}). Pode ser sintaxe Python 2 válida (ex.: print sem parênteses) ou erro real.".format(exc.msg)))
        tree = None

    has_print_future = "print_function" in src
    if tree is not None:
        for node in ast.walk(tree):
            ln = getattr(node, "lineno", None)
            if isinstance(node, ast.JoinedStr):
                findings.append(_finding(ln, "error", "PY3_FSTRING", "f-string não existe no IronPython 2.7; use .format()."))
            elif isinstance(node, ast.NamedExpr):
                findings.append(_finding(ln, "error", "PY3_WALRUS", "operador := não existe no IronPython 2.7."))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if isinstance(node, ast.AsyncFunctionDef):
                    findings.append(_finding(ln, "error", "PY3_ASYNC", "async/await não existe no IronPython 2.7."))
                anns = [a.annotation for a in node.args.args + node.args.kwonlyargs if a.annotation]
                if node.returns or anns:
                    findings.append(_finding(ln, "error", "PY3_ANNOTATION", "anotações de tipo não existem no IronPython 2.7."))
                if node.args.kwonlyargs:
                    findings.append(_finding(ln, "error", "PY3_KWONLY", "argumentos somente-nomeados (*, x) não existem no IronPython 2.7."))
            elif isinstance(node, ast.AnnAssign):
                findings.append(_finding(ln, "error", "PY3_ANNOTATION", "anotação de variável não existe no IronPython 2.7."))
            elif isinstance(node, ast.Nonlocal):
                findings.append(_finding(ln, "error", "PY3_NONLOCAL", "nonlocal não existe no IronPython 2.7."))
            elif isinstance(node, ast.YieldFrom):
                findings.append(_finding(ln, "error", "PY3_YIELD_FROM", "yield from não existe no IronPython 2.7."))
            elif isinstance(node, ast.Raise) and node.cause is not None:
                findings.append(_finding(ln, "error", "PY3_RAISE_FROM", "raise ... from não existe no IronPython 2.7."))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, (ast.Tuple, ast.List)) and any(isinstance(e, ast.Starred) for e in target.elts):
                        findings.append(_finding(ln, "error", "PY3_STAR_UNPACK", "desempacotamento com * não existe no IronPython 2.7."))
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "super" and not node.args:
                    findings.append(_finding(ln, "error", "PY3_SUPER", "super() sem argumentos não existe no Python 2; use super(Classe, self)."))
                if isinstance(func, ast.Name) and func.id == "print" and not has_print_future:
                    if any(k.arg in ("end", "sep", "file", "flush") for k in node.keywords):
                        findings.append(_finding(ln, "error", "PY2_PRINT_KWARGS",
                                                 "print(..., end/sep/file) exige 'from __future__ import print_function' no Python 2."))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for mod in mods:
                    if mod.split(".")[0] in PY3_ONLY_MODULES:
                        findings.append(_finding(ln, "warn", "PY3_MODULE",
                                                 "módulo '{}' não existe na stdlib do IronPython 2.7 (pode falhar).".format(mod)))

    # API do Revit: por linha, ignorando comentários
    for i, line in enumerate(lines, 1):
        code = line.split("#", 1)[0]
        for pattern, since, severity, rule, message in REVIT_API_RULES:
            if revit_version >= since and re.search(pattern, code):
                findings.append(_finding(i, severity, rule, message))

    # transações (heurística)
    txn_new = len(re.findall(r"\bTransaction(?:Group)?\(", src))
    with_txn = len(re.findall(r"\bwith\s+(?:revit\.)?Transaction\(", src))
    commits = len(re.findall(r"\.(?:Commit|Assimilate|RollBack)\(", src))
    starts = len(re.findall(r"\.Start\(", src))
    if txn_new > with_txn and commits == 0:
        findings.append(_finding(None, "warn", "TXN_NO_COMMIT", "cria Transaction mas não há Commit/RollBack."))
    elif starts > commits + with_txn:
        findings.append(_finding(None, "warn", "TXN_UNBALANCED",
                                 "{} Start() para {} Commit/RollBack; verifique todos os caminhos (inclusive except).".format(starts, commits)))
    if txn_new == 0:
        for i, line in enumerate(lines, 1):
            code = line.split("#", 1)[0]
            if re.search(r"\.SheetNumber\s*=|\.Set\(|\bdoc\.Delete\(|\.Create\.New", code):
                findings.append(_finding(i, "info", "MODIFY_NO_TXN", "parece modificar o modelo sem Transaction neste arquivo (pode vir de outro módulo)."))
                break

    for i, line in enumerate(lines, 1):
        if re.search(r"""["'][A-Za-z]:\\\\?""", line.split("#", 1)[0]):
            findings.append(_finding(i, "info", "HARDCODED_PATH", "caminho absoluto fixo no código."))
            break

    findings.sort(key=lambda f: (f["line"] is None, f["line"] or 0))
    return findings


def summarize(findings):
    counts = {"error": 0, "warn": 0, "info": 0}
    for f in findings:
        counts[f["severity"]] += 1
    return counts
