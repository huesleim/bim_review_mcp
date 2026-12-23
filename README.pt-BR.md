# revit-qa-mcp

Servidor MCP que confere um modelo do Revit contra regras de acessibilidade e deixa o Claude propor correções que **uma pessoa precisa aprovar**.

[English](README.md)

![Relatório: cobertura por regra, uma rampa reprovada, uma porta e um card de aprovação](docs/img/demo.gif)

Cobre quatro itens da NBR 9050:2020 e um QA geral do modelo (ambientes, tags, revisões, sobreposições, números de prancha, avisos do Revit). Cada elemento termina em um de três estados: **atende**, **não atende** ou **não deu para verificar**. Dado que falta no modelo nunca conta como aprovado.

> É apoio à revisão, não laudo. Confira a norma antes de alterar o projeto.

## Ver sem Revit

```
git clone <este repositório>
cd revit-qa-mcp
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
revit-qa-mcp demo
```

`demo` abre o relatório no navegador com dados fictícios. `revit-qa-mcp demo --save relatorio.html` grava um arquivo único.

## Regras

| Item | O que mede | Limite |
|---|---|---|
| 6.11.2.2 | Espaço livre junto à maçaneta | 0,60 m no lado de abertura, 0,30 m no oposto |
| 6.11.2.4 | Largura da folha da porta | 0,80 m, tolerância de 20 mm |
| 4.3.4 | Maior círculo que cabe no ambiente | Ø 1,50 m |
| 6.6.2.1 | Inclinação de cada segmento de rampa, conforme o desnível | 8,33% até 0,80 m, 6,25% até 1,00 m, 5% até 1,50 m |

Cada regra é uma ficha (`Rule`) em [`nbr9050.py`](src/revit_qa_mcp/nbr9050.py). O motor em [`normcheck.py`](src/revit_qa_mcp/normcheck.py) não conhece nenhuma regra, então uma norma nova entra sem mexer no resto. Os limites ficam em [`example_rules.json`](src/revit_qa_mcp/data/example_rules.json).

Arquitetura, instalação no Revit, o que já foi testado e os limites conhecidos estão no [README em inglês](README.md).

O código foi escrito com o Claude. O texto e as figuras da norma são da ABNT e não estão aqui.
