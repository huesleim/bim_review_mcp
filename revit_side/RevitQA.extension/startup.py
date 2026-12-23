# -*- coding: utf-8 -*-
"""Rotas HTTP do pyRevit (Routes) usadas pelo servidor revit-qa-mcp.

Instalação: copie ESTE startup.py e a pasta lib/ para a sua extensão do pyRevit, ou use a pasta RevitQA.extension
inteira (scripts que usam rqa_dryrun precisam estar na mesma extensão). Se a extensão já tiver startup.py,
una os dois. Ative Routes em pyRevit > Settings > Routes e recarregue o pyRevit.
As rotas ficam em http://localhost:48884/revit_qa/...

As Routes do pyRevit não têm autenticação própria. Por isso todo POST exige o token de ~/.revit_qa_mcp/token (criado pelo
servidor revit-qa-mcp), que um site aberto no navegador não conhece; sem isso qualquer página poderia chamar /run e
executar código no Revit. Os módulos lib/rqa_*.py são recarregados a cada pedido: editar um deles vale na hora,
sem Reload do pyRevit (só mudanças neste startup.py pedem Reload).
A aprovação humana de mudanças é garantida pelo servidor MCP, não por aqui.
"""
import json
import os

import System
from Autodesk.Revit.DB import ElementId, View
from System.Collections.Generic import List
from pyrevit import routes

import rqa_headless
import rqa_marks
import rqa_projinfo
import rqa_snapshot

api = routes.API("revit_qa")


def _fresh():
    """Relê lib/rqa_*.py (o pyRevit só importa uma vez, no Reload)."""
    for module in (rqa_headless, rqa_marks, rqa_projinfo, rqa_snapshot):
        try:
            reload(module)  # noqa: F821 (builtin do IronPython 2.7)
        except Exception:
            pass


def _body(request):
    """O corpo pode chegar como dict já convertido ou como texto JSON, dependendo da versão do pyRevit."""
    data = getattr(request, "data", None)
    if isinstance(data, dict):
        return data
    if data:
        try:
            return json.loads(data)
        except Exception:
            pass
    return {}


def _eid(number):
    """ElementId a partir de número: Revit 2024+ usa Int64, versões antigas usam Int32."""
    try:
        return ElementId(System.Int64(int(number)))
    except Exception:
        return ElementId(int(number))


def _token_problem(body):
    """None se o pedido traz o token certo; senão, o motivo (o arquivo é relido a cada pedido, sem reiniciar nada)."""
    try:
        with open(os.path.join(os.path.expanduser("~"), ".revit_qa_mcp", "token")) as fh:
            expected = fh.read().strip()
    except Exception:
        expected = ""
    if not expected:
        return "token não encontrado em ~/.revit_qa_mcp/token: abra o servidor revit-qa-mcp (Claude) uma vez para criá-lo."
    if body.get("token") != expected:
        return "token inválido"
    return None


def _forbidden(message):
    return routes.make_response(data={"ok": False, "error": message}, status=403)


@api.route("/status", methods=["GET"])
def status(uiapp):
    uidoc = uiapp.ActiveUIDocument
    return routes.make_response(data={
        "connected": True, "mock": False,
        "revit_available": uidoc is not None,
        "document": uidoc.Document.Title if uidoc is not None else None,
        "version": uiapp.Application.VersionNumber,
    })


@api.route("/snapshot", methods=["POST"])
def snapshot(doc, request):
    problem = _token_problem(_body(request))
    if problem:
        return _forbidden(problem)
    _fresh()
    try:
        return routes.make_response(data=rqa_snapshot.collect(doc))
    except Exception as exc:
        return routes.make_response(data={"error": str(exc)}, status=500)


