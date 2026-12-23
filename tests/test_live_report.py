# -*- coding: utf-8 -*-
"""Servidor local do relatório: o clique chega ao Revit, e pedidos de fora não."""
import http.client
import json
import re
import socket

import pytest

from revit_qa_mcp.bridge import BridgeError
from revit_qa_mcp.workflow import Workflow


@pytest.fixture
def live(cfg):
    cfg.live_report = True
    w = Workflow(cfg)
    out = w.qa_report(open_browser=False)
    yield w, out
    w.close()


def request(w, method, path, body=None, headers=None, host=None):
    port = w.viewer.port
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sent = {"Host": host or "127.0.0.1:{}".format(port)}
    sent.update(headers or {})
    conn.request(method, path, body=body, headers=sent)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data


def page_data(html):
    return json.loads(re.search(r'id="data">(.*?)</script>', html, re.S).group(1))


def show(w, **fields):
    body = {"finding": "1", "token": w.viewer.token, "run": page_run(w)}
    body.update(fields)
    body = {k: v for k, v in body.items() if v is not None}
    return request(w, "POST", "/show", json.dumps(body), {"Content-Type": "application/json"})


def page_run(w):
    return page_data(w.viewer.html)["live"]["run"]


def test_page_is_served_live_and_file_copy_is_not(live):
    w, out = live
    assert out["live"] is True and out["url"] == w.viewer.url and out["url"].startswith("http://127.0.0.1:")
    status, headers, body = request(w, "GET", "/")
    assert status == 200 and "frame-ancestors 'none'" in headers["content-security-policy"]
    data = page_data(body.decode("utf-8"))
    assert data["live"]["token"] == w.viewer.token and data["live"]["run"]
    assert "live" not in page_data(open(out["report"], encoding="utf-8").read())   # o arquivo salvo não leva o token


def test_page_carries_sheets_categories_and_project_info(live):
    w, _ = live
    data = page_data(w.viewer.html)
    assert {k: n["item"] for k, n in data["norms"].items()} == {
        "door_clearance": "6.11.2.2", "door_width": "6.11.2.4", "turning_circle": "4.3.4", "ramp_slope": "6.6.2.1"}
    assert {c["check"] for c in data["coverage"]} == set(data["norms"])
    nbr = next(f for f in data["findings"] if f["check"] == "door_clearance")
    assert all(it["subject"].startswith("Porta ") and it["fix"].startswith("Liberar ") for it in nbr["items"])
    assert data["findings"] and all(f["category"] in ("erro", "apontamento", "melhoria") for f in data["findings"])
    assert any(f["sheet"] for f in data["findings"]) and len(data["sheets"]) > 3
    assert data["info"]["model"]["params"] and data["info"]["points"]


def test_click_reaches_bridge_mock_is_honest(live):
    w, _ = live
    status, _, body = show(w, finding="1")
    reply = json.loads(body)
    assert status == 200 and reply["ok"] is True and reply["finding"] == "1"
    assert reply["revit"]["mock"] is True and "nada mudou" in reply["revit"]["note"]


@pytest.mark.parametrize("label, kwargs, expected", [
    ("token errado", {"token": "x" * 22}, 403),
    ("sem token", {"token": None}, 403),
    ("token não texto", {"token": 123}, 403),
    ("achado inexistente", {"finding": "F999"}, 422),
    ("achado não texto", {"finding": 3}, 400),
    ("run não texto", {"run": 5}, 400),
])
def test_bad_fields_are_rejected(live, label, kwargs, expected):
    w, _ = live
    status, _, body = show(w, **kwargs)
    assert status == expected, label
    assert json.loads(body)["ok"] is False


def test_other_pages_cannot_drive_it(live):
    w, _ = live
    good = json.dumps({"finding": "1", "token": w.viewer.token, "run": page_run(w)})
    json_header = {"Content-Type": "application/json"}
    # outra origem (página de um site qualquer)
    assert request(w, "POST", "/show", good, {**json_header, "Origin": "https://evil.example"})[0] == 403
    # DNS rebinding: o nome do host não é o nosso
    assert request(w, "POST", "/show", good, json_header, host="evil.example:{}".format(w.viewer.port))[0] == 403
    assert request(w, "GET", "/", host="evil.example")[0] == 403
    # "pedido simples" de formulário/fetch no-cors: não é JSON
    assert request(w, "POST", "/show", good, {"Content-Type": "text/plain"})[0] == 415
    # o mesmo pedido válido com a origem certa passa
    ok_origin = {**json_header, "Origin": "http://127.0.0.1:{}".format(w.viewer.port)}
    assert request(w, "POST", "/show", good, ok_origin)[0] == 200


def raw_post_in_two_parts(w, path, headers, body, split):
    """Envia os cabeçalhos e só parte do corpo; devolve (o que o servidor respondeu antes do resto do corpo, resposta final)."""
    sock = socket.create_connection(("127.0.0.1", w.viewer.port), timeout=5)
    head = "POST {} HTTP/1.0\r\n{}\r\n".format(path, "".join("{}: {}\r\n".format(k, v) for k, v in headers.items()))
    sock.sendall(head.encode("utf-8") + body[:split])
    sock.settimeout(0.4)
    try:
        early = sock.recv(4096)
    except socket.timeout:
        early = b""
    sock.settimeout(5)
    sock.sendall(body[split:])
    reply = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        reply += chunk
    sock.close()
    return early, reply


