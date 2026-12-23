# -*- coding: utf-8 -*-
"""Renumera em sequência as pranchas selecionadas, a partir de um número inicial."""
from Autodesk.Revit.DB import Transaction, ViewSheet
from pyrevit import forms

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document

sheets = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
sheets = [s for s in sheets if isinstance(s, ViewSheet)]
if not sheets:
    forms.alert("Selecione as pranchas no navegador de projeto.", exitscript=True)

first = forms.ask_for_string(
    prompt="Número da primeira prancha:",
    default="0001"
)
if not first or not first.isdigit():
    forms.alert("Informe só algarismos, por exemplo 0001.", exitscript=True)

t = Transaction(doc, "Renumerar pranchas")
t.Start()
try:
    # número provisório antes do definitivo: o Revit não aceita dois números iguais nem por um instante
    for sheet in sheets:
        sheet.SheetNumber = "tmp-{}".format(sheet.UniqueId)
    for i, sheet in enumerate(sheets):
        sheet.SheetNumber = str(int(first) + i).zfill(len(first))
    t.Commit()
except Exception:
    t.RollBack()
    raise
print("{} prancha(s) renumerada(s)".format(len(sheets)))
