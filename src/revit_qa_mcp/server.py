# -*- coding: utf-8 -*-
"""Servidor MCP (stdio) e entrada do comando revit-qa-mcp ('revit-qa-mcp demo' abre a demonstração sem Revit)."""
import functools
import re
import sys
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from .approvals import ApprovalError
from .bridge import BridgeError
from .config import load_config
from .library import LibraryError
from .workflow import Workflow, WorkflowError

INSTRUCTIONS = """\
QA de modelo Revit com regras de norma + biblioteca de scripts pyRevit.
Regras de uso:
- Responda SEMPRE em português do Brasil para o usuário (mensagens, resumos e perguntas), mesmo que a pergunta venha em outro idioma.
- Nunca carregue arquivos inteiros: use search_scripts e read_script com faixa de linhas.
- Toda mudança passa por aprovação humana: review_proposal(id) mostra o card no chat (resumo real + Aplicar/Cancelar) e a
  mesma proposta aparece no painel "Aprovações" do relatório aberto. O USUÁRIO clica; você não aprova nem aplica.
  Depois de chamar review_proposal, PARE e espere o resultado do clique; confira com get_proposal. Não repita o card
  nem diga que algo foi aplicado antes do resultado.
- Mudanças em scripts: propose_change (diff mínimo via 'edits') -> dry_run -> review_proposal.
- Virar botão no Revit: propose_button -> review_proposal -> usuário clica -> usuário recarrega o pyRevit (Reload).
  Botões ficam em Revit QA > FERRAMENTAS TRIAGEM até a revisão de código (propose_promote move para verified/).
- Rodar em modelo real: propose_run -> review_proposal -> usuário clica. Sempre mostre avisos (warnings) ao usuário.
- Resultados 'mock' vêm de dados de demonstração; diga isso claramente.
- QA: os achados são numerados 1, 2, 3... Para mostrar um no Revit use show_in_revit; se a resposta tiver revit.mock=true,
  NADA mudou na tela do Revit, não diga que o Revit foi aberto/selecionado. qa_report gera o relatório visual (página local
  com 'Mostrar no Revit', item da norma e o botão 'Marcar no desenho'); ela só funciona com este servidor aberto.
- Normas: qa_check devolve em norms quantos elementos atendem (pass), não atendem (fail) e não deu para verificar
  (unverified). Sempre informe os unverified: falta de dado NÃO é aprovação. É apoio à revisão, não laudo.
- Marcar NBR 9050 no desenho: propose_marks -> review_proposal. As marcas levam só o nº do achado (3.1, 3.2...);
  a explicação fica no relatório.
- Pedidos como "basta rotacionar/girar/espelhar/inverter as portas do erro 05?": rotacionar aqui = espelhar só a maçaneta
  (a porta continua abrindo para o mesmo ambiente). Use propose_door_fix('05') ANTES de responder sim ou não.
- Corrigir achado de maçaneta (NBR 9050 6.11.2.2) espelhando a porta: propose_door_fix(finding). Ela confere porta a porta se
  espelhar a maçaneta resolve (a folha continua abrindo para o mesmo ambiente). Responda com o 'answer' dela, sem concordar
  antes de chamar: diga quais portas resolvem e quais NÃO (e por quê), mostre o script (script_id; o card traz o código) e
  chame review_proposal. Depois do clique o QA e as marcações na prancha são refeitos sozinhos.
- "Salva esse processo como botão": diga que o script fica em drafts/ da biblioteca (triagem: código
  esperando revisão) e use propose_button(script_id, título) -> review_proposal; depois o usuário recarrega o pyRevit.
- reference/ e pyrevit/ (botões nativos do pyRevit) são só leitura; verified/ nunca é editado direto (propose_change cria cópia em drafts/).
  Antes de escrever um script do zero, procure se o pyRevit já tem um botão parecido (search_scripts com status='pyrevit').
"""

APPROVE_URI = "ui://revit-qa-mcp/approve"
_UI_DIR = Path(__file__).with_name("ui")


