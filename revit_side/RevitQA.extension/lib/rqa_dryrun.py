# -*- coding: utf-8 -*-
"""Marcador de dry run para ações que o rollback NÃO desfaz (exportar, descarregar vínculo, salvar...).

Em helpers.py (ou nos scripts), proteja essas ações:

    import rqa_dryrun
    if rqa_dryrun.guard("descarregar vínculo '{}'".format(name)):
        return            # estamos em dry run: só registra, não executa
    link.Unload(None)

Fora do harness (uso normal no Revit) guard() sempre devolve False e não faz nada.
"""

_state = {"active": False, "skipped": []}


def start():
    _state["active"] = True
    _state["skipped"] = []


def stop():
    _state["active"] = False
    skipped = list(_state["skipped"])
    _state["skipped"] = []
    return skipped


def is_dry_run():
    return _state["active"]


def guard(description):
    """True se estamos em dry run (registra a ação e o chamador deve pular a execução)."""
    if _state["active"]:
        _state["skipped"].append(description)
        return True
    return False
