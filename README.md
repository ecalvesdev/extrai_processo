# Pré-processador Projudi/TJGO

Extrai, classifica e organiza texto de PDFs de processos Projudi (TJGO).  
Não analisa mérito, não calcula valores e não altera os PDFs originais.

## Instalação

```bash
pip install -r requirements.txt
```

OCR opcional (páginas só-imagem):

```bash
pip install pytesseract Pillow
```

Requer Tesseract OCR instalado no sistema, idioma `por`.

## Uso

```bash
python preprocessar.py --entrada PASTA_PDFS --saida PASTA_SAIDA
```

Sem limite de páginas: autos com 240, 500 ou 1000+ páginas são processados por completo (com progresso no console).

## Saídas (por processo)

Em `saida/<numero_do_processo>/`:

| Arquivo | Conteúdo |
|---------|----------|
| `triagem.csv` | Classificação por documento |
| `linha_do_tempo.csv` | Movimentações em ordem |
| `achados.json` | Valores/datas/OABs/frases (só LER/REDUZIDA) |
| `{numero}_Para_Leitura.pdf` | Páginas originais dos docs que ficaram (LER/REDUZIDA/REVISAO) — sem resumir |
| `{numero}_Relatorio_Documentos.csv` | O que FICOU e o que SAIU (motivo) |
| `{numero}_texto_para_ia.txt` | Texto das páginas mantidas (LER/REDUZIDA) |
| `preservacao.csv` | Conferência de valores e datas entre o original e o PDF para leitura |
| `cobertura.md` | Cobertura técnica do processamento |
| `imagens/` | PNG 90 dpi (REVISAO_VISUAL sem OCR útil) |

Na raiz de `saida/`: `resumo_geral.csv` (uma linha por PDF; o painel acumula os lotes) e `resumo_lote.csv` (só o último lote). O painel grava também `relatorio_lote_<data>.csv`, com a situação de **todos** os itens, inclusive falhas e sem acesso, pronto para abrir no Excel.

## Painel desktop (.exe) — recomendado

`ExtraiProcesso.exe` (na raiz) é um arquivo único (Python, PyMuPDF e fontes embutidos): basta enviar o `.exe`, sem instalar nada no destino.
O painel tem dois modos, escolhidos no topo à esquerda:

- **Baixar do Projudi**: captura os autos e já gera o PDF para leitura.
- **PDFs do computador**: escolha PDFs ou uma pasta e clique em Processar. Uma falha não interrompe os demais.

A tabela mostra a situação de cada item. Clique nos contadores para filtrar, dê duplo clique para abrir o PDF para leitura e use **Refazer falhas** para repetir só o que não deu certo.

As preferências ficam em `%APPDATA%\ExtraiProcesso\config.json` e o log técnico em `%APPDATA%\ExtraiProcesso\logs\` (só no seu computador; contém números de processo).

Para gerar de novo o executável: `powershell -ExecutionPolicy Bypass -File build_exe.ps1`.
Rodar sem compilar: `python painel_app.py`. Teste sem janela: `ExtraiProcesso.exe --autoteste ARQ.pdf PASTA`.
OCR (Tesseract) não vai no exe; páginas só-imagem seguem como REVISAO_VISUAL.

## Captura Projudi (RPA)

Modo **Baixar do Projudi** no painel (`python painel_app.py`):

1. Informe a **serventia** (como aparece no Projudi) e os números. Pode colar de planilha ou texto, vários por linha, ou importar `.txt`/`.csv`. O painel avisa quando o dígito verificador não confere.
2. Ajuste as pastas: **PDFs brutos** (`pasta_bruta`, download do Chrome) e **resultados** (`pasta_saida`, pré-processador).
3. Opcionais, desmarcados por padrão: **Pedir acesso quando eu não tiver permissão** e **Pular processos que já têm resultado**.
4. Clique em **Baixar processos**. O login é **manual** (Acesso Corporativo + autenticador), **sem limite de tempo**. Quando aparecer a tela **Serventias Disponíveis**, clique em **Já fiz o login** no painel. A automação seleciona a serventia, busca cada processo, marca **todos** os arquivos, clica em **Gerar Processo em PDF**, salva `{numero}.pdf` na pasta bruta, gera o resumo e volta à busca para o próximo.

Proteções:

- O número da capa e o do PDF são conferidos com o solicitado. Se forem de outro processo, o item vira falha e o arquivo não é salvo com o número errado.
- O Chrome e o login são reaproveitados no lote seguinte. Use **Encerrar Chrome** para sair; fechar o painel também fecha esse Chrome.
- Se a sessão expirar no meio do lote, o painel pede o login de novo e continua do mesmo processo.
- Processo com mais de um volume: só o volume marcado na tela do Projudi é baixado, e o Registro avisa.

Requisitos: Google Chrome instalado; Selenium 4.20+ (ChromeDriver via Selenium Manager ou `runtime/drivers/chromedriver.exe`). Credenciais não ficam em `.env`.

Testes (sem browser):

```bash
python -I testes_projudi/run_tests.py
```

Para incluir a captura ponta a ponta, com o Chrome real contra um Projudi falso em `127.0.0.1` (nunca acessa o TJGO), defina antes `EXTRAI_E2E=1`.

## Coleta

Pipeline **Etapa 1** (inventário → separação Projudi → documentos → triagem → evidências literais → `pacote_ia` → auditoria V1–V14). Spec: [`prompt_coleta_projudi.md`](prompt_coleta_projudi.md).

Não substitui `preprocessar.py` (filtro/resumo para leitura). A coleta gera CSVs/JSONL estruturados e pacote compacto; o painel continua apontando ao pré-processador.

```bash
python -I coletar.py --entrada "PASTA_OU_PDF" --saida "PASTA_SAIDA" --modo piloto --seed 42
python -I coletar.py --entrada "PASTA_OU_PDF" --saida "PASTA_SAIDA" --modo lote --seed 42
python -I coletar.py --entrada "PASTA_OU_PDF" --saida "PASTA_SAIDA"
```

Opções: `--pdf-piloto`, `--relatorio-manual`, `--xlsx` (exige openpyxl), `--retomar`, `--seed`, `--max-caracteres-pacote`, `--dpi` (default 90).

Saída: `saida/<CNJ_ou_SEM_CNJ>/<sha256>/` com `texto/`, `imagens/` (só `PENDENCIA_VISUAL`), CSVs, `blocos.jsonl`, `pacote_ia/`, `cobertura.md`, `validacoes.csv`; na raiz, `resumo_geral.csv`.

Auditoria: V1–V14 internas; **V7b** = C08 (advogados) sem overlap com carimbo `Usuário:…- Data:` (critério V3 do prompt de coleta). O carimbo do exportador nunca conta como ADV.

Testes sintéticos (stdlib, sem pytest):

```bash
python -I testes_coleta/run_tests.py
```
