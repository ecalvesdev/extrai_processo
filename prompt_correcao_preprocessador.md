# Correção preprocessar.py — spec do usuário

Corrigir `preprocessar.py` conforme revisão. Corrija SÓ o que está errado; não reescreva o que funciona. Não altere o painel além do necessário para artefatos novos/renomeados.

PDF de teste real:
`uploads/4b444290-eedf-4411-b167-e6ed654ff0af/Report01797265667164.pdf`
(processo 5569998-64.2019.8.09.0051, ~239 págs)

## 1. Bug da página 81 — corte do rodapé

Hoje o corpo é cortado na PRIMEIRA linha `Processo: NÚMERO`. Na p.81 o número do processo aparece no CORPO da petição e de novo no rodapé; o corte errado descarta o texto com `R$ 6.289,63`.

Correção: usar a linha `Processo:` que vem **logo antes** de `Movimentacao N :` (rodapé Projudi), não a primeira ocorrência no texto.

Evidência: p.81 tem `Processo:` no meio + rodapé com `Movimentacao 30` e valor causa `R$ 3.344,40` no rodapé (não confundir com 6.289,63 do corpo).

## 2. Validações novas V6 e V7 (além das V1–V5 existentes)

- **V6**: toda página marcada só-imagem deve ter `len(corpo.strip()) < 60` após remover rodapé. Se marcar só-imagem com corpo ≥60 → FALHA.
- **V7**: todo valor `R$` encontrado no `texto_bruto` (ou no corpo após corte CORRETO) de páginas pertencentes a docs LER/REDUZIDA deve aparecer no **texto final** gerado para a IA. Incluir explicitamente `6.289,63` da p.81. Restaure a geração de `texto_para_ia.txt` (ou `{numero}_texto_para_ia.txt`) com os corpos LER/REDUZIDA — isso NÃO é “resumo narrativo”; é o texto das páginas mantidas. Mantenha também `{numero}_Para_Leitura.pdf` e `{numero}_Relatorio_Documentos.csv` se já existirem.

## 3. Ordem das regras INVERTIDA (crítico)

Nova prioridade ao classificar:
1. **Ignorar por nome de arquivo / categoria inequívoca** (estatuto, portaria, termo de posse, decreto, RG/CPF/CNH/doc pessoal, AR/rastreio Correios, tabela guia locomoção `ato_ordinatorio_recolher_guia_de_locomocao`, procuração da instituição/cartório PJ dirigente, etc.) **VENCE** gatilhos de palavra-chave 4.1 genéricos (honor, acordo, R$, alvar…) e a regra “petição/manifestação = LER”.
2. **Única exceção** que força LER mesmo nesses casos: **citação de um dos 4 advogados** (nome ou OAB: iuri breno, eduardo rezende, gustavo ribeiro, leonardo gonzaga, leonardo rocha; OABs 52.403, 16.555, 46.827, 46.499 e variantes sem ponto).
3. Depois: regras de LER por tipo (petição, sentença, etc.), gatilhos 4.1 restantes, boletos REDUZIDA, etc.
4. Cada decisão deve gravar em `motivo` **qual passo** a tomou (ex.: `IGNORAR|categoria_arquivo:estatuto`, `LER|excecao_quatro_advogados`, `LER|4.2:peticao`, `REVISAO_VISUAL|procuracao2019`).

Refatore `classificar_documento` para essa ordem. Não destrua helpers que ainda sirvam.

## 4. Procurações só-imagem — regras explícitas por arquivo

- `procuracao2019.pdf` → REVISAO_VISUAL
- procuração do bispo / instituição (ex.: nome com bispo, ou procuração cartório/tabelionato da PJ sem os 4) → IGNORAR
- `procuracao_assinada.pdf` → REVISAO_VISUAL **somente se** houver pista dos 4 advogados; senão IGNORAR

Ajuste matching case-insensitive no nome do arquivo.

## 5. PNG só para REVISAO_VISUAL

Documentos IGNORAR **não** geram PNG. Confirme que `aplicar_ocr_ou_png` / export só roda para `REVISAO_VISUAL`.

## 6. p.146 — decisão do usuário

`Mandado Cumprido`, arquivo `2904181.pdf`, página só rodapé (só-imagem, sem corpo). **IGNORAR** com motivo explícito (`IGNORAR|mandado_cumprido_so_imagem_sem_valor`) — confirmado que não há texto/valor no corpo.

## 7. V8 — regressão (dados que não podem sumir)

Monte uma tabela/lista de checagem no código (ou fixture) e valide que o texto final (e/ou achados) ainda contém, para ESTE processo:
- valores das atualizações de débito relevantes (pelo menos incluir `6.289,63` e outros valores fortes se listáveis a partir da saída anterior em `saida_reteste_report` / `saida_painel`)
- os dois substabelecimentos
- o bloqueio
- o alvará
- os 15 boletos (LEITURA_REDUZIDA ok)

Se não conseguir listar os 15 boletos/valores exatos, derive da saída existente do mesmo PDF; documente a lista usada em comentário/constante `REGRESSAO_V8`.

## 8. Meta de economia

Após processar o PDF real: ≥55 páginas IGNORAR e ≤140_000 caracteres no texto final, **sem afrouxar V8**. Se não atingir, NÃO force IGNORAR o que V8 exige; explique o motivo no relatório.

## 9. Entrega

- Diff resumido
- Antes vs depois (contagens LER/REDUZIDA/IGNORAR/REVISAO, chars texto, págs ignoradas)
- Resultado V1–V8
- Amostras da triagem (10 linhas: misturar FICOU/SAIU)
- Decisão p.146 aplicada
- Se meta economia falhou: por quê

## Como trabalhar

Patch em `preprocessar.py`. Salve saída em `saida_correcao/`.
Painel: só o necessário para artefatos novos/renomeados.