@api.route("/select", methods=["POST"])
def select(uiapp, request):
    """Leva o Revit até um achado: abre a vista (ou prancha/tabela) e seleciona os elementos. Não altera o modelo."""
    body = _body(request)
    problem = _token_problem(body)
    if problem:
        return _forbidden(problem)
    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    report = {"ok": True, "mock": False, "view": None, "selected": 0, "missing": 0, "notes": []}
    expected = body.get("document")
    if expected and expected != doc.Title:   # o relatório é de outro modelo: não mexe na tela
        return routes.make_response(data={"ok": False, "error": "o modelo aberto agora é '{}', mas o relatório é de '{}'. Peça um novo relatório.".format(doc.Title, expected)}, status=409)
    try:
        view_id = body.get("view_id")
        if view_id is not None:
            view = doc.GetElement(_eid(view_id))
            if isinstance(view, View):
                if uidoc.ActiveView.Id != view.Id:
                    uidoc.ActiveView = view
                report["view"] = view.Name
            else:
                report["notes"].append("vista {} não encontrada".format(view_id))

        found = []
        for number in body.get("ids") or []:
            element = doc.GetElement(_eid(number))
            if element is None:
                report["missing"] += 1
            elif not isinstance(element, View):  # vistas/pranchas não são selecionáveis; já foram abertas acima
                found.append(element.Id)
        uidoc.Selection.SetElementIds(List[ElementId](found))
        report["selected"] = len(found)
        if found:
            try:
                uidoc.ShowElements(List[ElementId](found))
            except Exception as exc:
                report["notes"].append("selecionou, mas não conseguiu enquadrar: {}".format(exc))
        return routes.make_response(data=report)
    except Exception as exc:
        report["ok"] = False
        report["notes"].append(str(exc))
        return routes.make_response(data=report, status=500)


@api.route("/set_project_info", methods=["POST"])
def set_project_info(uiapp, request):
    """Grava campos das Informações do Projeto. Só com o token e só no modelo de onde veio o relatório."""
    body = _body(request)
    problem = _token_problem(body)
    if problem:
        return _forbidden(problem)
    _fresh()
    doc = uiapp.ActiveUIDocument.Document
    if not body.get("document") or body.get("document") != doc.Title:
        return routes.make_response(data={"ok": False, "problems": ["o modelo aberto agora é '{}', diferente do relatório. Peça um novo relatório.".format(doc.Title)]}, status=409)
    try:
        return routes.make_response(data=rqa_projinfo.apply_changes(doc, body.get("changes") or []))
    except Exception as exc:
        return routes.make_response(data={"ok": False, "problems": [str(exc)]}, status=500)


@api.route("/mark", methods=["POST"])
def mark(uiapp, request):
    """Desenha as marcações NBR 9050 nas plantas que estão em prancha (só depois do clique em Aplicar no revit-qa-mcp)."""
    body = _body(request)
    problem = _token_problem(body)
    if problem:
        return _forbidden(problem)
    _fresh()
    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    if not body.get("document") or body.get("document") != doc.Title:
        return routes.make_response(data={"ok": False, "errors": ["o modelo aberto agora é '{}', diferente do relatório. Peça um novo relatório.".format(doc.Title)]}, status=409)
    try:
        report = rqa_marks.apply_marks(doc, body.get("marks") or [])
        if report.get("views"):
            try:
                uidoc.ActiveView = doc.GetElement(_eid(report["views"][0]["id"]))
            except Exception:
                pass
        return routes.make_response(data=report)
    except Exception as exc:
        return routes.make_response(data={"ok": False, "errors": [str(exc)]}, status=500)


@api.route("/dry_run", methods=["POST"])
def dry_run(uiapp, request):
    body = _body(request)
    problem = _token_problem(body)
    if problem:
        return _forbidden(problem)
    _fresh()
    try:
        report = rqa_headless.run_script(uiapp, body.get("source", ""), body.get("params"), body.get("flags"), commit=False)
        return routes.make_response(data=report)
    except Exception as exc:
        return routes.make_response(data={"ok": False, "errors": [str(exc)]}, status=500)


@api.route("/run", methods=["POST"])
def run(uiapp, request):
    body = _body(request)
    problem = _token_problem(body)
    if problem:
        return _forbidden(problem)
    _fresh()
    try:
        report = rqa_headless.run_script(uiapp, body.get("source", ""), body.get("params"), body.get("flags"), commit=True)
        return routes.make_response(data=report)
    except Exception as exc:
        return routes.make_response(data={"ok": False, "errors": [str(exc)]}, status=500)
