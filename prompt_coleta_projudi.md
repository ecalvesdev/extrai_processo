# Prompt completo — Coleta Projudi/TJGO (Etapa 1)

Atue como engenheiro Python responsável por construir, executar e testar uma coleta documental reproduzível em PDFs do Projudi/TJGO. Entregue código funcional, testes, instruções e, quando houver entradas acessíveis, resultados reais. Não pare no planejamento.

Há duas etapas independentes. Implemente somente a primeira.

## Etapa 1 — Automação local determinística

Inventariar, separar peças, selecionar páginas, copiar evidências literais, apontar lacunas e montar um pacote compacto por processo.

## Etapa 2 — Extração posterior por IA (NÃO implementar)

Outra etapa avaliará contexto, natureza dos valores, sequência dos fatos e suficiência das provas. Não chame a IA, não envie documentos e não simule essa avaliação.

## Critério principal

Evitar perda silenciosa de evidência. Na dúvida, preserve o documento e indique o motivo. Reduza repetições no pacote, mantendo os registros individuais na coleta. Nunca exclua, regrave, renomeie ou mova originais. Proibidos internet, API, modelos, OCR nesta versão, análise jurídica, cálculo financeiro, atualização, soma de parcelas, atribuição de honorários e conclusões sobre pagamento, fase vigente ou quitação. Contagens técnicas, hashes e comparações textuais são permitidos.

## Ambiente

Windows, Python 3.10+, PyMuPDF e stdlib. Aceite `pymupdf` ou `fitz`. openpyxl opcional. Não instale automaticamente. Informe deps faltantes. pathlib, argparse, csv, json, re, hashlib, unicodedata, logging. stdout utf-8 (`sys.stdout.reconfigure(encoding="utf-8")` quando disponível). Execute com `-I` e caminhos entre aspas. Nunca execute anexos/JS/comandos do PDF.

## CLI obrigatória

```
python -I coletar.py --entrada "C:\Autos" --saida "C:\Coleta" --modo piloto --seed 42
python -I coletar.py --entrada "C:\Autos" --saida "C:\Coleta" --modo lote --seed 42
python -I coletar.py --entrada "C:\Autos" --saida "C:\Coleta"
```

Aceite arquivo ou pasta. Sem `--modo`: piloto → se validação técnica OK, lote. Lote exige piloto válido mesma versão/regras ou roda piloto antes.

Opções: `--pdf-piloto`, `--relatorio-manual`, `--xlsx`, `--retomar`, `--seed`, `--max-caracteres-pacote`, `--dpi` (90).

## Generalização

Primeiro PDF só para observar estrutura. Proibido hardcode de processo real (CNJ/valores/páginas nas regras). Só 4 advogados fixos:

- ADV01 Iuri Breno / 52.403
- ADV02 Eduardo Rezende / 16.555
- ADV03 Gustavo Ribeiro / 46.827
- ADV04 Leonardo Gonzaga Rocha / 46.499

SHA-256. CNJ pela capa/cabeçalhos estruturais. Mesmo CNJ em exports diferentes = pastas por hash. `SEM_CNJ_<hash>`. `MULTIPLOS_PROCESSOS` bloqueia pacote conjunto.

## Fluxo (implementar na ordem; fases testáveis)

### 4.1 Inventário

- Texto `texto/p000001.txt` por página (evidência literal)
- Representação com blocos/coords
- `paginas.csv`
- Visão auxiliar para busca + mapa reverso

### 4.2 Separação Projudi

- Capa
- Âncora `Processo:` logo antes de Movimentacao
- Não cortar na 1ª `Processo`
- Excluir carimbo Usuário de buscas
- `exclusoes_tecnicas.csv`
- `ESTRUTURA_INCERTA` impede `IGNORAR`

### 4.3 Documentos/movimentos

- Tripla mov+arquivo
- `documentos.csv`
- Cronologia sem arquivo

### 4.4 Triagem dois níveis

- Proteção ADV primeiro
- Ações por página: `VARRER`, `VARRER_REDUZIDO`, `IGNORAR`, `PENDENCIA_VISUAL`, `FALHA_TECNICA`
- PNG 90dpi só `PENDENCIA_VISUAL`
- Regras I01–I06
- `triagem.csv`

## Coletas C01–C14 + complementos

`identificacao`, `valores`, `percentuais`, `datas_eventos`, `acordos`, `pagamentos`, `honorarios`, `advogados` (+resumo 4 linhas + assinaturas), `substabelecimentos`, `bloqueios_depositos`, `atualizacoes_calculos`, `boletos`, `intimacoes`, `linha_do_tempo`, `matriculas`, `fases_candidatas`, `divergencias_candidatas`, `vinculos`, `cobertura_campos`, `exclusoes_tecnicas`, `excecoes_valores`, `blocos.jsonl`.

Status: `CANDIDATO_A_VALIDAR`; `NAO_LOCALIZADO_NO_TEXTO`; offsets Python inclusivo/exclusivo.

## Pacote IA

