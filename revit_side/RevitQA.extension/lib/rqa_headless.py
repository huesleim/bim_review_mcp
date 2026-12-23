# -*- coding: utf-8 -*-
"""Executa um script pyRevit "sem tela": respostas das janelas vêm de params['answers'].

Usado no Revit 2025 durante o hackathon (dry runs e execuções aprovadas).
Como funciona: troca as janelas do pyRevit (forms) por respostas da fila, troca __revit__ por um "shim" com a seleção
vinda dos parâmetros e conta as mudanças pelo evento DocumentChanged, tudo dentro de um TransactionGroup
(RollBack no dry run, Assimilate na execução real).
Limites: janelas WPF próprias (WPFWindow) não são suportadas.
"""
import sys
import traceback

import rqa_dryrun

from Autodesk.Revit.DB import ElementId, TransactionGroup
from System.Collections.Generic import List
from pyrevit import forms


class NeedInput(Exception):
    def __init__(self, kind, prompt):
        Exception.__init__(self, "{} sem resposta em params.answers: {}".format(kind, prompt))
        self.kind = kind
        self.prompt = prompt


class _Answers(object):
    def __init__(self, answers):
        self.queue = list(answers or [])
        self.asked = []

    def next(self, kind, prompt):
        self.asked.append({"kind": kind, "prompt": str(prompt)})
        if not self.queue:
            raise NeedInput(kind, prompt)
        return self.queue.pop(0)


class _Selection(object):
    def __init__(self, real, ids):
        self._real = real
        self._ids = ids

    def GetElementIds(self):
        if self._ids is None:
            return self._real.GetElementIds()
        return List[ElementId]([ElementId(int(i)) for i in self._ids])

    def __getattr__(self, name):
        return getattr(self._real, name)


class _UIDoc(object):
    def __init__(self, real, selection_ids):
        self._real = real
        self.Selection = _Selection(real.Selection, selection_ids)

    def __getattr__(self, name):
        return getattr(self._real, name)


class _RevitShim(object):
    """Substitui __revit__: mesma interface, mas com a seleção vinda dos parâmetros."""
    def __init__(self, uiapp, selection_ids):
        self._uiapp = uiapp
        self.ActiveUIDocument = _UIDoc(uiapp.ActiveUIDocument, selection_ids)

    def __getattr__(self, name):
        return getattr(self._uiapp, name)


def _patch_forms(answers):
    saved = {}

    def patch(owner, name, replacement):
        saved[(id(owner), name)] = (owner, name, getattr(owner, name))
        setattr(owner, name, replacement)

    def alert(msg, *args, **kwargs):
        answers.asked.append({"kind": "alert", "prompt": str(msg)})
        if kwargs.get("exitscript"):
            sys.exit(0)

    patch(forms, "alert", alert)
    patch(forms, "ask_for_string", lambda *a, **k: answers.next("ask_for_string", k.get("prompt", "")))
    patch(forms, "pick_folder", lambda *a, **k: answers.next("pick_folder", k.get("title", "")))
    patch(forms, "pick_file", lambda *a, **k: answers.next("pick_file", k.get("title", "")))

    def select_show(items, *a, **k):
        return answers.next("SelectFromList", k.get("title", ""))

    def switch_show(options, *a, **k):
        return answers.next("CommandSwitchWindow", k.get("message", ""))

    patch(forms.SelectFromList, "show", staticmethod(select_show))
    patch(forms.CommandSwitchWindow, "show", staticmethod(switch_show))
    return saved


def _restore(saved):
    for owner, name, original in saved.values():
        setattr(owner, name, original)


class _Capture(object):
    def __init__(self):
        self.lines = []

    def write(self, text):
        if text and text.strip():
            self.lines.append(text.rstrip())

    def flush(self):
        pass


def run_script(uiapp, source, params, flags, commit):
    """commit=False: dry run (rollback total). commit=True: execução real (um único item de desfazer)."""
    params = params or {}
    flags = flags or {}
    doc = uiapp.ActiveUIDocument.Document
    report = {"ok": False, "mock": False, "executed": True, "partial": False,
              "changes": [], "prompts": [], "log": [], "errors": []}

    if flags.get("dry_run") == "none":
        report["executed"] = False
        report["errors"].append("script sem suporte (WPF/programa externo).")
        return report
    if not commit and flags.get("unsafe_calls") and "rqa_dryrun" not in source:
        report["executed"] = False
        report["errors"].append(
            "o script faz ações que o rollback não desfaz ({}) e não usa rqa_dryrun.guard; dry run recusado por segurança.".format(
                ", ".join(flags["unsafe_calls"])))
        return report
    report["partial"] = bool(flags.get("unsafe_calls"))

    answers = _Answers(params.get("answers"))
    saved = _patch_forms(answers)
    changes = []

    def on_changed(sender, args):
        changes.append({
            "transaction": ", ".join(list(args.GetTransactionNames())),
            "added": len(list(args.GetAddedElementIds())),
            "modified": len(list(args.GetModifiedElementIds())),
            "deleted": len(list(args.GetDeletedElementIds())),
        })

    capture, old_stdout = _Capture(), sys.stdout
    tg = TransactionGroup(doc, "Revit QA " + ("execução" if commit else "dry run"))
    namespace = {"__name__": "__main__", "__file__": "<revit_qa_mcp>", "__revit__": _RevitShim(uiapp, params.get("selection"))}
    handler_attached = False
    try:
        uiapp.Application.DocumentChanged += on_changed
        handler_attached = True
        if not (commit and flags.get("no_group")):   # exportar: o Revit não exporta com um TransactionGroup aberto
            tg.Start()
        if not commit:
            rqa_dryrun.start()
        sys.stdout = capture
        try:
            exec(compile(source, "<revit_qa_mcp_script>", "exec"), namespace)
            report["ok"] = True
        except SystemExit:
            report["ok"] = True
        except NeedInput as exc:
            report["needs_input"] = {"kind": exc.kind, "prompt": exc.prompt}
            report["errors"].append(str(exc))
        except Exception:
            report["errors"].append(traceback.format_exc())
        finally:
            sys.stdout = old_stdout
    finally:
        if handler_attached:
            uiapp.Application.DocumentChanged -= on_changed
        skipped = rqa_dryrun.stop() if not commit else []
        _restore(saved)
        if tg.HasStarted():
            if commit and report["ok"]:
                tg.Assimilate()
            else:
                tg.RollBack()
    report["changes"] = changes
    report["prompts"] = answers.asked
    report["log"] = capture.lines[-200:]
    if skipped:
        report["skipped_actions"] = skipped
    return report