def approve_html():
    """HTML do card com o cliente MCP Apps embutido (sem CDN: funciona offline e sem CSP especial)."""
    bundle = (_UI_DIR / "ext_apps_bundle.js").read_text(encoding="utf-8")
    m = re.search(r"(\w+) as App\s*\}\s*;?\s*$", bundle)
    if not m:
        raise RuntimeError("bundle do MCP Apps inesperado: classe App não encontrada")
    body = bundle[:m.start()]
    body = body[:body.rindex("export{")]
    wrapped = "const App = (() => {\n" + body + "\nreturn " + m.group(1) + ";\n})();"
    html = (_UI_DIR / "approve.html").read_text(encoding="utf-8")
    return html.replace("__BUNDLE__", wrapped)


def _structured(data, text=None, error=False):
    return CallToolResult(content=[TextContent(type="text", text=text or data.get("message") or data.get("error") or "ok")],
                          structuredContent=data, isError=error)


_ERRORS = (WorkflowError, LibraryError, ApprovalError, BridgeError, ValueError)


def _safe(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except _ERRORS as exc:
            return {"error": str(exc)}
    return wrapper


def create_server(cfg=None):
    cfg = cfg or load_config()
    wf = Workflow(cfg)
    mcp = FastMCP("revit-qa-mcp", instructions=INSTRUCTIONS)

    @mcp.tool()
    @_safe
    def bridge_status() -> dict:
        """Estado da conexão com o Revit (ou ponte mock)."""
        return wf.bridge_status()

    @mcp.tool()
    @_safe
    def search_scripts(query: str = "", status: Optional[str] = None, limit: int = 8) -> list:
        """Busca scripts por palavras (nome, resumo, funções, API). status: verified|drafts|reference|pyrevit.
        pyrevit = botões nativos do pyRevit instalado (somente leitura; para adaptar, propose_change cria cópia em drafts/)."""
        return wf.search_scripts(query, status, limit)

    @mcp.tool()
    @_safe
    def read_script(script_id: str, start: int = 1, end: Optional[int] = None) -> dict:
        """Lê um script por faixa de linhas (máx. configurado). Use ids de search_scripts."""
        return wf.read_script(script_id, start, end)

    @mcp.tool()
    @_safe
    def static_check(script_id: str) -> dict:
        """Checagem estática (IronPython 2.7, API obsoleta, transações)."""
        return wf.static_check(script_id)

    @mcp.tool()
    @_safe
    def propose_change(script_id: str, reason: str = "", edits: Optional[list[dict]] = None,
                       new_content: Optional[str] = None, new_name: Optional[str] = None) -> dict:
        """Propõe mudança num script. edits=[{old,new}] (trecho 'old' único) ou new_content completo.
        Verified vira cópia em drafts/. Cria uma proposta; nada é salvo até o usuário clicar em Aplicar."""
        return wf.propose_change(script_id, edits, new_content, reason, new_name)

    @mcp.tool()
    @_safe
    def dry_run(ref: str, params: Optional[dict] = None, force: bool = False) -> dict:
        """Testa um script (id da biblioteca) ou uma proposta (id de 8 hex) sem alterar o modelo (rollback)."""
        return wf.dry_run(ref, params, force)

    @mcp.tool()
    @_safe
    def propose_run(script_id: str, reason: str = "", params: Optional[dict] = None) -> dict:
        """Propõe executar um script no modelo aberto. Requer aprovação humana; mostra avisos de dry run."""
        return wf.propose_run(script_id, params, reason)

    @mcp.tool()
    @_safe
    def propose_promote(script_id: str, reason: str = "") -> dict:
        """Propõe promover um rascunho para verified/ (exige dry run bem-sucedido da versão exata)."""
        return wf.propose_promote(script_id, reason)

    @mcp.tool()
    @_safe
    def propose_button(script_id: str, title: str, tooltip: str = "", reason: str = "") -> dict:
        """Propõe publicar um script (drafts/ ou verified/) como botão no Revit, na aba 'Revit QA', painel
        'FERRAMENTAS TRIAGEM' (ferramenta aprovada para uso, código ainda não revisado). Exige dry run ok da versão exata.
        Depois chame review_proposal; após o clique, o usuário recarrega o pyRevit."""
        return wf.propose_button(script_id, title, tooltip, reason)

    @mcp.tool()
    @_safe
    def propose_marks() -> dict:
        """Propõe marcar no Revit as ocorrências NBR 9050 do último QA: linhas, cotas e o nº do achado em vermelho nas
        plantas do nível que estão em prancha, num grupo de detalhe 'ANÁLISE NBR9050 - <data hora>'. Depois: review_proposal."""
        return wf.propose_marks()

    @mcp.tool()
    @_safe
    def propose_door_fix(finding: str, occurrence: Optional[int] = None) -> dict:
        """NBR 9050 6.11.2.2: para um achado de maçaneta (ex.: '5' ou '5.2'), confere porta a porta se ESPELHAR a maçaneta
        (a folha continua abrindo para o mesmo ambiente) resolve. Para as que resolvem: teste a seco do script da biblioteca,
        seleciona as portas no Revit e cria uma proposta (o card mostra o script). Depois: review_proposal."""
        return wf.propose_door_fix(finding, occurrence)

    @mcp.tool()
    @_safe
    def list_proposals(status: Optional[str] = None) -> list:
        """Lista propostas (proposed|approved|rejected|applied|failed|stale)."""
        return wf.list_proposals(status)

    @mcp.tool()
    @_safe
    def get_proposal(proposal_id: str) -> dict:
        """Detalhes de uma proposta (resumo, avisos, diff limitado, dry run)."""
        return wf.get_proposal(proposal_id)

    @mcp.resource(APPROVE_URI, name="Card de aprovação", mime_type="text/html;profile=mcp-app",
                  meta={"ui": {"prefersBorder": True}})
    def approve_card_ui() -> str:
        return approve_html()

    @mcp.tool(meta={"ui": {"resourceUri": APPROVE_URI}, "ui/resourceUri": APPROVE_URI})
    def review_proposal(proposal_id: str) -> CallToolResult:
        """Mostra no chat o card de aprovação (resumo real + Aplicar/Cancelar). Quem decide é o usuário, clicando.
        Chame depois do dry_run; depois PARE e aguarde o resultado do clique."""
        try:
            card = wf.review_card(proposal_id)
        except _ERRORS as exc:
            return _structured({"error": str(exc)}, error=True)
        text = ("Card de aprovação da proposta {} mostrado ao usuário{}; ela também aparece no painel 'Aprovações' do relatório. "
                "Aguarde: o usuário decide clicando. Se ele disser que aprovou, confira com get_proposal.").format(
            proposal_id, "" if card["can_apply"] else " (bloqueado: " + str(card["blocked"]) + ")")
        return _structured(card, text=text)

    @mcp.tool(meta={"ui": {"visibility": ["app"]}})
    def approve_and_apply(proposal_id: str) -> CallToolResult:
        """SOMENTE o botão Aplicar do card chama isto. Aprova e aplica a proposta."""
        try:
            return _structured(wf.approve_from_card(proposal_id))
        except _ERRORS as exc:
            return _structured({"error": str(exc)}, error=True)

    @mcp.tool(meta={"ui": {"visibility": ["app"]}})
    def reject_from_card(proposal_id: str) -> CallToolResult:
        """SOMENTE o botão Cancelar do card chama isto."""
        try:
            return _structured(wf.reject_from_card(proposal_id))
        except _ERRORS as exc:
            return _structured({"error": str(exc)}, error=True)

    @mcp.tool()
    @_safe
    def list_checks() -> dict:
        """Checagens de QA disponíveis."""
        return wf.list_checks()

    @mcp.tool()
    @_safe
    def qa_check(checks: Optional[list[str]] = None) -> dict:
        """Roda checagens de QA no modelo aberto (somente leitura). Sem 'checks' roda todas. Resultado resumido."""
        return wf.qa_check(checks)

    @mcp.tool()
    @_safe
    def qa_report(checks: Optional[list[str]] = None, open_browser: bool = True) -> dict:
        """Roda o QA e gera o relatório visual (HTML: torre x checagens + lista de achados). Abre no navegador."""
        return wf.qa_report(checks, open_browser)

    @mcp.tool()
    @_safe
    def show_in_revit(finding: str, occurrence: Optional[int] = None) -> dict:
        """Leva o Revit até um achado do último QA (ex.: '3'): abre a vista e seleciona os elementos. Em achado agrupado,
        'occurrence' (1, 2, 3...) escolhe uma ocorrência; sem ela mostra todas. Não altera o modelo."""
        return wf.show_in_revit(finding, None, None if occurrence is None else occurrence - 1)

    return mcp, wf


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        from .demo import run_demo
        return run_demo(sys.argv[2:])
    mcp, _ = create_server()
    mcp.run()


if __name__ == "__main__":
    main()
