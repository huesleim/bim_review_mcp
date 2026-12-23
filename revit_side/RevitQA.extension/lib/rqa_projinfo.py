# -*- coding: utf-8 -*-
"""ÚNICA escrita no modelo fora de scripts aprovados: grava campos das Informações do Projeto.

Só é chamada depois que a PESSOA conferiu "antes -> depois" no relatório e clicou em Gravar.
Tudo ou nada: se qualquer campo falhar na checagem, nada é gravado. Cada campo só muda se o valor atual no Revit
ainda for o valor que a página mostrou (evita sobrescrever uma edição feita enquanto a página estava aberta).
IronPython 2.7. Nunca foi executado em Revit real.
"""
from Autodesk.Revit.DB import StorageType, Transaction

from rqa_snapshot import eid

MAX_FIELDS = 50
MAX_LENGTH = 500


def apply_changes(doc, changes):
    report = {"ok": False, "applied": [], "problems": []}
    if not changes or len(changes) > MAX_FIELDS:
        report["problems"].append("nenhuma alteração, ou alterações demais (máximo {}).".format(MAX_FIELDS))
        return report
    params = {}
    for param in doc.ProjectInformation.Parameters:
        try:
            params[str(eid(param.Id))] = param
        except Exception:
            continue
    plan = []
    for change in changes:
        key = str(change.get("key"))
        new, old = change.get("value"), change.get("old")
        param = params.get(key)
        if param is None:
            report["problems"].append("campo {} não existe mais nas Informações do Projeto.".format(key))
            continue
        name = param.Definition.Name
        if param.IsReadOnly or param.StorageType != StorageType.String:
            report["problems"].append("'{}' é somente leitura.".format(name))
        elif not isinstance(new, basestring) or len(new) > MAX_LENGTH:
            report["problems"].append("'{}': valor inválido.".format(name))
        elif (param.AsString() or "") != (old or ""):
            report["problems"].append("'{}' mudou no Revit depois que a página foi aberta; peça um novo relatório.".format(name))
        else:
            plan.append((param, name, old or "", new))
    if report["problems"]:
        return report
    transaction = Transaction(doc, "revit-qa-mcp: informações do projeto")
    transaction.Start()
    try:
        for param, name, old, new in plan:
            if not param.Set(new):
                raise Exception("o Revit recusou o valor de '{}'".format(name))
            report["applied"].append({"name": name, "old": old, "new": new})
        transaction.Commit()
        report["ok"] = True
    except Exception as exc:
        transaction.RollBack()
        report["applied"] = []
        report["problems"].append("nada foi gravado: {}".format(exc))
    return report
