# -*- coding: utf-8 -*-
"""Lógica das ferramentas (independente do MCP, para testar): propor, testar, aprovar-e-aplicar."""
import difflib
import json
import os
import re
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from .report import build_report
from .approvals import PID_RE, Store, _totals
from .bridge import BridgeError, make_bridge
from .checks import CHECKS, run_checks
from .library import Library, LibraryError, analyze_source, sha256_text
from .nbr9050 import NBR_CHECKS, plan_marks
from .project import build_project_info, project_facts, project_header, sheet_stage
from .rules import load_rules
from .staticcheck import check_source, summarize
from .viewer import ReportServer

NAME_RE = re.compile(r"^[\w\-. ]+\.py$")
MAX_DIFF_LINES = 120
BUTTON_EXT = "RevitQATools.extension"
BUTTON_TAB = "Revit QA.tab"
BUTTON_PANEL = "FERRAMENTAS TRIAGEM.panel"
BUTTON_MARK = ".revit_qa.json"   # só substitui botões que o próprio revit-qa-mcp criou
BUTTON_NAME_RE = re.compile(r"^[\w\- ]{2,40}$")
FLIP_SCRIPT = "drafts/NBR9050__Espelhar_macaneta_portas.py"


class WorkflowError(Exception):
    http_status = 422  # usado pelo servidor local do relatório


class StaleQA(WorkflowError):
    http_status = 409


def _compact_report(report):
    out = dict(report)
    out["changes"] = list(report.get("changes", []))[:40]
    if len(report.get("changes", [])) > 40:
        out["changes_omitted"] = len(report["changes"]) - 40
    out["log"] = list(report.get("log", []))[-30:]
    out["errors"] = list(report.get("errors", []))[:10]
    return out


