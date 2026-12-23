# -*- coding: utf-8 -*-
"""Revit falso: servidor HTTP que imita as rotas do pyRevit (/revit_qa/...) para testar HttpBridge e o fluxo de QA/marcação."""
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from revit_qa_mcp.demo_data import demo_snapshot


class FakeRevit:
    def __init__(self, token=None):
        self.token = token  # quando definido, todo POST precisa do mesmo token no corpo (como em startup.py)
        snap = demo_snapshot()
        snap["mock"] = False
        self.snapshot = snap
        self.calls = []
        self._server = None

    # --- ações
    def _renumber(self, ids, start):
        for i, sid in enumerate(ids):
            for s in self.snapshot["sheets"]:
                if s["id"] == sid:
                    s["number"] = str(int(start) + i)

    def handle(self, method, path, body):
        self.calls.append((method, path, body))
        route = path.replace("/revit_qa", "", 1)
        if self.token and method == "POST" and body.get("token") != self.token:
            return 403, {"ok": False, "error": "token inválido"}
        if route == "/status":
            return 200, {"connected": True, "mock": False, "revit_available": True, "document": "Fake.rvt", "version": "2025"}
        if route == "/snapshot":
            return 200, copy.deepcopy(self.snapshot)
        if route in ("/dry_run", "/run") and "flipHand" in (body.get("source") or ""):
            ids = (body.get("params") or {}).get("selection") or []
            if route == "/run":
                for d in self.snapshot["doors"]:
                    if d["id"] in ids:
                        for side in ("pull", "push"):
                            d[side + "_clear_m"], d["flip_" + side + "_clear_m"] = d.get("flip_" + side + "_clear_m"), d.get(side + "_clear_m")
            return 200, {"ok": True, "mock": False, "executed": True, "partial": False, "prompts": [], "errors": [],
                         "changes": [{"transaction": "Espelhar maçaneta", "added": 0, "modified": len(ids), "deleted": 0}],
                         "log": ["Maçaneta espelhada: {}".format(len(ids))]}
        if route in ("/dry_run", "/run"):
            params = body.get("params") or {}
            ids, start = params.get("selection") or [], (params.get("answers") or ["0"])[0]
            commit = route == "/run"
            if commit:
                self._renumber(ids, start)
            changes = [{"transaction": "Renumber sheets", "added": 0, "modified": len(ids), "deleted": 0}]
            return 200, {"ok": True, "mock": False, "executed": True, "partial": False, "changes": changes,
                         "prompts": [], "log": [], "errors": []}
        if route == "/select":
            view = next((v for v in self.snapshot["views"] if v["id"] == body.get("view_id")), None)
            return 200, {"ok": True, "mock": False, "view": view["name"] if view else None,
                         "selected": len(body.get("ids") or []), "missing": 0, "notes": []}
        if route == "/set_project_info":
            params = {p["key"]: p for p in self.snapshot["project_params"]}
            problems = []
            for ch in body.get("changes") or []:
                p = params.get(ch["key"])
                if p is None:
                    problems.append("campo {} não existe".format(ch["key"]))
                elif p["value"] != ch["old"]:
                    problems.append("'{}' mudou no Revit".format(p["name"]))
            if problems:
                return 200, {"ok": False, "applied": [], "problems": problems}
            for ch in body.get("changes") or []:
                params[ch["key"]]["value"] = ch["value"]
            return 200, {"ok": True, "applied": [{"name": params[c["key"]]["name"], "old": c["old"], "new": c["value"]} for c in body["changes"]], "problems": []}
        if route == "/mark":
            levels = sorted({m["level"] for m in body.get("marks") or []})
            return 200, {"ok": True, "mock": False, "views": [{"id": 900 + i, "name": "Planta " + l, "sheet": "A-101 - Planta " + l,
                                                                    "group": "ANÁLISE NBR9050 - 28-10-2026 15h15"} for i, l in enumerate(levels)],
                         "created": len(body.get("marks") or []), "skipped": [], "errors": []}
        return 500, {"error": "rota desconhecida: " + path}

    # --- servidor
    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                code, payload = outer.handle(method, self.path, body)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return "http://127.0.0.1:{}/revit_qa".format(self._server.server_address[1])

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
