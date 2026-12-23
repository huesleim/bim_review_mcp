# -*- coding: utf-8 -*-
"""revit-qa-mcp demo: abre o relatório com dados fictícios, sem Revit e sem Claude."""
import argparse
import shutil
import tempfile
import time
from pathlib import Path

from .config import DEFAULT_RULES, PROJECT_ROOT, Config
from .workflow import Workflow


def run_demo(argv=None):
    parser = argparse.ArgumentParser(prog="revit-qa-mcp demo", description="Relatório de QA com dados fictícios, sem Revit.")
    parser.add_argument("--save", metavar="ARQUIVO.html", help="só grava o relatório neste arquivo e sai")
    parser.add_argument("--no-browser", action="store_true", help="não abre o navegador")
    args = parser.parse_args(argv)
    tmp = Path(tempfile.mkdtemp(prefix="revit_qa_demo_"))
    try:
        library = tmp / "library"
        if (PROJECT_ROOT / "library").is_dir():
            shutil.copytree(PROJECT_ROOT / "library", library)     # cópia: a demonstração nunca altera a sua biblioteca
        wf = Workflow(Config(library_root=library, state_dir=tmp / "state", rules_path=DEFAULT_RULES, live_report=not args.save))
        try:
            out = wf.qa_report(open_browser=not (args.save or args.no_browser))
            for c in wf._load_last_qa()["coverage"]:
                print("{} {}: {} atende(m), {} não atende(m), {} não verificado(s)".format(
                    c["norm"], c["item"], c["pass"], c["fail"], c["unverified"]))
            if args.save:
                shutil.copy(out["report"], args.save)
                print("Relatório salvo em {}".format(args.save))
                return 0
            print("Relatório em {} (dados fictícios). Ctrl+C para encerrar.".format(out["url"] or out["report"]), flush=True)
            while out["live"]:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            wf.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0
