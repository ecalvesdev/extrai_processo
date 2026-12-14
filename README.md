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
| `cobertura.md` | Cobertura técnica do processamento |
| `imagens/` | PNG 90 dpi (REVISAO_VISUAL sem OCR útil) |

Na raiz de `saida/`: `resumo_geral.csv` (uma linha por PDF).

## Painel desktop (.exe) — recomendado

`ExtraiProcesso.exe` (na raiz) é um arquivo único (Python, PyMuPDF e fontes embutidos): basta enviar o `.exe`, sem instalar nada no destino.
Escolha os PDFs, a pasta onde salvar os resultados (fica memorizada em `%APPDATA%\ExtraiProcesso\config.json`) e clique em Processar.

Para gerar de novo o executável: `powershell -ExecutionPolicy Bypass -File build_exe.ps1`.
Rodar sem compilar: `python painel_app.py`. Teste sem janela: `ExtraiProcesso.exe --autoteste ARQ.pdf PASTA`.
OCR (Tesseract) não vai no exe; páginas só-imagem seguem como REVISAO_VISUAL.

## Captura Projudi (RPA)

Aba **Baixar do Projudi** no painel (`python painel_app.py`):

1. Informe a **serventia** (como aparece no Projudi) e a lista de números (um por linha).
2. Ajuste as pastas: **PDFs brutos** (`pasta_bruta`, download do Chrome) e **resultados** (`pasta_saida`, pré-processador).
3. Checkbox **Pedir acesso se não tiver permissão** fica desmarcado por padrão (opcional).
4. Clique em **Abrir Projudi e baixar**. O login é **manual** (Acesso Corporativo + autenticador), **sem limite de tempo**. Quando aparecer a tela **Serventias Disponíveis**, clique em **Já fiz o login** no painel. A automação seleciona a serventia, busca cada processo, marca **todos** os arquivos, clica em **Gerar Processo em PDF**, salva `{numero}.pdf` na pasta bruta, gera o resumo e volta à busca para o próximo. Abas **Sucessos** e **Sem acesso** listam o resultado.

Requisitos: Google Chrome instalado; Selenium 4.20+ (ChromeDriver via Selenium Manager ou `runtime/drivers/chromedriver.exe`). Credenciais não ficam em `.env`.

Testes unitários (sem browser):

```bash
python -I testes_projudi/run_tests.py
```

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
