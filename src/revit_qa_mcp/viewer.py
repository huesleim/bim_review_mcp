# -*- coding: utf-8 -*-
"""Servidor local do relatório: serve o HTML em http://127.0.0.1:<porta>/ e deixa cada achado mover o Revit.

Só escuta em 127.0.0.1. Defesas (qualquer página aberta no navegador pode tentar falar com localhost):
  - Host e Origin precisam ser os deste servidor (bloqueia DNS rebinding e outras páginas);
  - POST só com Content-Type application/json (um site de fora não consegue isso sem preflight, que aqui é negado);
  - token aleatório por sessão, embutido apenas na página servida;
  - o corpo é limitado. /show só move a tela do Revit; /project_info grava campos das Informações do Projeto e só é
    chamado pelo botão "Gravar no Revit" depois que a pessoa vê o antes e o depois; /decide aplica ou cancela uma proposta
    pelo clique no painel "Aprovações" (nenhuma ferramenta do Claude chega aqui). /pending só lê.
Nunca escreve em stdout: ele é o canal do protocolo MCP.
"""
import hmac
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bridge import BridgeError

MAX_BODY = 16384
MAX_DRAIN = 1_000_000  # corpos maiores que MAX_BODY são lidos e descartados até aqui só para a resposta 413 chegar
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class _Handler(BaseHTTPRequestHandler):
    server_version = "revit-qa-mcp-report"
    timeout = 10  # um cliente que anuncia um corpo e não o envia não prende a thread para sempre

    def log_message(self, *args):  # sem log: stdout é do MCP e stderr só faria barulho
        pass

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _host_ok(self):
        return self.headers.get("Host", "") in self.server.owner.allowed_hosts

    def do_GET(self):
        owner = self.server.owner
        if not self._host_ok():
            return self._json(403, {"ok": False, "error": "host não permitido"})
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            if not owner.html:
                return self._json(404, {"ok": False, "error": "nenhum relatório gerado ainda"})
            return self._send(200, owner.html.encode("utf-8"), "text/html; charset=utf-8",
                              {"Content-Security-Policy": CSP, "X-Frame-Options": "DENY"})
        if path == "/favicon.ico":
            return self._send(204)
        self._json(404, {"ok": False, "error": "não encontrado"})

    def _read_body(self):
        """Consome o corpo do pedido ANTES de qualquer resposta. Devolve (Content-Length ou None, bytes lidos).

        Responder 403/404/415 sem ler o corpo e fechar a conexão faz o TCP enviar um reset; no Windows o reset descarta a
        resposta que o cliente ainda não leu (WinError 10053) e a rejeição aparece como 'conexão abortada'.
        """
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            return None, b""
        if length < 0:
            return length, b""
        if length > MAX_BODY:
            remaining = min(length, MAX_DRAIN)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
            return length, b""
        return length, self.rfile.read(length)

    def _reject_method(self):
        self._read_body()
        self._json(501, {"ok": False, "error": "método não suportado"})

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _reject_method

    def do_POST(self):
        owner = self.server.owner
        length, raw = self._read_body()
        if not self._host_ok():
            return self._json(403, {"ok": False, "error": "host não permitido"})
        route = self.path.split("?", 1)[0]
        if route not in ("/show", "/project_info", "/decide", "/propose_marks", "/pending"):
            return self._json(404, {"ok": False, "error": "não encontrado"})
        origin = self.headers.get("Origin")
        if origin is not None and origin not in owner.allowed_origins:
            return self._json(403, {"ok": False, "error": "origem não permitida"})
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            return self._json(415, {"ok": False, "error": "use application/json"})
        if length is None:
            return self._json(411, {"ok": False, "error": "Content-Length obrigatório"})
        if length < 0 or length > MAX_BODY:
            return self._json(413, {"ok": False, "error": "pedido grande demais"})
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            return self._json(400, {"ok": False, "error": "JSON inválido"})
        if not isinstance(body, dict):
            return self._json(400, {"ok": False, "error": "JSON inválido"})
        token = body.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(token.encode("utf-8"), owner.token.encode("utf-8")):
            return self._json(403, {"ok": False, "error": "token inválido; atualize a página ou peça um novo relatório"})
        run = body.get("run")
        if run is not None and not isinstance(run, str):
            return self._json(400, {"ok": False, "error": "pedido inválido"})
        if route == "/pending":
            action = owner.pending
        elif route == "/propose_marks":
            action = lambda: owner.propose_marks(run)
        elif route == "/decide":
            pid, decision = body.get("proposal"), body.get("decision")
            if not isinstance(pid, str) or not re.fullmatch(r"[0-9a-f]{8}", pid) or decision not in ("apply", "reject"):
                return self._json(400, {"ok": False, "error": "pedido inválido"})
            action = lambda: owner.decide(pid, decision)
        elif route == "/show":
            finding, item = body.get("finding"), body.get("item")
            if not isinstance(finding, str) or (item is not None and (not isinstance(item, int) or isinstance(item, bool))):
                return self._json(400, {"ok": False, "error": "pedido inválido"})
            action = lambda: owner.show(finding, run, item)
        else:
            changes = body.get("changes")
            if not isinstance(changes, list):
                return self._json(400, {"ok": False, "error": "pedido inválido"})
            action = lambda: owner.save_info(changes, run)
        try:
            result = action()
        except BridgeError as exc:
            return self._json(502, {"ok": False, "error": str(exc)})
        except Exception as exc:  # erros conhecidos trazem http_status; o resto vira mensagem genérica
            status = getattr(exc, "http_status", None)
            if status is None:
                return self._json(500, {"ok": False, "error": "erro interno ao falar com o Revit"})
            return self._json(status, {"ok": False, "error": str(exc)})
        out = {"ok": True}
        out.update(result)
        self._json(200, out)


