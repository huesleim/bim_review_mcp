# -*- coding: utf-8 -*-
"""Pontes para o Revit: MockBridge (sem Revit) e HttpBridge (pyRevit Routes em localhost)."""
import json
import os
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

from .demo_data import demo_snapshot


class BridgeError(Exception):
    pass


def token_path():
    """Arquivo com o segredo compartilhado entre este servidor e as rotas do Revit (mesmo usuário do Windows)."""
    return Path(os.environ.get("REVIT_QA_TOKEN_FILE") or Path.home() / ".revit_qa_mcp" / "token")


def load_token(create=True):
    """Lê o token; se não existir, cria (uma vez). O Revit lê o mesmo arquivo em cada pedido."""
    path = token_path()
    for _ in range(6):   # poucas tentativas: outro processo pode estar criando o arquivo agora
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            if not create:
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass  # outro processo criou agora; leia de novo
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(secrets.token_hex(16))
        time.sleep(0.1)
    raise BridgeError("não consegui ler nem criar o token em {}".format(path))


class MockBridge:
    """Não executa nada. Serve para testar o fluxo completo sem Revit."""
    name = "mock"

    def status(self):
        return {"connected": False, "mock": True, "note": "Ponte MOCK: nenhum Revit conectado."}

    def snapshot(self):
        return demo_snapshot()

    def dry_run(self, source, params, flags):
        return {
            "ok": True, "mock": True, "executed": False, "partial": True,
            "changes": [], "prompts": [],
            "log": ["MOCK: nenhum Revit conectado; o script NÃO foi executado (somente análise estática)."],
            "errors": [],
        }

    def run(self, source, params, flags):
        raise BridgeError("ponte MOCK não executa scripts em modelo real. Configure REVIT_QA_BRIDGE com a URL das rotas do pyRevit.")

    def select(self, ids, view_id, document=None):
        return {
            "ok": True, "mock": True, "selected": 0,
            "note": "MOCK: nenhum Revit conectado, então nada mudou na tela. Em um Revit real a vista {} seria aberta e {} elemento(s) seriam selecionados.".format(view_id, len(ids)),
        }

    def set_project_info(self, changes, document):
        return {"ok": True, "mock": True, "applied": [], "problems": [],
                "note": "MOCK: nenhum Revit conectado, então nada foi gravado."}

    def mark(self, marks, document):
        return {"ok": True, "mock": True, "views": [], "created": 0, "skipped": [], "errors": [],
                "note": "MOCK: nenhum Revit conectado, então nada foi desenhado ({} marcações seriam criadas).".format(len(marks))}


class HttpBridge:
    """Fala com as rotas do pyRevit (revit_side/startup.py) em localhost. Usada no Revit 2025 durante o hackathon."""
    name = "http"

    def __init__(self, base_url, timeout=120, token=None):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.token = token  # enviado no corpo de todo POST; as rotas do Revit recusam sem ele

    def _call(self, path, payload=None):
        if payload is not None and self.token:
            payload = dict(payload, token=self.token)
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data,
            headers={"Content-Type": "application/json"},
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            raise BridgeError("o Revit respondeu erro {} em {}{}: {}".format(exc.code, self.base, path, detail))
        except (urllib.error.URLError, OSError) as exc:
            raise BridgeError("não consegui falar com o Revit em {}{} ({}). O Revit está aberto e as Routes do pyRevit ativas?".format(self.base, path, exc))
        except ValueError:
            raise BridgeError("resposta inválida do Revit em {}{}".format(self.base, path))

    def status(self):
        return self._call("/status")

    def snapshot(self):
        return self._call("/snapshot", {})

    def dry_run(self, source, params, flags):
        return self._call("/dry_run", {"source": source, "params": params, "flags": flags})

    def run(self, source, params, flags):
        return self._call("/run", {"source": source, "params": params, "flags": flags})

    def select(self, ids, view_id, document=None):
        body = {"ids": list(ids), "view_id": view_id}
        if document:
            body["document"] = document
        return self._call("/select", body)

    def set_project_info(self, changes, document):
        return self._call("/set_project_info", {"changes": list(changes), "document": document})

    def mark(self, marks, document):
        return self._call("/mark", {"marks": list(marks), "document": document})


def make_bridge(spec):
    if not spec or spec == "mock":
        return MockBridge()
    return HttpBridge(spec, token=load_token())
