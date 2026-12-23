# -*- coding: utf-8 -*-
"""Propostas e aprovação humana.

O modelo não tem ferramenta que aprove: a aprovação é o clique do usuário em Aplicar (card no chat, visível só
ao app, ou painel "Aprovações" do relatório). A aplicação só executa propostas aprovadas cujo conteúdo (hash)
não mudou desde a aprovação.
"""
import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

PID_RE = re.compile(r"^[0-9a-f]{8}$")


class ApprovalError(Exception):
    pass


def canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _totals(changes):
    """Soma added/modified/deleted de todas as transações do dry run (números reais, vindos do Revit)."""
    t = {"added": 0, "modified": 0, "deleted": 0}
    for c in changes or []:
        for k in t:
            try:
                t[k] += int(c.get(k) or 0)
            except (TypeError, ValueError):
                pass
    return t


class Store:
    def __init__(self, state_dir):
        self.root = Path(state_dir)
        self.proposals = self.root / "proposals"
        self.proposals.mkdir(parents=True, exist_ok=True)

    # ---- propostas ----
    def _path(self, pid):
        if not isinstance(pid, str) or not PID_RE.match(pid):
            raise ApprovalError("id de proposta inválido: {!r}".format(pid))
        return self.proposals / (pid + ".json")

    def _write(self, p):
        path = self._path(p["id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def create(self, action, payload, summary, diff="", static=None, warnings=None):
        pid = secrets.token_hex(4)
        p = {
            "id": pid, "action": action, "status": "proposed", "created": now(),
            "summary": summary, "payload": payload, "payload_hash": digest(payload),
            "diff": diff, "static": static or {}, "warnings": warnings or [],
            "dry_run": None, "approved_at": None, "approved_hash": None,
            "applied_at": None, "result": None,
        }
        self._write(p)
        self.log("proposed", id=pid, action=action, summary=summary)
        return p

    def get(self, pid):
        path = self._path(pid)
        if not path.is_file():
            raise ApprovalError("proposta não encontrada: {}".format(pid))
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self, status=None, limit=20):
        items = []
        for path in self.proposals.glob("*.json"):
            p = json.loads(path.read_text(encoding="utf-8"))
            if status and p["status"] != status:
                continue
            items.append({"id": p["id"], "action": p["action"], "status": p["status"],
                          "summary": p["summary"][:120], "created": p["created"]})
        items.sort(key=lambda i: i["created"], reverse=True)
        return items[:limit]

    def set_dry_run(self, pid, report):
        p = self.get(pid)
        p["dry_run"] = report
        self._write(p)

    # ---- decisão humana (NÃO exposta como ferramenta MCP) ----
    def approve(self, pid):
        p = self.get(pid)
        if p["status"] != "proposed":
            raise ApprovalError("só propostas 'proposed' podem ser aprovadas (status atual: {}).".format(p["status"]))
        if digest(p["payload"]) != p["payload_hash"]:
            raise ApprovalError("o conteúdo da proposta mudou desde que foi criada.")
        p["status"] = "approved"
        p["approved_at"] = now()
        p["approved_hash"] = p["payload_hash"]
        self._write(p)
        self.log("approved", id=pid)
        return p

    def reject(self, pid):
        p = self.get(pid)
        if p["status"] in ("applied",):
            raise ApprovalError("proposta já aplicada.")
        p["status"] = "rejected"
        self._write(p)
        self.log("rejected", id=pid)
        return p

    # ---- uso na aplicação ----
    def verify_approved(self, pid):
        p = self.get(pid)
        if p["status"] != "approved":
            raise ApprovalError("proposta {} não está aprovada (status: {}). O usuário precisa clicar em Aplicar.".format(pid, p["status"]))
        if digest(p["payload"]) != p["approved_hash"]:
            raise ApprovalError("o conteúdo da proposta {} difere do que foi aprovado; aplicação bloqueada.".format(pid))
        return p

    def mark(self, pid, status, result=None):
        p = self.get(pid)
        p["status"] = status
        p["result"] = result
        if status == "applied":
            p["applied_at"] = now()
        self._write(p)
        self.log(status, id=pid)
        return p

    # ---- auditoria e registro de dry runs ----
    def log(self, event, **kv):
        rec = {"ts": now(), "event": event}
        rec.update(kv)
        with open(self.root / "audit.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def record_dry_run(self, sha, params, report):
        rec = {"ts": now(), "sha": sha, "params_hash": digest(params or {}),
               "ok": bool(report.get("ok")), "mock": bool(report.get("mock")),
               "partial": bool(report.get("partial")), "changes": len(report.get("changes", [])),
               "totals": _totals(report.get("changes")),
               "log": [str(x)[:200] for x in (report.get("log") or [])[-8:]]}
        with open(self.root / "dryruns.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        return rec

    def find_dry_run(self, sha, params=None, any_params=False):
        path = self.root / "dryruns.jsonl"
        if not path.is_file():
            return None
        found = None
        ph = digest(params or {})
        for line in path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec["sha"] == sha and (any_params or rec["params_hash"] == ph):
                found = rec
        return found