@pytest.mark.parametrize("label, path, extra, status", [
    ("host de outro site", "/show", {"Host": "evil.example:{port}", "Content-Type": "application/json"}, b" 403 "),
    ("origem de outro site", "/show", {"Host": "127.0.0.1:{port}", "Origin": "https://evil.example", "Content-Type": "application/json"}, b" 403 "),
    ("não é JSON", "/show", {"Host": "127.0.0.1:{port}", "Content-Type": "text/plain"}, b" 415 "),
    ("caminho desconhecido", "/outra", {"Host": "127.0.0.1:{port}", "Content-Type": "application/json"}, b" 404 "),
])
def test_rejections_read_the_whole_body_before_answering(live, label, path, extra, status):
    """Responder 403/404/415 sem ler o corpo e fechar a conexão faz o TCP resetar; no Windows o reset descarta a resposta
    ainda não lida (WinError 10053) e o cliente vê 'conexão abortada' em vez do 403. Então o servidor só responde depois
    de consumir o corpo."""
    w, _ = live
    body = json.dumps({"finding": "1", "token": w.viewer.token, "run": page_run(w)}).encode("utf-8")
    headers = {k: v.format(port=w.viewer.port) for k, v in extra.items()}
    headers["Content-Length"] = str(len(body))
    early, reply = raw_post_in_two_parts(w, path, headers, body, split=len(body) // 2)
    assert early == b"", label                      # não respondeu com o corpo ainda incompleto
    assert status in reply.split(b"\r\n", 1)[0], label


def test_malformed_and_oversized_requests(live):
    w, _ = live
    h = {"Content-Type": "application/json"}
    assert request(w, "POST", "/show", "{não é json", h)[0] == 400
    assert request(w, "POST", "/show", "[1, 2]", h)[0] == 400
    assert request(w, "POST", "/show", json.dumps({"x": "a" * 20000}), h)[0] == 413
    assert request(w, "POST", "/outra", "{}", h)[0] == 404
    assert request(w, "GET", "/segredo")[0] == 404
    assert request(w, "PUT", "/show", "{}", h)[0] == 501            # método não suportado


def test_old_tab_cannot_act_on_newer_qa(live):
    w, _ = live
    old_run = page_run(w)
    w.qa_check(["rooms"])                                          # novo QA: os ids F1.. mudaram de significado
    status, _, body = show(w, run=old_run)
    assert status == 409 and "anterior" in json.loads(body)["error"]
    w.qa_report(open_browser=False)                                # relatório novo: página nova vale
    assert show(w)[0] == 200


def test_finding_without_place_and_bridge_errors(live, monkeypatch):
    w, _ = live
    saved = json.loads((w.store.root / "last_qa.json").read_text(encoding="utf-8"))
    nolocal = next(f for f in saved["findings"] if f["view_id"] is None and not f["ids"])
    status, _, body = show(w, finding=nolocal["id"])
    assert status == 422 and "não tem um local" in json.loads(body)["error"]

    def boom(ids, view_id, document=None):
        raise BridgeError("Revit fechado")
    monkeypatch.setattr(w.bridge, "select", boom)
    status, _, body = show(w, finding="1")
    assert status == 502 and "Revit fechado" in json.loads(body)["error"]


def test_unexpected_error_does_not_leak_details(live, monkeypatch):
    w, _ = live

    def boom(ids, view_id, document=None):
        raise RuntimeError("C:\\segredo\\caminho")
    monkeypatch.setattr(w.bridge, "select", boom)
    status, _, body = show(w, finding="1")
    assert status == 500 and "segredo" not in body.decode("utf-8")


def test_viewer_stops_and_fallback_to_file(cfg):
    cfg.live_report = True
    w = Workflow(cfg)
    w.qa_report(open_browser=False)
    port = w.viewer.port
    w.close()
    assert w.viewer is None
    with pytest.raises(OSError):                                   # fechou de verdade
        http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/")

    cfg.live_report = False                                        # desligado: arquivo estático, sem servidor
    off = Workflow(cfg)
    out = off.qa_report(open_browser=False)
    assert out["live"] is False and out["url"] is None and off.viewer is None
    assert "arquivo" in out["next"] and "Mostrar no Revit" not in out["next"]


def post_info(w, **fields):
    body = {"changes": [{"key": "-1003", "value": "Cliente X", "old": ""}], "token": w.viewer.token, "run": page_run(w)}
    body.update(fields)
    body = {k: v for k, v in body.items() if v is not None}
    return request(w, "POST", "/project_info", json.dumps(body), {"Content-Type": "application/json"})


def test_project_info_endpoint_has_the_same_guards_as_show(live):
    w, _ = live
    status, _, body = post_info(w)
    assert status == 200 and json.loads(body)["mock"] is True                  # ponte MOCK: responde, mas não grava
    assert post_info(w, token="x" * 22)[0] == 403
    assert post_info(w, token=None)[0] == 403
    assert post_info(w, changes="texto")[0] == 400
    assert post_info(w, changes=[{"key": "-1003", "value": 5}])[0] == 422        # valor que não é texto
    assert post_info(w, run="1")[0] == 409                                      # página de um QA anterior
    good = json.dumps({"changes": [{"key": "-1003", "value": "x", "old": ""}], "token": w.viewer.token, "run": page_run(w)})
    assert request(w, "POST", "/project_info", good, {"Content-Type": "application/json", "Origin": "https://evil.example"})[0] == 403
    assert request(w, "POST", "/project_info", good, {"Content-Type": "text/plain"})[0] == 415


def test_show_item_must_be_an_integer(live):
    w, _ = live
    assert show(w, item="1")[0] == 400
    assert show(w, item=True)[0] == 400
    assert show(w, item=99)[0] == 422
