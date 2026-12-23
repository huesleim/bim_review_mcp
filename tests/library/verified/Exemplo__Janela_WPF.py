# -*- coding: utf-8 -*-
"""Exporta pranchas por uma janela própria."""
from pyrevit import forms
class Janela(forms.WPFWindow):
    pass
Janela("janela.xaml").show_dialog()
