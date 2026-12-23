# -*- coding: utf-8 -*-
"""Rascunho A."""
from Autodesk.Revit.DB import Transaction
t = Transaction(doc, "A")
t.Start()
t.Commit()