class ReportServer:
    def __init__(self, workflow):
        self.wf = workflow
        self.token = secrets.token_urlsafe(16)
        self.html = ""
        self.version = 0        # muda a cada relatório novo: a página aberta se recarrega sozinha
        self.last_poll = 0.0
        self.port = None
        self.allowed_hosts = set()
        self.allowed_origins = set()
        self._lock = threading.Lock()
        self._httpd = None

    def start(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        httpd.daemon_threads = True
        httpd.owner = self
        self.port = httpd.server_address[1]
        self.allowed_hosts = {"127.0.0.1:{}".format(self.port), "localhost:{}".format(self.port)}
        self.allowed_origins = {"http://" + host for host in self.allowed_hosts}
        self._httpd = httpd
        threading.Thread(target=lambda: httpd.serve_forever(poll_interval=0.05), daemon=True, name="revit-qa-mcp-report").start()
        return self

    @property
    def url(self):
        return "http://127.0.0.1:{}/".format(self.port)

    def set_report(self, html):
        self.html = html
        self.version += 1

    @property
    def page_open(self):
        """Alguma aba com o relatório consultou o servidor há pouco (ela mesma se atualiza; não abrir outra)."""
        return time.time() - self.last_poll < 8

    def pending(self):
        """Consulta periódica da página: versão do relatório + propostas esperando o clique."""
        self.last_poll = time.time()
        with self._lock:
            cards = self.wf.pending_cards()
        return {"version": self.version, "proposals": cards}

    def show(self, finding, run, item=None):
        with self._lock:  # um pedido por vez para o Revit
            return self.wf.show_in_revit(finding, run, item)

    def save_info(self, changes, run):
        with self._lock:
            return self.wf.set_project_info(changes, run)

    def propose_marks(self, run):
        """Botão 'Marcar no desenho': só cria a proposta; quem aplica é o clique em Aplicar no painel 'Aprovações'."""
        with self._lock:
            res = self.wf.propose_marks(run)
            res["card"] = self.wf.review_card(res["proposal_id"])
        return res

    def decide(self, pid, decision):
        """Só o clique em Aplicar/Cancelar no painel 'Aprovações' chega aqui (nenhuma ferramenta do Claude chama /decide)."""
        with self._lock:
            if decision == "apply":
                return self.wf.approve_from_card(pid)
            return self.wf.reject_from_card(pid)

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
