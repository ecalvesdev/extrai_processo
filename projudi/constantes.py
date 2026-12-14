"""URLs e timeouts do Projudi TJGO."""

from __future__ import annotations

BASE_URL = "https://projudi.tjgo.jus.br"

URL_SERVENTIAS = "Usuario?PaginaAtual=9"
URL_BUSCA_PROCESSO = "BuscaProcesso?PaginaAtual=4"

# Login é confirmado pelo botão do painel (sem timeout).
TEMPO_PAGINA_SEGUNDOS = 30
TEMPO_BUSCA_CAPA_SEGUNDOS = 12
TEMPO_DOWNLOAD_PDF_SEGUNDOS = 900  # 15 min — autos grandes

# Frases usadas na detecção de "sem acesso" (comparação normalizada).
TEXTOS_SEM_ACESSO = (
    "nao possui acesso",
    "não possui acesso",
    "sem acesso",
    "acesso negado",
    "solicitar acesso",
    "voce nao tem permissao",
    "você não tem permissão",
    "sem permissao para visualizar",
    "sem permissão para visualizar",
)

# Variações de rótulo do controle que abre a janela / gera o PDF completo.
TEXTOS_GERAR_PDF = (
    "baixar o processo",
    "baixar processo",
    "baixar pdf",
    "gerar pdf",
    "pdf de processo",
    "pdf do processo",
    "processo completo",
    "gerar processo em pdf",
    "gerar pdf do processo",
    "exportar pdf",
)
