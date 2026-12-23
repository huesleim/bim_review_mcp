# -*- coding: utf-8 -*-
"""NBR 9050 (6.11.2.2) - Espelhar a maçaneta das portas selecionadas.

Vira as portas selecionadas. Por porta: hand = espelha a maçaneta (flipHand, abre para o mesmo ambiente);
facing = inverte o lado de abertura (flipFacing); both = os dois. A pergunta recebe 'id=modo, id=modo';
vazio = espelhar a maçaneta de todas. Uma única transação (Ctrl+Z desfaz tudo).
"""
from Autodesk.Revit.DB import BuiltInCategory, BuiltInParameter, FamilyInstance, Transaction
from pyrevit import forms

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document


def is_door(element):
    if not isinstance(element, FamilyInstance) or element.Category is None:
        return False
    return element.Category.BuiltInCategory == BuiltInCategory.OST_Doors


def label(door):
    mark = door.get_Parameter(BuiltInParameter.ALL_MODEL_MARK)
    return (mark.AsString() if mark is not None else None) or str(door.Id)


doors = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
doors = [d for d in doors if is_door(d)]
if not doors:
    forms.alert("Selecione as portas que devem ter a maçaneta espelhada.", exitscript=True)

raw = forms.ask_for_string(default="", prompt="Modo por porta (id=hand|facing|both, separados por vírgula). Vazio = espelhar a maçaneta:",
                           title="Virar portas (NBR 9050)") or ""
modes = {}
for part in raw.split(","):
    if "=" in part:
        key, value = part.split("=", 1)
        modes[key.strip()] = value.strip().lower()

done, skipped = [], []
t = Transaction(doc, "Virar portas (NBR 9050)")
t.Start()
try:
    for door in doors:
        mode = modes.get(str(door.Id.Value if hasattr(door.Id, "Value") else door.Id.IntegerValue), "hand")
        hand, facing = mode in ("hand", "both"), mode in ("facing", "both")
        if (hand and not door.CanFlipHand) or (facing and not door.CanFlipFacing):
            skipped.append(label(door))
            continue
        if hand:
            door.flipHand()
        if facing:
            door.flipFacing()
        done.append("{} ({})".format(label(door), mode))
    t.Commit()
except Exception:
    t.RollBack()
    raise

print("Portas viradas: {}".format(", ".join(done) or "nenhuma porta"))
if skipped:
    print("A família não permite virar: {}".format(", ".join(skipped)))
