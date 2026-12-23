# -*- coding: utf-8 -*-
"""Recarrega vínculos por nome em uma pasta."""
from pyrevit import forms
pasta = forms.pick_folder()
for link in []:
    link.LoadFrom(pasta, None)
