"""Constantes, advogados fixos, ações de triagem e rótulos I01–I06."""

from __future__ import annotations

from dataclasses import dataclass

VERSAO_REGRAS = "coleta-projudi-v1"
DPI_PADRAO = 90
MAX_CARACTERES_PACOTE_PADRAO = 120_000
STATUS_CANDIDATO = "CANDIDATO_A_VALIDAR"
STATUS_NAO_LOCALIZADO = "NAO_LOCALIZADO_NO_TEXTO"

# Ações de triagem (contrato Etapa 1)
ACAO_VARRER = "VARRER"
ACAO_VARRER_REDUZIDO = "VARRER_REDUZIDO"
ACAO_IGNORAR = "IGNORAR"
ACAO_PENDENCIA_VISUAL = "PENDENCIA_VISUAL"
ACAO_FALHA_TECNICA = "FALHA_TECNICA"

ACOES_TRIAGEM = frozenset(
    {
        ACAO_VARRER,
        ACAO_VARRER_REDUZIDO,
        ACAO_IGNORAR,
        ACAO_PENDENCIA_VISUAL,
        ACAO_FALHA_TECNICA,
    }
)

# Regras I01–I06
I01 = "I01"
I02 = "I02"
I03 = "I03"
I04 = "I04"
I05 = "I05"
I06 = "I06"

I_LABELS = {
    I01: "protecao_advogados_fixos",
    I02: "carimbo_usuario_buscas_ou_tecnica",
    I03: "pagina_sem_texto_pendencia_visual",
    I04: "falha_tecnica_leitura",
    I05: "movimento_arquivo_relevante",
    I06: "baixa_densidade_ou_repetitiva",
}

# Únicos hardcodes de pessoa
@dataclass(frozen=True)
class AdvogadoFixo:
    codigo: str
    nome: str
    oab: str
    oab_digitos: str


ADVOGADOS_FIXOS: tuple[AdvogadoFixo, ...] = (
    AdvogadoFixo("ADV01", "Iuri Breno", "52.403", "52403"),
    AdvogadoFixo("ADV02", "Eduardo Rezende", "16.555", "16555"),
    AdvogadoFixo("ADV03", "Gustavo Ribeiro", "46.827", "46827"),
    AdvogadoFixo("ADV04", "Leonardo Gonzaga Rocha", "46.499", "46499"),
)

# Nomes normalizados para busca (sem acento, lower)
ADVOGADOS_NOMES_BUSCA: tuple[str, ...] = (
    "iuri breno",
    "eduardo rezende",
    "gustavo ribeiro",
    "leonardo gonzaga",
    "leonardo rocha",
    "leonardo gonzaga rocha",
)

OABS_BUSCA: tuple[str, ...] = tuple(
    x for a in ADVOGADOS_FIXOS for x in (a.oab, a.oab_digitos)
)

FRASE_COBERTURA_OBRIGATORIA = (
    "Itens marcados NAO_LOCALIZADO_NO_TEXTO podem depender das páginas "
    "pendentes de revisão visual. Todos os campos são CANDIDATO_A_VALIDAR."
)

# Limiar de texto "sem conteúdo útil" (chars após strip)
LIMITE_TEXTO_VAZIO = 40

RESULTADO_VALIDACAO = ("PASSOU", "FALHOU", "NAO_APLICAVEL")
