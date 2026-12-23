# -*- coding: utf-8 -*-
"""Configuração: overrides > variáveis de ambiente > config.json > padrões."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES = Path(__file__).with_name("data") / "example_rules.json"   # copie, ajuste e aponte REVIT_QA_RULES para a cópia


@dataclass
class Config:
    library_root: Path
    state_dir: Path
    rules_path: Path
    bridge: str = "mock"  # "mock" ou URL base, ex.: http://127.0.0.1:48884/revit_qa
    max_read_lines: int = 200
    max_findings_per_check: int = 10
    revit_version: int = 2025
    allow_mock_dry_runs: bool = False  # só para demonstração: aceita dry run "mock" nas pré-condições
    live_report: bool = True  # relatório servido em 127.0.0.1 com botão "Mostrar no Revit"; False = arquivo estático
    pyrevit_extensions: Path = None  # botões nativos do pyRevit (somente leitura), ids "pyrevit/..."
    buttons_root: Path = None  # pasta que contém RevitQATools.extension (botões publicados pelo revit-qa-mcp)


def load_config(overrides=None):
    overrides = overrides or {}
    data = {}
    cfg_path = Path(os.environ.get("REVIT_QA_CONFIG", PROJECT_ROOT / "config.json"))
    if cfg_path.is_file():
        data = json.loads(cfg_path.read_text(encoding="utf-8"))

    def pick(key, env, default):
        if key in overrides:
            return overrides[key]
        return os.environ.get(env) or data.get(key) or default

    # padrão True: não dá para usar pick() (ele trata False como "ausente")
    if "live_report" in overrides:
        live = overrides["live_report"]
    elif os.environ.get("REVIT_QA_LIVE_REPORT") is not None:
        live = os.environ["REVIT_QA_LIVE_REPORT"]
    else:
        live = data.get("live_report", True)

    appdata = os.environ.get("APPDATA")
    default_pyrevit = Path(appdata) / "pyRevit-Master" / "extensions" if appdata else None
    pyrevit = pick("pyrevit_extensions", "REVIT_QA_PYREVIT", default_pyrevit)
    buttons = pick("buttons_root", "REVIT_QA_BUTTONS", None)
    return Config(
        library_root=Path(pick("library_root", "REVIT_QA_LIBRARY", PROJECT_ROOT / "library")),
        state_dir=Path(pick("state_dir", "REVIT_QA_STATE", PROJECT_ROOT / ".revit_qa_state")),
        rules_path=Path(pick("rules_path", "REVIT_QA_RULES", DEFAULT_RULES)),
        bridge=pick("bridge", "REVIT_QA_BRIDGE", "mock"),
        max_read_lines=int(pick("max_read_lines", "REVIT_QA_MAX_READ_LINES", 200)),
        max_findings_per_check=int(pick("max_findings_per_check", "REVIT_QA_MAX_FINDINGS", 10)),
        revit_version=int(pick("revit_version", "REVIT_QA_REVIT_VERSION", 2025)),
        allow_mock_dry_runs=str(pick("allow_mock_dry_runs", "REVIT_QA_ALLOW_MOCK", False)).lower() in ("1", "true", "yes"),
        live_report=str(live).lower() not in ("0", "false", "no"),
        pyrevit_extensions=Path(pyrevit) if pyrevit else None,
        buttons_root=Path(buttons) if buttons else None,
    )
