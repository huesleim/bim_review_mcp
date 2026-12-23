# Snapshot schema (v1)

JSON read-only exportado do Revit (`/revit_qa/snapshot`); todas as checagens de QA rodam no servidor sobre ele.
Só vistas colocadas em pranchas entram (escopo = o que é entregue).

| Campo | Conteúdo |
|---|---|
| `project` | `number`, `discipline`, `stage`, `title` (parâmetros de projeto "Número do projeto", "Disciplina (Sigla)", "Etapa") |
| `levels[]` | `name`, `elevation_m` |
| `sheets[]` | `id`, `number`, `name`, `revision` (revisão corrente), `export_name` (nome que o script de exportação geraria), `group` (categoria = pasta do navegador de projeto das pranchas, ex. `03_LEGAL`; `null` se ilegível) |
| `views[]` | `id`, `name`, `type` (ex. `FloorPlan`), `level`, `sheet` (número da prancha) |
| `tags[]` | `id`, `view`, `category` (`Spot Elevation` para cotas de nível), `text` (texto exibido; `?` quando o rótulo está vazio) |
| `rooms[]` | `id`, `number`, `name`, `area_m2`, `placed`, `enclosed` (`placed` e área > 0), `level` |
| `revisions[]` | `id`, `seq`, `number`, `date` (texto como no Revit), `description`, `sheets[]` (números de pranchas que mostram a revisão) |
| `schedules[]` | `id`, `name`, `schedule_total`, `drawing_count` (só quando a tabela não tem filtros: total do modelo na mesma categoria) |
| `doors[]` | `id`, `mark`, `type`, `level`, `width_m`, `pull_clear_m`/`push_clear_m` (espaço junto à maçaneta; `null` = livre até o alcance do raio, chave ausente = não medido), `flip_*` (o mesmo no outro batente), geometria (`pt`, `hand`, `facing`, `wall_w`) |
| `ramps[]` | um item por segmento: `id`, `mark`, `level`, `rise_m` (desnível), `length_m` (projeção horizontal); `null` = não medido, com o motivo em `note` |
| `warnings[]` | `text` (descrição do aviso do Revit), `ids[]` (elementos com problema, até 20). Agrupados por texto no servidor |
| `links[]` | `name`, `kind` (`revit`/`cad`), `loaded`, `status` (enum do Revit, ex. `NotFound`), `instances` (0 = sem referência no modelo) |
| `project_params[]` | `key` (id do parâmetro), `name`, `value`, `readonly`: campos de texto das Informações do Projeto (editáveis pela aba Projeto, com confirmação) |
| `collect_notes[]` | avisos do coletor (ex.: navegador de pranchas ilegível) |
| `model_file` | `path`, `modified` (data do arquivo; vazio se o modelo nunca foi salvo) |
| `doors[]` | `id`, `level`, `mark`, `type`, `width_m`, `host`, `pull_clear_m`/`push_clear_m` (espaço livre junto à maçaneta no lado de abertura / lado oposto, ao longo da parede; `null` = livre até 1,5 m), `pull_by`/`push_by` (elemento que limita). Sentidos: constantes `DOOR_LATCH_SIGN`/`DOOR_SWING_SIGN` em rqa_snapshot.py (conferir no modelo de teste) |
| `annotations[]` | `id`, `view`, `kind` (`text`/`dimension`), `bbox` `[xmin, ymin, xmax, ymax]` em pés, coordenadas da vista |

## Achados (saída das checagens)

Cada achado também traz `count` (ocorrências) e `items[]` (uma por ocorrência: `ids[]`, `view_id` opcional) quando agrupa várias, e `group` (categoria da prancha). `show_in_revit` aceita uma ocorrência. Avisos do Revit: só os que casam com `rules.revit_warnings.keep_keywords` entram.

Cada achado: `id` (contagem 1, 2, 3... na ordem da lista: Erros, Apontamentos, Melhoria), `check`, `category` (`erro`/`apontamento`/`melhoria`, configurável em `rules.categories`),
`severity` (`error`/`warn`/`info`), `message`, `sheet` (prancha onde está, quando a vista está numa prancha), `level`, `ids[]`
(elementos a selecionar) e `view_id` (vista, prancha ou tabela a abrir). Sem `ids` nem `view_id` o achado não tem local
no modelo (ex.: data de revisão). `show_in_revit` e o botão do relatório usam `view_id` e `ids`.

## Checagens implementadas

`elevation_tags`, `rooms`, `tag_values`, `revision_table`, `count_mismatch`, `overlaps`, `sheet_numbers`, `export_names`, `revit_warnings`,
mais uma por ficha de norma em `nbr9050.RULES`: `door_clearance`, `door_width`, `turning_circle`, `ramp_slope`.

## Ainda não cobertas (roadmap)

- Legenda x desenho (tipos desenhados vs. itens da legenda): precisa coletar tipos por vista e itens da legenda.
- "Espaço fechado sem ambiente": precisa geometria (ex. `SpatialElementGeometryCalculator` / detecção de recintos).
- Demais itens da NBR 9050 (corredor, sanitário, vagas): medida nova no snapshot + ficha nova em `nbr9050.RULES`.
- Portas de duas folhas: a maçaneta fica no meio; hoje o batente usado é a borda externa da largura.