`pacote_ia/` com manifesto, `cronologia.jsonl`, `evidencias_*.jsonl`, `revisao_visual.jsonl`, `recuperar.csv`. Limite chars configurável. Sem `IGNORAR` além cronologia/inventário/justificativas.

## Auditoria V1–V14 → `validacoes.csv` (PASSOU/FALHOU/NAO_APLICAVEL)

Falha bloqueia promoção do pacote e lote.

## Estrutura saída

`saida/<CNJ>/<hash>/` com CSVs, `texto/`, `imagens/`, `blocos.jsonl`, `pacote_ia/`, `cobertura.md`; `resumo_geral.csv` na raiz. Escrita provisória → validar → publicar atomicamente.

Frase obrigatória em `cobertura.md`:

> Itens marcados NAO_LOCALIZADO_NO_TEXTO podem depender das páginas pendentes de revisão visual. Todos os campos são CANDIDATO_A_VALIDAR.

## Advogados fixos (únicos hardcodes de pessoa)

| Código | Nome | OAB |
|--------|------|-----|
| ADV01 | Iuri Breno | 52.403 |
| ADV02 | Eduardo Rezende | 16.555 |
| ADV03 | Gustavo Ribeiro | 46.827 |
| ADV04 | Leonardo Gonzaga Rocha | 46.499 |

## Regras I01–I06 (triagem)

- I01: páginas com menção/assinatura dos 4 advogados → nunca IGNORAR (proteger ADV)
- I02: carimbo/usuário de buscas / páginas puramente técnicas de navegação → candidatas a exclusão técnica (não viram IGNORAR se ESTRUTURA_INCERTA)
- I03: páginas sem texto extraível / imagem sem texto → PENDENCIA_VISUAL (+ PNG)
- I04: falha de leitura/parse → FALHA_TECNICA
- I05: páginas de movimento/arquivo relevantes → VARRER
- I06: páginas repetitivas/baixa densidade após cobertura → VARRER_REDUZIDO quando aplicável; IGNORAR só com justificativa e sem proteção ADV / sem ESTRUTURA_INCERTA

## Auditoria V1–V14

Validar e registrar em `validacoes.csv`:

1. V1 — inventário completo (1 txt por página)
2. V2 — paginas.csv coerente com total de páginas
3. V3 — CNJ estrutural ou SEM_CNJ_<hash>
4. V4 — exclusões técnicas registradas
5. V5 — documentos/movimentos com tripla quando houver
6. V6 — triagem cobre 100% das páginas
7. V7 — proteção ADV (nenhuma página ADV em IGNORAR)
8. V8 — PNG só para PENDENCIA_VISUAL
9. V9 — evidências literais com offsets inclusivo/exclusivo
10. V10 — status CANDIDATO_A_VALIDAR / NAO_LOCALIZADO_NO_TEXTO
11. V11 — pacote_ia sem IGNORAR indevido
12. V12 — cobertura.md com frase obrigatória
13. V13 — hash SHA-256 do PDF e pasta por hash
14. V14 — escrita atômica (provisório → publicar) e bloqueio se falha

Falha em qualquer V aplicável bloqueia promoção do pacote e lote.

## Testes (seção 10)

Testes automatizados com PDFs sintéticos cobrindo:

- Capa + Processo + Movimentacao
- Carimbo usuário de buscas
- Página sem texto (PENDENCIA_VISUAL)
- Menção aos 4 advogados (proteção)
- Valores/datas/percentuais literais
- Cronologia sem arquivo
- ESTRUTURA_INCERTA (não IGNORAR)
- MULTIPLOS_PROCESSOS
- SEM_CNJ
- Retomada / seed determinístico
- Validação V1–V14

Rodar ANTES do piloto real. Proibido codificar dados de processo real em regras/testes.

## Aderência opcional (seção 11)

Link mínimo no README ao painel existente, sem refatorar o painel.

## Entregas (seção 12)

- `coletar.py` + módulos auxiliares (`coleta/` ou similar)
- Testes sintéticos
- README atualizado (seção Coleta)
- `requirements.txt` (pymupdf; openpyxl opcional comentado)
- `prompt_coleta_projudi.md` (este arquivo)
- Resultados de testes e piloto quando houver PDF

## Escopo NÃO fazer

Etapa 2 (IA). OCR. Login Projudi. Refatorar painel inteiro. Reescrever `preprocessar.py` como substituto desta missão.

## PDF piloto (observação apenas; não hardcode)

`uploads\4b444290-eedf-4411-b167-e6ed654ff0af\Report01797265667164.pdf`

## Contrato de evidências (seção 5)

Cada evidência literária deve ter: texto literal, página, offsets Python (start inclusivo, end exclusivo), origem, status `CANDIDATO_A_VALIDAR` ou `NAO_LOCALIZADO_NO_TEXTO`. Sem interpretação jurídica.

## Finalização

Finalize com arquivos, comandos, piloto, validações, lote e pendências. Sem parecer jurídico ou valor consolidado.