class Workflow:
    def __init__(self, cfg, library=None, store=None, bridge=None, rules=None):
        self.cfg = cfg
        self.lib = library or Library(cfg.library_root, cfg.max_read_lines,
                                      external={"pyrevit": getattr(cfg, "pyrevit_extensions", None)})
        self.store = store or Store(cfg.state_dir)
        self.bridge = bridge or make_bridge(cfg.bridge)
        self.rules = rules or load_rules(cfg.rules_path)
        self._fixed_rules = rules is not None
        self.viewer = None

    def close(self):
        if self.viewer is not None:
            self.viewer.stop()
            self.viewer = None

    def _ensure_viewer(self):
        """Servidor local do relatório (sob demanda). Se não der para abrir a porta, o relatório vira arquivo estático."""
        if not self.cfg.live_report:
            return None
        if self.viewer is None:
            try:
                self.viewer = ReportServer(self).start()
            except OSError:
                return None
        return self.viewer

    # ------------------------------------------------------------ biblioteca
    def search_scripts(self, query="", status=None, limit=8):
        return self.lib.search(query, status, limit)

    def read_script(self, script_id, start=1, end=None):
        return self.lib.read(script_id, start, end)

    def static_check(self, script_id):
        src, _ = self.lib.source(script_id)
        findings = check_source(src, self.cfg.revit_version)
        shown = [f for f in findings if f["severity"] != "info"][:25]
        return {"id": script_id, "counts": summarize(findings), "findings": shown}

    # ------------------------------------------------------------ propor mudança
    def propose_change(self, script_id, edits=None, new_content=None, reason="", new_name=None):
        if bool(edits) == (new_content is not None):
            raise WorkflowError("informe exatamente um entre 'edits' (lista de {old,new}) e 'new_content'.")
        if new_name is not None and not NAME_RE.match(new_name):
            raise WorkflowError("new_name inválido (use só 'nome.py', sem pastas).")

        if self.lib.exists(script_id):
            base_src, _ = self.lib.source(script_id)
            status = script_id.split("/")[0]
            if status == "drafts" and not new_name:
                target = script_id
            else:
                name = new_name or self.lib.draft_name(script_id)
                target = "drafts/" + name
                if target != script_id and self.lib.exists(target):
                    raise WorkflowError("já existe o rascunho {}; edite-o diretamente (script_id='{}').".format(target, target))
        else:
            if new_content is None:
                raise WorkflowError("script não existe; para criar um novo use script_id='drafts/nome.py' com new_content.")
            if not script_id.startswith("drafts/"):
                raise WorkflowError("scripts novos só podem ser criados em drafts/.")
            if not NAME_RE.match(script_id.split("/", 1)[1]):
                raise WorkflowError("nome de arquivo inválido.")
            base_src, target = "", script_id

        new_src = base_src
        if edits:
            for i, edit in enumerate(edits, 1):
                old, new = edit.get("old"), edit.get("new")
                if not old or new is None:
                    raise WorkflowError("edit {}: precisa de 'old' (não vazio) e 'new'.".format(i))
                n = new_src.count(old)
                if n != 1:
                    raise WorkflowError("edit {}: o trecho 'old' aparece {}x (precisa aparecer exatamente 1x); amplie o contexto.".format(i, n))
                new_src = new_src.replace(old, new)
        else:
            new_src = new_content.replace("\r\n", "\n")
        if new_src == base_src:
            raise WorkflowError("a mudança não altera nada.")

        base_findings = {(f["rule"], f["message"]) for f in check_source(base_src, self.cfg.revit_version)}
        findings = check_source(new_src, self.cfg.revit_version)
        new_findings = [f for f in findings if (f["rule"], f["message"]) not in base_findings]

        diff_lines = list(difflib.unified_diff(base_src.split("\n"), new_src.split("\n"),
                                               fromfile=script_id, tofile=target, lineterm="", n=2))
        diff_text = "\n".join(diff_lines)
        target_sha = self.lib.source(target)[1] if self.lib.exists(target) else None

        warnings = []
        if any(f["severity"] == "error" for f in new_findings):
            warnings.append("a mudança introduz erros na checagem estática")
        payload = {"target_id": target, "base_sha": target_sha, "new_content": new_src,
                   "derived_from": script_id, "reason": reason}
        p = self.store.create("save_script", payload,
                              "Salvar rascunho {} (a partir de {}): {}".format(target, script_id, reason or "sem motivo informado"),
                              diff=diff_text, static={"new": new_findings, "counts": summarize(findings)}, warnings=warnings)
        return {
            "proposal_id": p["id"], "target": target,
            "diff": "\n".join(diff_lines[:MAX_DIFF_LINES]),
            "diff_truncated": len(diff_lines) > MAX_DIFF_LINES,
            "static_new": new_findings[:15], "static_counts": summarize(findings),
            "next": "Rode dry_run('{0}') para testar a proposta; depois review_proposal('{0}'): o usuário aprova clicando em Aplicar.".format(p["id"]),
        }

    # ------------------------------------------------------------ dry run
    def dry_run(self, ref, params=None, force=False):
        params = params or {}
        proposal = None
        if PID_RE.match(ref):
            proposal = self.store.get(ref)
            if proposal["action"] != "save_script":
                raise WorkflowError("dry_run de proposta só vale para propostas de script (save_script).")
            source = proposal["payload"]["new_content"]
            label = proposal["payload"]["target_id"]
        else:
            source, _ = self.lib.source(ref)
            label = ref
        sha = sha256_text(source)
        info = analyze_source(source)
        findings = check_source(source, self.cfg.revit_version)
        errors = [f for f in findings if f["severity"] == "error"]
        if errors and not force:
            return {"ok": False, "stage": "static", "script": label,
                    "message": "checagem estática encontrou erros; corrija antes do dry run (ou use force=true).",
                    "errors": errors[:10]}
        if info["dry_run"] == "none":
            return {"ok": False, "stage": "unsupported", "script": label,
                    "message": "dry run não suportado (janela WPF ou programa externo). Use revisão de diff e execução aprovada."}
        flags = {"headless": info["headless"], "dry_run": info["dry_run"], "unsafe_calls": info["unsafe_calls"],
                 "interactive_calls": info["form_calls"], "uses_selection": info["uses_selection"]}
        report = self.bridge.dry_run(source, params, flags)
        report = _compact_report(report)
        report["script"] = label
        report["scope"] = info["dry_run"]
        self.store.record_dry_run(sha, params, report)
        if proposal:
            self.store.set_dry_run(proposal["id"], {"ok": report.get("ok"), "mock": report.get("mock", False),
                                                    "partial": report.get("partial", False),
                                                    "changes": len(report.get("changes", [])),
                                                    "totals": _totals(report.get("changes")),
                                                    "log": [str(x)[:200] for x in (report.get("log") or [])[-8:]]})
        return report

    # ------------------------------------------------------------ rodar no modelo / promover
    def propose_run(self, script_id, params=None, reason=""):
        return self._run_proposal(script_id, params, reason)

    def _run_proposal(self, script_id, params=None, reason="", summary=None, show_script=False, after=None, extra=None):
        """Proposta de executar um script da biblioteca no modelo aberto. show_script: o card mostra o código.
        after='requalify': refaz o QA e as marcações depois de aplicar."""
        params = params or {}
        if script_id.startswith("reference/") or self.lib.is_external(script_id):
            raise WorkflowError("scripts de reference/ e botões nativos do pyRevit não rodam por aqui; use o botão no Revit ou crie uma cópia em drafts/.")
        src, sha = self.lib.source(script_id)
        info = analyze_source(src)
        dr = self.store.find_dry_run(sha, params)
        warnings = []
        if script_id.startswith("drafts/"):
            warnings.append("rascunho NÃO verificado")
        if info["dry_run"] == "none":
            warnings.append("dry run impossível para este script (WPF/programa externo); revise o código")
        elif dr is None:
            warnings.append("nenhum dry run registrado para esta versão e estes parâmetros")
        elif dr["mock"]:
            warnings.append("o dry run foi MOCK: nada foi realmente executado")
        elif not dr["ok"]:
            warnings.append("o último dry run FALHOU")
        elif dr["partial"]:
            warnings.append("dry run parcial: ações não reversíveis ({}) só foram simuladas".format(", ".join(info["unsafe_calls"]) or "n/d"))
        errors = [f for f in check_source(src, self.cfg.revit_version) if f["severity"] == "error"]
        if errors:
            warnings.append("{} erro(s) de checagem estática".format(len(errors)))
        payload = {"script_id": script_id, "sha": sha, "params": params,
                   "dry_run": ({k: dr[k] for k in ("ok", "mock", "partial", "ts", "totals", "log") if k in dr} if dr else None)}
        if after:
            payload["after"] = after
        if extra:
            payload.update(extra)
        p = self.store.create("run_on_model", payload,
                              summary or "Executar {} no modelo aberto, params={}: {}".format(script_id, params, reason or "sem motivo informado"),
                              diff=src if show_script else "", warnings=warnings)
        return {"proposal_id": p["id"], "warnings": warnings,
                "next": "Mostre o card com review_proposal('{}'); o usuário aprova clicando em Aplicar.".format(p["id"])}

    def propose_promote(self, script_id, reason=""):
        if not script_id.startswith("drafts/"):
            raise WorkflowError("só rascunhos (drafts/) podem ser promovidos.")
        src, sha = self.lib.source(script_id)
        info = analyze_source(src)
        errors = [f for f in check_source(src, self.cfg.revit_version) if f["severity"] == "error"]
        if errors:
            raise WorkflowError("o script tem {} erro(s) na checagem estática; corrija antes de promover.".format(len(errors)))
        dest = "verified/" + script_id.split("/", 1)[1]
        if self.lib.exists(dest):
            raise WorkflowError("já existe {}.".format(dest))
        warnings = []
        if info["dry_run"] == "none":
            warnings.append("sem dry run possível; promoção por decisão manual")
        else:
            dr = self.store.find_dry_run(sha, any_params=True)
            if dr is None or not dr["ok"]:
                raise WorkflowError("promover exige um dry run bem-sucedido desta versão exata (rode dry_run antes).")
            if dr["mock"] and not self.cfg.allow_mock_dry_runs:
                raise WorkflowError("o único dry run é MOCK (nada executado); rode com um Revit real.")
            if dr["mock"]:
                warnings.append("dry run MOCK aceito por configuração de demonstração")
            if dr["partial"]:
                warnings.append("dry run parcial")
        p = self.store.create("promote", {"script_id": script_id, "dest_id": dest, "sha": sha},
                              "Promover {} -> {}: {}".format(script_id, dest, reason or "sem motivo informado"), warnings=warnings)
        return {"proposal_id": p["id"], "warnings": warnings,
                "next": "Mostre o card com review_proposal('{}'); o usuário aprova clicando em Aplicar.".format(p["id"])}

    # ------------------------------------------------------------ publicar como botão (FERRAMENTAS TRIAGEM)
    def _button_dir(self, title):
        if not self.cfg.buttons_root:
            raise WorkflowError("pasta dos botões não configurada (REVIT_QA_BUTTONS = pasta onde fica a extensão {}).".format(BUTTON_EXT))
        if not isinstance(title, str) or not BUTTON_NAME_RE.match(title.strip()):
            raise WorkflowError("nome do botão inválido: use 2 a 40 letras, números, espaço, '-' ou '_'.")
        return Path(self.cfg.buttons_root) / BUTTON_EXT / BUTTON_TAB / BUTTON_PANEL / (title.strip() + ".pushbutton")

    def propose_button(self, script_id, title, tooltip="", reason=""):
        """Ferramenta aprovada para uso, mas ainda sem revisão de código: vira botão na aba Revit QA > FERRAMENTAS TRIAGEM."""
        if not (script_id.startswith("drafts/") or script_id.startswith("verified/")):
            raise WorkflowError("só scripts de drafts/ ou verified/ viram botão.")
        src, sha = self.lib.source(script_id)
        errors = [f for f in check_source(src, self.cfg.revit_version) if f["severity"] == "error"]
        if errors:
            raise WorkflowError("o script tem {} erro(s) na checagem estática; corrija antes de publicar.".format(len(errors)))
        folder = self._button_dir(title)
        warnings = ["ferramenta de TRIAGEM: código ainda não revisado"]
        info = analyze_source(src)
        if info["dry_run"] == "none":
            warnings.append("sem dry run possível; publicação por decisão manual")
        else:
            dr = self.store.find_dry_run(sha, any_params=True)
            if dr is None or not dr["ok"]:
                raise WorkflowError("publicar exige um dry run bem-sucedido desta versão exata (rode dry_run antes).")
            if dr["mock"] and not self.cfg.allow_mock_dry_runs:
                raise WorkflowError("o único dry run é MOCK (nada executado); rode com um Revit real.")
            if dr["mock"]:
                warnings.append("dry run MOCK aceito por configuração de demonstração")
        if (folder / "script.py").exists():
            if not (folder / BUTTON_MARK).is_file():
                raise WorkflowError("já existe um botão '{}' que não foi criado pelo revit-qa-mcp; escolha outro nome.".format(title))
            warnings.append("substitui o botão '{}' que já existe".format(title))
        payload = {"script_id": script_id, "sha": sha, "title": title.strip(), "tooltip": (tooltip or "")[:300],
                   "folder": str(folder)}
        p = self.store.create("publish_button", payload,
                              "Publicar {} como botão '{}' em Revit QA > FERRAMENTAS TRIAGEM: {}".format(
                                  script_id, title.strip(), reason or "sem motivo informado"), warnings=warnings)
        return {"proposal_id": p["id"], "warnings": warnings, "folder": str(folder),
                "next": "Mostre o card com review_proposal('{}'); depois do clique, peça ao usuário para recarregar o pyRevit (botão Reload).".format(p["id"])}

    def _write_button(self, payload, src):
        folder = Path(payload["folder"])
        if folder != self._button_dir(payload["title"]):
            raise WorkflowError("pasta do botão mudou desde a proposta.")
        folder.mkdir(parents=True, exist_ok=True)
        header = ("# -*- coding: utf-8 -*-\n# FERRAMENTA DE TRIAGEM (revit-qa-mcp): aprovada para uso, código ainda não revisado.\n"
                  "# Origem: {} (sha {}). Não edite aqui: edite na biblioteca e publique de novo.\n").format(payload["script_id"], payload["sha"][:12])
        body = src[src.index("\n") + 1:] if src.startswith("# -*- coding") else src
        Library._write_atomic(folder / "script.py", header + body)
        tooltip = (payload.get("tooltip") or "Ferramenta criada pelo Revit QA (triagem).").replace("\n", " ")
        Library._write_atomic(folder / "bundle.yaml", "title: {}\ntooltip: |\n  {}\n  TRIAGEM: código ainda não revisado.\nauthor: revit-qa-mcp\n".format(
            json.dumps(payload["title"], ensure_ascii=False), tooltip))
        Library._write_atomic(folder / BUTTON_MARK, json.dumps({"script_id": payload["script_id"], "sha": payload["sha"],
                                                                "published": datetime.now().isoformat(timespec="seconds")}))
        return {"button": payload["title"], "folder": str(folder), "next": "Recarregue o pyRevit (Reload) para o botão aparecer."}

    # ------------------------------------------------------------ marcar NBR 9050 na planta
    def propose_marks(self, run=None):
        """Proposta para desenhar no Revit as ocorrências NBR 9050 do último QA (linhas vermelhas + nº do achado, nas pranchas)."""
        data = self._load_last_qa()
        self._check_run(data, run)
        marks = plan_marks(data["findings"])
        if not marks:
            raise WorkflowError("o último QA não tem ocorrências NBR 9050 com local na planta para marcar.")
        title = (data.get("project") or {}).get("title")
        if not title:
            raise WorkflowError("o QA não sabe de qual modelo veio; rode o QA de novo.")
        levels = sorted({m["level"] for m in marks})
        counts = {}
        for f in data["findings"]:
            if f["check"] in NBR_CHECKS and any(it.get("geom") for it in f.get("items") or []):
                counts[f["check"]] = counts.get(f["check"], 0) + (f.get("count") or 1)
        what = ", ".join("{} {}".format(n, {"door_clearance": "porta(s) sem espaço na maçaneta", "door_width": "porta(s) estreita(s)",
                                             "turning_circle": "ambiente(s) sem giro",
                                             "ramp_slope": "rampa(s) inclinada(s) demais"}.get(k, k)) for k, n in sorted(counts.items()))
        p = self.store.create("mark_plan", {"marks": marks, "document": title, "run": str(data["epoch"])},
                              "Marcar nas pranchas (NBR 9050): {}. Linhas, cotas e textos em vermelho nas plantas de {} que estão em prancha, num grupo de detalhe 'ANÁLISE NBR9050 - <data hora>'; cada marca leva só o nº do achado do relatório.".format(
                                  what, ", ".join(levels)),
                              warnings=["altera as plantas que estão nas pranchas (entrega)", "grupos 'ANÁLISE NBR9050 - …' anteriores são apagados (vale só o último QA)"])
        return {"proposal_id": p["id"], "marks": len(marks), "levels": levels,
                "next": "Mostre o card com review_proposal('{}'); o usuário aprova clicando em Aplicar.".format(p["id"])}

    # ------------------------------------------------------------ achados: número '5', '05', '#5' ou '5.2'
    def _find(self, data, finding, occurrence=None):
        text = str(finding if finding is not None else "").strip().upper().lstrip("#F").strip()
        m = re.fullmatch(r"0*(\d+)(?:\.(\d+))?", text)
        if not m:
            raise WorkflowError("use o número de um achado do último QA, por exemplo '3' ou '3.2'.")
        fid = m.group(1)
        entry = next((f for f in data["findings"] if str(f["id"]).lstrip("0") == fid), None)
        if entry is None:
            raise WorkflowError("o achado {} não existe no último QA ({} achados).".format(fid, len(data["findings"])))
        occ = int(m.group(2)) - 1 if m.group(2) else (occurrence - 1 if occurrence else None)
        if occ is not None and not 0 <= occ < len(entry.get("items") or []):
            raise WorkflowError("o achado {} não tem a ocorrência {}.".format(fid, occ + 1))
        return entry, occ

    # ------------------------------------------------------------ NBR 9050: espelhar a maçaneta
    def propose_door_fix(self, finding, occurrence=None):
        """Confere, porta a porta, se espelhar a maçaneta resolve o achado de maçaneta; para as que resolvem: dry run do
        script da biblioteca, seleciona as portas no Revit e cria UMA proposta (card com o script)."""
        data = self._load_last_qa()
        entry, occ = self._find(data, finding, occurrence)
        if entry["check"] != "door_clearance":
            raise WorkflowError("o achado {} não é de espaço livre junto à maçaneta; espelhar a porta não se aplica.".format(entry["id"]))
        items = entry.get("items") or []
        picked = [(i, items[i]) for i in ([occ] if occ is not None else range(len(items)))]

        def tag(i):
            return "{}.{}".format(entry["id"], i + 1) if len(items) > 1 else str(entry["id"])
        good, bad, unknown = [], [], []
        for i, it in picked:
            flip = it.get("flip")
            row = {"tag": tag(i), "door": it.get("subject"), "door_id": it.get("door_id") or (it.get("ids") or [None])[0]}
            if flip is None:
                unknown.append(dict(row, why="o QA não mediu o outro batente (atualize rqa_snapshot.py no Revit e rode o QA de novo)"))
            elif flip.get("resolves"):
                good.append(dict(row, why=flip.get("why"), mode=flip.get("mode") or "hand", action=flip.get("action")))
            else:
                bad.append(dict(row, why=flip.get("why")))
        out = {"finding": entry["id"], "level": entry.get("level"), "resolves": good, "does_not_resolve": bad + unknown}
        if not good:
            out["answer"] = "Não: virar a porta não resolve {}.".format("esta porta" if len(picked) == 1 else "nenhuma destas portas")
            return out
        out["answer"] = ("Sim, para todas." if not (bad or unknown) else
                         "Resolve {} de {} porta(s); {} continua(m) sem espaço.".format(len(good), len(picked), ", ".join(b["tag"] for b in bad + unknown)))
        ids = [g["door_id"] for g in good]
        params = {"selection": ids, "answers": [", ".join("{}={}".format(g["door_id"], g["mode"]) for g in good)]}
        dr = self.dry_run(FLIP_SCRIPT, params)
        out["dry_run"] = {"ok": dr.get("ok"), "mock": dr.get("mock", False), "totals": _totals(dr.get("changes")),
                          "log": dr.get("log", [])[-5:], "errors": dr.get("errors", [])[:2]}
        if not dr.get("ok"):
            out["error"] = "o teste a seco do script falhou; nada foi proposto."
            return out
        try:
            out["revit"] = self.bridge.select(ids, entry.get("view_id"), (data.get("project") or {}).get("title"))
        except BridgeError as exc:
            out["revit"] = {"ok": False, "error": str(exc)}
        doors = "; ".join("{} ({}): {}".format(g["door"], g["tag"], g.get("action") or "espelhar a maçaneta") for g in good)
        summary = ("Virar {} porta(s) para ter o espaço livre da NBR 9050 (6.11.2.2): {}. Script da biblioteca: {}. "
                   "Depois de aplicar, o QA e as marcações na prancha são refeitos.").format(len(good), doors, FLIP_SCRIPT)
        prop = self._run_proposal(FLIP_SCRIPT, params, summary=summary, show_script=True, after="requalify")
        out.update({"proposal_id": prop["proposal_id"], "warnings": prop["warnings"], "script_id": FLIP_SCRIPT,
                    "next": "Mostre o card com review_proposal('{}'); as portas já estão selecionadas no Revit.".format(prop["proposal_id"])})
        return out

    def _after_model_change(self, mode):
        """Depois de alterar o modelo: refaz o QA (mesmas checagens) e, em 'requalify', redesenha as marcações se havia."""
        try:
            old = self._load_last_qa()
        except WorkflowError:
            old = None
        data, _ = self._run_qa(old.get("ran") if old else None)
        info = {"qa_errors": sum(1 for f in data["findings"] if f.get("category") == "erro"),
                "qa_occurrences": sum((f.get("count") or 1) for f in data["findings"] if f.get("category") == "erro")}
        if mode == "requalify" and old and old.get("marked"):
            try:
                res = self.bridge.mark(plan_marks(data["findings"]), (data.get("project") or {}).get("title"))
                if res.get("ok"):
                    self._remember_marks(str(data["epoch"]), res)
                    info["remarked"] = len(res.get("views") or [])
            except BridgeError as exc:
                info["remark_error"] = str(exc)
        self._publish(data)
        return info

    # ------------------------------------------------------------ aplicar
    def apply(self, proposal_id):
        p = self.store.verify_approved(proposal_id)
        payload, action = p["payload"], p["action"]
        try:
            if action == "save_script":
                target = payload["target_id"]
                if not target.startswith("drafts/"):
                    raise WorkflowError("save_script só grava em drafts/.")
                if self.lib.exists(target):
                    if self.lib.source(target)[1] != payload["base_sha"]:
                        return self._stale(proposal_id, "o rascunho mudou depois da proposta; refaça a proposta.")
                elif payload["base_sha"] is not None:
                    return self._stale(proposal_id, "o rascunho sumiu depois da proposta.")
                self.lib.write_source(target, payload["new_content"])
                self.lib.set_meta(target, origin="claude", derived_from=payload["derived_from"], reason=payload["reason"])
                result = {"saved": target, "sha": sha256_text(payload["new_content"])[:12]}
            elif action == "promote":
                src, sha = self.lib.source(payload["script_id"])
                if sha != payload["sha"]:
                    return self._stale(proposal_id, "o rascunho mudou depois da proposta.")
                if self.lib.exists(payload["dest_id"]):
                    raise WorkflowError("destino já existe.")
                self.lib.write_source(payload["dest_id"], src)
                self.lib.delete(payload["script_id"])
                self.lib.move_meta(payload["script_id"], payload["dest_id"], promoted_from=payload["script_id"])
                result = {"promoted": payload["dest_id"]}
            elif action == "publish_button":
                src, sha = self.lib.source(payload["script_id"])
                if sha != payload["sha"]:
                    return self._stale(proposal_id, "o script mudou depois da proposta.")
                result = self._write_button(payload, src)
            elif action == "mark_plan":
                result = self.bridge.mark(payload["marks"], payload["document"])
                if not result.get("ok"):
                    self.store.mark(proposal_id, "failed", result)
                    return {"proposal_id": proposal_id, "status": "failed", "result": result}
                self._remember_marks(payload.get("run"), result)
            elif action == "run_on_model":
                src, sha = self.lib.source(payload["script_id"])
                if sha != payload["sha"]:
                    return self._stale(proposal_id, "o script mudou depois da proposta.")
                info = analyze_source(src)
                flags = {"headless": info["headless"], "dry_run": info["dry_run"], "unsafe_calls": info["unsafe_calls"],
                         "interactive_calls": info["form_calls"], "uses_selection": info["uses_selection"]}
                report = _compact_report(self.bridge.run(src, payload["params"], flags))
                result = report
                if not report.get("ok"):
                    self.store.mark(proposal_id, "failed", result)
                    return {"proposal_id": proposal_id, "status": "failed", "result": result}
                if payload.get("after"):
                    try:
                        result["after"] = self._after_model_change(payload["after"])
                    except (BridgeError, WorkflowError) as exc:
                        result["after"] = {"error": str(exc)}
            else:
                raise WorkflowError("ação desconhecida: {}".format(action))
        except (BridgeError, WorkflowError, LibraryError) as exc:
            self.store.mark(proposal_id, "failed", {"error": str(exc)})
            raise
        self.store.mark(proposal_id, "applied", result)
        return {"proposal_id": proposal_id, "status": "applied", "result": result}

    def _stale(self, pid, reason):
        self.store.mark(pid, "stale", {"reason": reason})
        return {"proposal_id": pid, "status": "stale", "reason": reason}

    # ------------------------------------------------------------ card de aprovação (clique do usuário no chat)
    def review_card(self, pid):
        """Dados do card. Tudo vem da proposta e do dry run gravados pelo servidor, nunca de texto escrito pelo modelo."""
        p = self.store.get(pid)
        dr = p.get("dry_run") or (p["payload"].get("dry_run") if isinstance(p.get("payload"), dict) else None) or {}
        blocked = None
        if p["status"] != "proposed":
            blocked = "Esta proposta já está '{}'.".format(p["status"])
        elif p["action"] == "run_on_model" and not (dr.get("ok") and not dr.get("mock")):
            blocked = "Sem teste a seco bem-sucedido (real) desta versão; rode o teste a seco antes."
        elif p["action"] == "save_script" and dr and dr.get("ok") is False:
            blocked = "O teste a seco falhou; corrija o script antes."
        payload = p["payload"] if isinstance(p.get("payload"), dict) else {}
        script = payload.get("script_id")
        return {"proposal_id": p["id"], "action": p["action"], "status": p["status"], "summary": p["summary"],
                "warnings": p["warnings"], "totals": dr.get("totals"), "log": dr.get("log") or [],
                "diff": "\n".join((p.get("diff") or "").split("\n")[:80]) or None,
                "script": script, "checks": payload.get("checks"),
                "can_apply": blocked is None, "blocked": blocked}

    def approve_from_card(self, pid):
        """Chamado só pelo botão do card (ferramenta visível apenas ao app). Aprova e aplica de uma vez."""
        card = self.review_card(pid)
        if not card["can_apply"]:
            raise WorkflowError(card["blocked"])
        self.store.approve(pid)
        self.store.log("approved_by_card", id=pid)
        res = self.apply(pid)
        result = res.get("result") or {}
        ok = res.get("status") == "applied"
        if res.get("status") == "stale":
            msg = "Não aplicado: " + res.get("reason", "o conteúdo mudou depois da proposta.")
        elif ok and card["action"] == "mark_plan":
            if result.get("mock"):
                msg = result.get("note") or "Demonstração: nada foi desenhado."
            elif result.get("views"):
                where = "; ".join("{} (prancha {})".format(v["name"], v.get("sheet") or "?") for v in result["views"])
                msg = "Marcado no Revit: {} elemento(s) em {}.".format(result.get("created", 0), where)
            else:
                msg = "Nada marcado: " + ("; ".join(result.get("skipped") or []) or "nenhuma planta em prancha.")
            if result.get("errors"):
                msg += " {} marcação(ões) falharam: {}".format(len(result["errors"]), "; ".join(result["errors"][:2]))
        elif ok and card["action"] == "publish_button":
            msg = "Botão '{}' publicado em Revit QA > FERRAMENTAS TRIAGEM. Recarregue o pyRevit (Reload) para ele aparecer.".format(result.get("button"))
        elif ok and isinstance(result, dict) and "changes" in result:
            t = _totals(result.get("changes"))
            msg = "Aplicado no modelo: {} criados, {} alterados, {} apagados.".format(t["added"], t["modified"], t["deleted"])
            after = result.get("after") or {}
            if "qa_errors" in after:
                msg += " Relatório atualizado: {} ocorrência(s) de erro restante(s).".format(after["qa_occurrences"])
                if after.get("remarked"):
                    msg += " Marcações na prancha refeitas."
            elif after.get("error"):
                msg += " (Não consegui atualizar o relatório: {})".format(after["error"])
        elif ok:
            msg = "Aplicado: " + ", ".join("{}={}".format(k, v) for k, v in result.items())
        else:
            msg = "Falhou ao aplicar; o modelo não foi alterado." if res.get("status") == "failed" else "Não aplicado."
        log = [str(x)[:200] for x in (result.get("log") or [])[-8:]] if isinstance(result, dict) else []
        return {"ok": ok, "status": res.get("status"), "message": msg, "log": log,
                "notify": "Cliquei em Aplicar no card da proposta {}. {}".format(pid, msg)}

    def pending_cards(self, limit=10):
        """Propostas esperando o clique, para o painel 'Aprovações' do relatório."""
        return [self.review_card(p["id"]) for p in self.store.list("proposed", limit)]

    def reject_from_card(self, pid):
        self.store.reject(pid)
        return {"ok": True, "status": "rejected", "message": "Cancelado. Nada foi alterado.",
                "notify": "Cancelei a proposta {} no card. Nada foi alterado.".format(pid)}

    # ------------------------------------------------------------ propostas
    def list_proposals(self, status=None):
        return self.store.list(status)

    def get_proposal(self, pid):
        p = self.store.get(pid)
        return {"id": p["id"], "action": p["action"], "status": p["status"], "summary": p["summary"],
                "warnings": p["warnings"], "dry_run": p["dry_run"], "static": p["static"],
                "diff": "\n".join(p["diff"].split("\n")[:MAX_DIFF_LINES]), "result": p["result"]}

    # ------------------------------------------------------------ QA
    @property
    def _last_qa_path(self):
        return self.store.root / "last_qa.json"

    def _run_qa(self, checks):
        """Roda o QA, guarda TODOS os achados (numerados 1, 2, 3...) para show_in_revit e para o relatório."""
        if not self._fixed_rules:   # relê example_rules.json a cada QA: editar a regra vale sem reiniciar
            self.rules = load_rules(self.cfg.rules_path)
        snap = self.bridge.snapshot()
        try:
            result = run_checks(snap, self.rules, checks, max_per_check=self.cfg.max_findings_per_check)
        except ValueError as exc:
            raise WorkflowError(str(exc))
        data = {
            "epoch": time.time(),
            "generated": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "source": "mock" if snap.get("mock") else "revit",
            "project": snap.get("project", {}),
            "levels": snap.get("levels", []),
            "sheets": [{"number": sh.get("number"), "name": sh.get("name"), "group": sh.get("group"), "revision": sh.get("revision") or "",
                        "stage": sheet_stage(sh.get("group"), self.rules)}
                       for sh in snap.get("sheets", [])],
            "header": project_header(snap),
            "facts": project_facts(snap, self.rules),
            "stage_labels": self.rules.get("stage_labels") or {},
            "info": self._project_info(snap),
            "ran": result["ran"],
            "summary": result["summary"],
            "coverage": result["coverage"],
            "findings": result["all_findings"],
            "checked": {"doors": len(snap.get("doors") or []), "rooms": len(snap.get("rooms") or []),
                        "sheets": len(snap.get("sheets") or []), "notes": (snap.get("collect_notes") or [])[:5]},
        }
        self._save_last_qa(data)
        return data, result

    def _save_last_qa(self, data):
        tmp = self._last_qa_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._last_qa_path)

    def _publish(self, data):
        """Atualiza a página ao vivo (ela se recarrega sozinha). Devolve o viewer ou None."""
        viewer = self._ensure_viewer()
        if viewer is not None:
            viewer.set_report(build_report(data, {"token": viewer.token, "run": str(data["epoch"])}))
        return viewer

    def _remember_marks(self, run, result):
        """Guarda no último QA onde as marcas foram desenhadas, para o relatório mostrar 'marcado na prancha X'."""
        try:
            data = self._load_last_qa()
        except WorkflowError:
            return
        if run is not None and str(run) != str(data["epoch"]):
            return
        data["marked"] = {"when": datetime.now().strftime("%d/%m/%Y %H:%M"), "views": result.get("views") or [],
                          "skipped": result.get("skipped") or []}
        self._save_last_qa(data)
        self._publish(data)

    def _project_info(self, snap):
        try:
            return build_project_info(snap, self.rules)
        except Exception as exc:  # a aba Projeto nunca derruba o QA
            return {"model": {}, "points": [{"title": "Aba Projeto incompleta", "level": "apontamento", "why": type(exc).__name__}]}

    def _load_last_qa(self):
        if not self._last_qa_path.is_file():
            raise WorkflowError("ainda não há QA: rode qa_check ou qa_report primeiro.")
        return json.loads(self._last_qa_path.read_text(encoding="utf-8"))

    @staticmethod
    def _severity_totals(summary):
        """Soma erros/avisos/infos de todas as checagens (não confundir com approvals._totals, que soma mudanças do dry run)."""
        totals = {"error": 0, "warn": 0, "info": 0}
        for counts in summary.values():
            for sev, n in counts.items():
                totals[sev] += n
        return totals

    def qa_check(self, checks=None):
        data, result = self._run_qa(checks)
        slim = [{k: f.get(k) for k in ("id", "category", "check", "severity", "message", "sheet", "level", "count")} for f in result["findings"]]
        return {
            "ran": result["ran"], "summary": result["summary"], "totals": self._severity_totals(result["summary"]),
            "norms": [{k: c[k] for k in ("check", "norm", "item", "limit", "pass", "fail", "unverified")} for c in data["coverage"]],
            "findings": slim, "omitted": result["omitted"], "checked": data["checked"],
            "source": "mock (dados de demonstração)" if data["source"] == "mock" else "revit",
            "hint": "Cada achado tem um número (1, 2, 3...). show_in_revit(finding='3') abre o local no Revit; qa_report gera o relatório visual.",
        }

    def qa_report(self, checks=None, open_browser=False):
        data, _ = self._run_qa(checks)
        folder = self.store.root / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        html = build_report(data)
        path = folder / "qa_{}.html".format(datetime.now().strftime("%Y%m%d_%H%M%S"))
        path.write_text(html, encoding="utf-8")
        (folder / "latest.html").write_text(html, encoding="utf-8")
        viewer = self._publish(data)
        target = viewer.url if viewer is not None else path.as_uri()
        opened = False
        if open_browser and not (viewer is not None and viewer.page_open):   # página já aberta: ela se atualiza sozinha
            try:
                opened = bool(webbrowser.open(target))
            except Exception:
                opened = False
        totals = self._severity_totals(data["summary"])
        verdict = "bloqueado" if totals["error"] else ("com avisos" if totals["warn"] else "pronto")
        if viewer is not None:
            nxt = ("Relatório em {} (se já estava aberto, ele se atualizou sozinho). Tem 'Mostrar no Revit', o item da norma e "
                   "'Marcar no desenho'; só funciona enquanto o Claude estiver aberto.".format(viewer.url))
        else:
            nxt = "Se não abriu sozinho, abra o arquivo no navegador. Para ver um achado no Revit: show_in_revit(finding='3')."
        return {
            "report": str(path), "live": viewer is not None, "url": viewer.url if viewer is not None else None,
            "opened_in_browser": opened, "verdict": verdict, "totals": totals,
            "source": "mock (dados de demonstração)" if data["source"] == "mock" else "revit",
            "next": nxt,
        }

    def _check_run(self, data, run):
        if run is not None and str(run) != str(data["epoch"]):
            raise StaleQA("Este relatório é de um QA anterior; atualize a página ou peça um novo relatório ao Claude.")

    def show_in_revit(self, finding, run=None, item=None):
        """Mostra um achado no Revit. 'item' (0, 1, 2...) escolhe uma ocorrência dentro de um achado agrupado."""
        data = self._load_last_qa()
        self._check_run(data, run)
        entry, occ = self._find(data, finding)
        fid = entry["id"]
        if item is None and occ is not None:
            item = occ
        ids, view_id, message = entry.get("ids") or [], entry.get("view_id"), entry["message"]
        if item is not None:
            items = entry.get("items") or []
            if not isinstance(item, int) or isinstance(item, bool) or not 0 <= item < len(items):
                raise WorkflowError("o achado {} não tem a ocorrência {}.".format(fid, item))
            ids = items[item].get("ids") or []
            view_id = items[item].get("view_id", view_id)
        if not ids and view_id is None:
            raise WorkflowError("o achado {} não tem um local no modelo para mostrar: {}".format(fid, message))
        response = self.bridge.select(ids, view_id, (data.get("project") or {}).get("title"))
        out = {"finding": fid, "message": message, "level": entry.get("level"), "view_id": view_id,
               "elements": len(ids), "revit": response}
        age_min = (time.time() - data["epoch"]) / 60
        if age_min > 15:
            out["note"] = "este QA foi feito há {:.0f} min; se o modelo mudou, rode qa_check de novo.".format(age_min)
        return out

    def set_project_info(self, changes, run=None):
        """Grava campos das Informações do Projeto. Só chega aqui por um clique de confirmação na página (nunca por ferramenta do Claude)."""
        data = self._load_last_qa()
        self._check_run(data, run)
        if not isinstance(changes, list) or not changes or len(changes) > 50:
            raise WorkflowError("nenhuma alteração para gravar (ou mais de 50).")
        clean = []
        for ch in changes:
            if not isinstance(ch, dict) or not isinstance(ch.get("key"), str) or not isinstance(ch.get("value"), str) \
                    or not isinstance(ch.get("old", ""), str) or len(ch["value"]) > 500:
                raise WorkflowError("alteração inválida.")
            clean.append({"key": ch["key"], "value": ch["value"], "old": ch.get("old", "")})
        title = (data.get("project") or {}).get("title")
        if not title:
            raise WorkflowError("o relatório não sabe de qual modelo veio; peça um novo relatório.")
        response = self.bridge.set_project_info(clean, title)
        if response.get("ok") and not response.get("mock"):
            sent = {c["key"]: c["value"] for c in clean}   # mantém o último QA igual ao modelo, para a próxima conferência
            for param in (data.get("info") or {}).get("model", {}).get("params", []):
                if param["key"] in sent:
                    param["value"] = sent[param["key"]]
            self._save_last_qa(data)
        return response

    def list_checks(self):
        return {name: desc for name, (_, desc) in CHECKS.items()}

    def bridge_status(self):
        return self.bridge.status()
