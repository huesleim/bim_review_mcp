# -*- coding: utf-8 -*-
"""Teste de fumaça: sobe o servidor por stdio como um cliente MCP real e chama ferramentas.

Uso: python tools/smoke_stdio.py
Usa ponte mock e uma pasta de estado temporária (não mexe no seu estado real).
"""
import asyncio
import json
import os
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def show(label, result):
    # listas voltam como vários blocos de texto (um JSON por item)
    parsed = []
    for block in result.content:
        text = getattr(block, "text", "")
        try:
            parsed.append(json.loads(text))
        except ValueError:
            parsed.append(text)
    shown = json.dumps(parsed, ensure_ascii=False, indent=1)
    print("\n### {}\n{}".format(label, shown[:900]))
    return parsed[0] if len(parsed) == 1 else parsed


async def main():
    state = tempfile.mkdtemp(prefix="revit_qa_mcp_state_")
    env = dict(os.environ, REVIT_QA_STATE=state, REVIT_QA_BRIDGE="mock")
    params = StdioServerParameters(command=sys.executable, args=["-m", "revit_qa_mcp"], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("Ferramentas:", ", ".join(sorted(t.name for t in tools.tools)))
            show("search_scripts('renumerar pranchas')", await session.call_tool("search_scripts", {"query": "renumerar pranchas", "limit": 2}))
            show("qa_check(['count_mismatch','tag_values'])", await session.call_tool("qa_check", {"checks": ["count_mismatch", "tag_values"]}))
            show("qa_report (página local, sem abrir navegador)", await session.call_tool("qa_report", {"open_browser": False}))
            show("show_in_revit('1') na ponte mock", await session.call_tool("show_in_revit", {"finding": "1"}))
            prop = show("propose_change", await session.call_tool("propose_change", {
                "script_id": "verified/Pranchas__Renumerar.py",
                "reason": "número inicial padrão 0100",
                "edits": [{"old": 'default="0001"', "new": 'default="0100"'}],
            }))
            pid = prop["proposal_id"]
            show("dry_run(proposta)", await session.call_tool("dry_run", {"ref": pid}))
            show("review_proposal (card; quem aprova é o clique do usuário)", await session.call_tool("review_proposal", {"proposal_id": pid}))
            names = {t.name for t in tools.tools}
            assert "apply" not in names and "approve" not in names, "o modelo não pode ter ferramenta de aprovar/aplicar"
            print("\nProposta {} pendente em: {} (só o botão Aplicar do card aplica).".format(pid, state))


if __name__ == "__main__":
    asyncio.run(main())
