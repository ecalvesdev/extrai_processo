#!/usr/bin/env python3
"""Pré-processador de PDFs Projudi/TJGO: extrai, classifica e organiza texto."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import pymupdf

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------------------
# OCR opcional
# ---------------------------------------------------------------------------
_HAS_OCR = False
try:
    import pytesseract  # type: ignore
    from PIL import Image  # type: ignore

    _HAS_OCR = True
except ImportError:
    pytesseract = None  # type: ignore
    Image = None  # type: ignore

# ---------------------------------------------------------------------------
# Constantes / padrões
# ---------------------------------------------------------------------------
ACAO_LER = "LER"
ACAO_REDUZIDA = "LEITURA_REDUZIDA"
ACAO_IGNORAR = "IGNORAR"
ACAO_REVISAO = "REVISAO_VISUAL"
ACAO_MARCADOR = "MARCADOR"  # só no PDF reduzido / timeline (não é triagem)

ADVOGADOS_NOMES = (
    "iuri breno",
    "eduardo rezende",
    "gustavo ribeiro",
    "leonardo gonzaga",
    "leonardo rocha",
)
OABS = (
    "52.403",
    "52403",
    "16.555",
    "16555",
    "46.827",
    "46827",
    "46.499",
    "46499",
)
GATILHOS_SUBSTRING = (
    "honor",
    "acordo",
    "transa",
    "substabel",
    "sucumb",
    "alvar",
    "deposit",
    "bloque",
    "penhor",
    "quita",
)

RE_PROCESSO_LINHA = re.compile(
    r"^Processo:\s*([\d./\-]+)", re.IGNORECASE | re.MULTILINE
)
RE_MOVIMENTACAO = re.compile(
    r"^Movimentacao\s+(\d+)\s*:\s*(.*)$", re.IGNORECASE | re.MULTILINE
)
RE_ARQUIVO = re.compile(
    r"^Arquivo\s+(\d+):\s*(.+?)\s*-\s*Pag\.(\d+)/(\d+)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
RE_ASSINADO_EM = re.compile(
    r"Documento\s+(?:Assinado e\s+)?Publicado Digitalmente em "
    r"(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})",
    re.IGNORECASE,
)
RE_ASSINADO_POR = re.compile(
    r"^Assinado por\s+(.+?)(?::\d+)?\s*$", re.IGNORECASE | re.MULTILINE
)
RE_USUARIO_CARIMBO = re.compile(
    r"^Usu[aá]rio:\s*(.+?)\s*-\s*Data:", re.IGNORECASE | re.MULTILINE
)
RE_VALOR_RS = re.compile(
    r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}|\d{1,3}(?:\.\d{3})*,\d{2}"
)
RE_PERCENT = re.compile(r"\d{1,3}(?:[.,]\d+)?\s*%")
RE_DATA = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
RE_OAB = re.compile(
    r"\bOAB(?:/[A-Z]{2})?\s*[nNº°.]?\s*([\d.]+)", re.IGNORECASE
)
RE_VALOR_CAUSA = re.compile(
    r"Valor\s+da\s+[Cc]ausa\s*[:.]?\s*(R\$\s*[\d.,]+|[\d.,]+)",
    re.IGNORECASE,
)

# Capa (aceita "Processo:", "Processo nº", "Nº do Processo")
RE_CAPA_PROCESSO = re.compile(
    r"(?:N[ºo°.]?\s*(?:do\s+)?[Pp]rocesso|[Pp]rocesso)\s*"
    r"(?:n[ºo°.]?|[:.])?\s*([\d./\-]+)",
    re.IGNORECASE,
)
RE_CNJ = re.compile(r"\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}")
RE_CAPA_JUIZO = re.compile(
    r"(?:Ju[ií]zo|Vara|Comarca)\s*[:.]?\s*(.+?)(?:\n|$)", re.IGNORECASE
)
RE_CAPA_TIPO = re.compile(
    r"(?:Tipo\s+da\s+[Aa][cç][aã]o|[Aa][cç][aã]o)\s*[:.]?\s*(.+?)(?:\n|$)",
    re.IGNORECASE,
)
RE_CAPA_FASE = re.compile(r"[Ff]ase\s*[:.]?\s*(.+?)(?:\n|$)", re.IGNORECASE)
RE_CAPA_RECEB = re.compile(
    r"[Dd]ata\s+(?:de\s+)?[Rr]ecebimento\s*\.*:\s*"
    r"(\d{2}/\d{2}/\d{4}(?:\s+\d{2}:\d{2}:\d{2})?)",
    re.IGNORECASE,
)
RE_VALOR_PRESERVACAO = re.compile(
    r"R\$\s?\d{1,3}(?:\.\d{3})*,\d{2}"
)
RE_DATA_PRESERVACAO = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")
RE_MARCADOR_TITULO = re.compile(
    r"arquiv|desarquiv|suspens|sobrestamento|extin|baixa|"
    r"tr[aâ]nsito|remessa|redistribu|migra",
    re.IGNORECASE,
)
RE_CAPA_POLO = re.compile(
    r"(?:Polo\s+[Aa]tivo|Autor(?:a|es)?|Requerente(?:s)?|"
    r"Polo\s+[Pp]assivo|R[eé]u(?:s)?|Requerido(?:a|s)?|"
    r"Exequente(?:s)?|Executado(?:a|s)?)\s*[:.]?\s*(.+?)(?:\n|$)",
    re.IGNORECASE,
)

CORPO_SO_IMAGEM_LIMITE = 60

# Regressão V8 — baseline de um processo de referência
# processo 5569998-64.2019.8.09.0051 (Report Projudi ~239 págs).
# Não afrouxar: valores/substabelecimentos/bloqueio/alvará/boletos devem permanecer.
REGRESSAO_V8 = {
    "processo": "5569998-64.2019.8.09.0051",
    "valores_fortes": (
        "6.289,63",
        "4.816,45",
        "3.846,33",
        "1.957,99",
    ),
    "substabelecimentos_min": 2,
    "bloqueio_markers": (
        "sisbajud",
        "protocolo_sisbajud",
        "bloqueio",
    ),
    "alvara_markers": ("alvara", "alvará"),
    "boletos_paginas_min": 15,
    "boleto_arquivo_ref": "fabiodarochaboletos.pdf",
}

META_IGNORAR_PAGS_MIN = 55
META_TEXTO_CHARS_MAX = 140_000


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------
def normalizar(texto: str) -> str:
    """Remove acentos e lower-case para matching."""
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return sem_acento.lower()


def contem_normalizado(haystack: str, needle: str) -> bool:
    return normalizar(needle) in normalizar(haystack)


def safe_null(valor: Optional[str]) -> Optional[str]:
    if valor is None:
        return None
    v = valor.strip()
    return v if v else None


def nao_localizado(valor: Optional[str]) -> str:
    v = safe_null(valor)
    return v if v else "não localizado"


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
@dataclass
class RodapeInfo:
    processo: Optional[str] = None
    mov_num: Optional[int] = None
    mov_titulo: Optional[str] = None
    arquivo_num: Optional[int] = None
    arquivo_nome: Optional[str] = None
    pag_doc: Optional[int] = None
    pag_doc_total: Optional[int] = None
    data_juntada: Optional[str] = None
    assinante: Optional[str] = None
    usuario_exportacao: Optional[str] = None
    texto_rodape: str = ""


@dataclass
class Pagina:
    n: int  # 1-based
    texto_bruto: str
    corpo: str
    rodape: RodapeInfo
    so_imagem: bool = False


@dataclass
class Documento:
    paginas: list[Pagina]
    mov_num: Optional[int]
    mov_titulo: Optional[str]
    arquivo_num: Optional[int]
    arquivo_nome: Optional[str]
    assinante: Optional[str]
    data_juntada: Optional[str]
    acao: str = ACAO_LER
    motivo: str = ""
    ocr_texto: str = ""
    metadados_extra: dict[str, Any] = field(default_factory=dict)
    # Campos de timeline / PDF reduzido (não alteram triagem)
    fonte_data: str = ""
    data_display: str = ""
    data_aprox_vizinha: bool = False
    tem_marcador: bool = False
    pag_neste_pdf: str = "ausente"

    @property
    def pag_ini(self) -> int:
        return self.paginas[0].n

    @property
    def pag_fim(self) -> int:
        return self.paginas[-1].n

    @property
    def corpo_completo(self) -> str:
        return "\n".join(p.corpo for p in self.paginas).strip()

    @property
    def texto_bruto_completo(self) -> str:
        return "\n".join(p.texto_bruto for p in self.paginas)

    @property
    def tripla(self) -> tuple[Optional[int], Optional[int], Optional[str]]:
        return (self.mov_num, self.arquivo_num, self.arquivo_nome)


@dataclass
class Achado:
    pagina_fisica: int
    movimentacao: Optional[int]
    documento: Optional[str]
    trecho: str
    valor_bruto: str
    tipo: str = "geral"

    def as_dict(self) -> dict[str, Any]:
        return {
            "pagina_fisica": self.pagina_fisica,
            "movimentacao": self.mov_num_or_null(),
            "documento": self.documento,
            "trecho": self.trecho,
            "valor_bruto": self.valor_bruto,
            "tipo": self.tipo,
        }

    def mov_num_or_null(self) -> Optional[int]:
        return self.movimentacao


@dataclass
class CapaInfo:
    processo: Optional[str] = None
    juizo: Optional[str] = None
    tipo_acao: Optional[str] = None
    fase: Optional[str] = None
    data_recebimento: Optional[str] = None
    valor_causa: Optional[str] = None
    polos: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Etapa 2 — Separar corpo / rodapé
# ---------------------------------------------------------------------------
def _candidato_e_rodape_projudi(trecho: str) -> bool:
    """Evita cortar capa: exige marcadores típicos do rodapé Projudi.

    Não usa 'Goiânia' sozinho — aparece no juízo da capa.
    """
    n = normalizar(trecho)
    return any(
        k in n
        for k in (
            "movimentacao",
            "arquivo ",
            "documento assinado e publicado",
            "assinado por",
            "usuario:",
            "localizar pelo codigo",
        )
    )


def localizar_inicio_rodape(texto: str) -> int:
    """Índice da linha 'Processo:' imediatamente anterior a 'Movimentacao N :'.

    No Projudi o rodapé começa em Processo: … e segue com Movimentacao.
    Não usar a 1ª ocorrência de Processo: no texto (pode estar no corpo).
    """
    m_mov = RE_MOVIMENTACAO.search(texto)
    if m_mov:
        prefixo = texto[: m_mov.start()]
        ultimo = -1
        for m in RE_PROCESSO_LINHA.finditer(prefixo):
            fim_linha = prefixo.find("\n", m.start())
            linha = prefixo[m.start() : fim_linha if fim_linha >= 0 else len(prefixo)]
            if re.match(r"^Processo:\s*[\d./\-]+", linha, re.IGNORECASE):
                ultimo = m.start()
        if ultimo >= 0:
            return ultimo

    # Fallback seguro se não houver Movimentacao: 1º Processo: com marcadores
    for m in RE_PROCESSO_LINHA.finditer(texto):
        fim_linha = texto.find("\n", m.start())
        linha = texto[m.start() : fim_linha if fim_linha >= 0 else len(texto)]
        if not re.match(r"^Processo:\s*[\d./\-]+", linha, re.IGNORECASE):
            continue
        candidato = texto[m.start() :]
        if _candidato_e_rodape_projudi(candidato):
            return m.start()
    linhas = texto.splitlines(keepends=True)
    offset = 0
    for i, linha in enumerate(linhas):
        if re.match(r"^Processo:\s*[\d./\-]+", linha.strip(), re.IGNORECASE):
            candidato = "".join(linhas[i:])
            if _candidato_e_rodape_projudi(candidato):
                return offset
        offset += len(linha)
    return -1


def juntar_titulo_quebrado(linhas_rodape: list[str]) -> list[str]:
    """Se título da movimentação quebrar em 2 linhas, junta."""
    if not linhas_rodape:
        return linhas_rodape
    out: list[str] = []
    i = 0
    while i < len(linhas_rodape):
        linha = linhas_rodape[i]
        m = re.match(r"^(Movimentacao\s+\d+\s*:\s*)(.*)$", linha, re.IGNORECASE)
        if m and i + 1 < len(linhas_rodape):
            prox = linhas_rodape[i + 1].strip()
            titulo = m.group(2).strip()
            if prox and (
                prox.upper().startswith("ARQUIVO")
                or normalizar(prox).startswith("goiania")
            ):
                # título completo na mesma linha; próxima é campo seguinte
                out.append(linha)
                i += 1
                continue
            if prox and not re.match(
                r"^(Arquivo|Processo|Documento|Assinado|Localizar|Usu[aá]rio|Valor|GOI)",
                prox,
                re.IGNORECASE,
            ):
                # próxima linha é continuação do título
                out.append(f"{m.group(1)}{titulo} {prox}".rstrip())
                i += 2
                continue
        out.append(linha)
        i += 1
    return out


def parsear_rodape(texto_rodape: str) -> RodapeInfo:
    linhas = [ln.rstrip() for ln in texto_rodape.splitlines()]
    linhas = juntar_titulo_quebrado(linhas)
    texto = "\n".join(linhas)
    info = RodapeInfo(texto_rodape=texto)

    m = RE_PROCESSO_LINHA.search(texto)
    if m:
        info.processo = m.group(1).strip()

    m = RE_MOVIMENTACAO.search(texto)
    if m:
        info.mov_num = int(m.group(1))
        info.mov_titulo = m.group(2).strip() or None

    m = RE_ARQUIVO.search(texto)
    if m:
        info.arquivo_num = int(m.group(1))
        info.arquivo_nome = m.group(2).strip()
        info.pag_doc = int(m.group(3))
        info.pag_doc_total = int(m.group(4))

    m = RE_ASSINADO_EM.search(texto)
    if m:
        info.data_juntada = m.group(1).strip()

    m = RE_ASSINADO_POR.search(texto)
    if m:
        info.assinante = m.group(1).strip()

    m = RE_USUARIO_CARIMBO.search(texto)
    if m:
        info.usuario_exportacao = m.group(1).strip()

    return info


def separar_corpo_rodape(texto_bruto: str) -> tuple[str, RodapeInfo]:
    idx = localizar_inicio_rodape(texto_bruto)
    if idx < 0:
        return texto_bruto.strip(), RodapeInfo()
    corpo = texto_bruto[:idx].rstrip()
    rodape_txt = texto_bruto[idx:]
    return corpo, parsear_rodape(rodape_txt)


# ---------------------------------------------------------------------------
# Etapa 1 — Extrair páginas
# ---------------------------------------------------------------------------
def _abrir_pdf(pdf_path: Path) -> Any:
    """Abre o PDF ou explica, em português, por que não dá para usar."""
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{pdf_path.name} está corrompido ou não é um PDF.") from exc
    problema = ""
    if not doc.is_pdf:
        problema = "não é um PDF."
    elif doc.needs_pass:
        problema = "está protegido por senha."
    elif len(doc) == 0:
        problema = "não tem páginas."
    if problema:
        doc.close()
        raise ValueError(f"{pdf_path.name} {problema}")
    return doc


def numeros_no_inicio_do_pdf(pdf_path: Path, max_paginas: int = 5) -> list[str]:
    """Números CNJ citados nas primeiras páginas, na ordem em que aparecem."""
    doc = _abrir_pdf(pdf_path)
    try:
        texto = "\n".join(doc[i].get_text() or "" for i in range(min(max_paginas, len(doc))))
    finally:
        doc.close()
    return list(dict.fromkeys(RE_CNJ.findall(texto)))


def extrair_paginas(pdf_path: Path) -> list[Pagina]:
    """Extrai todas as páginas — sem limite de quantidade (PDFs podem ter 240+)."""
    doc = _abrir_pdf(pdf_path)
    paginas: list[Pagina] = []
    try:
        total = len(doc)
        # progresso a cada 50 págs ou ~10% (o que for menor), útil em autos longos
        passo = max(1, min(50, max(total // 10, 1)))
        for i in range(total):
            page = doc[i]
            texto_bruto = page.get_text() or ""
            corpo, rodape = separar_corpo_rodape(texto_bruto)
            so_imagem = len(corpo.strip()) < CORPO_SO_IMAGEM_LIMITE
            paginas.append(
                Pagina(
                    n=i + 1,
                    texto_bruto=texto_bruto,
                    corpo=corpo,
                    rodape=rodape,
                    so_imagem=so_imagem,
                )
            )
            n = i + 1
            if total >= 50 and (n % passo == 0 or n == total):
                print(f"  Extração: {n}/{total} páginas", flush=True)
    finally:
        doc.close()
    return paginas


# ---------------------------------------------------------------------------
# Etapa 3 — Agrupar documentos
# ---------------------------------------------------------------------------
def tripla_pagina(p: Pagina) -> tuple[Optional[int], Optional[int], Optional[str]]:
    r = p.rodape
    return (r.mov_num, r.arquivo_num, r.arquivo_nome)


def agrupar_documentos(paginas: list[Pagina]) -> list[Documento]:
    if not paginas:
        return []
    docs: list[Documento] = []
    atual_paginas = [paginas[0]]
    atual_tripla = tripla_pagina(paginas[0])

    for p in paginas[1:]:
        t = tripla_pagina(p)
        # Páginas sem rodapé (capa) ou sem mov: agrupar com anterior só se
        # tripla idêntica; capa fica documento próprio se sem mov.
        mesma = t == atual_tripla and (
            t[0] is not None or t[1] is not None or t[2] is not None
        )
        if mesma:
            atual_paginas.append(p)
        else:
            docs.append(_doc_de_paginas(atual_paginas))
            atual_paginas = [p]
            atual_tripla = t
    docs.append(_doc_de_paginas(atual_paginas))
    return docs


RE_DATA_MOV_SEM_ARQUIVO = re.compile(
    r"do\s+dia\s+(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})",
    re.IGNORECASE,
)


def _data_evento_paginas(paginas: list[Pagina], rodape: RodapeInfo) -> Optional[str]:
    """Data da juntada/evento: rodapé digital, publicação ou 'do dia …'."""
    if rodape.data_juntada:
        return rodape.data_juntada
    for p in paginas:
        blob = p.texto_bruto or ""
        m = RE_ASSINADO_EM.search(blob)
        if m:
            return m.group(1).strip()
        m = RE_DATA_MOV_SEM_ARQUIVO.search(blob)
        if m:
            return m.group(1).strip()
        m = RE_DATA_MOV_SEM_ARQUIVO.search(p.corpo or "")
        if m:
            return m.group(1).strip()
    return None


def _doc_de_paginas(paginas: list[Pagina]) -> Documento:
    # Preferir metadados da última página com rodapé preenchido
    rodape = RodapeInfo()
    for p in reversed(paginas):
        if p.rodape.mov_num is not None or p.rodape.arquivo_nome:
            rodape = p.rodape
            break
        if p.rodape.processo or p.rodape.assinante:
            rodape = p.rodape
    if rodape.mov_num is None and rodape.arquivo_nome is None:
        rodape = paginas[0].rodape
    return Documento(
        paginas=paginas,
        mov_num=rodape.mov_num,
        mov_titulo=rodape.mov_titulo,
        arquivo_num=rodape.arquivo_num,
        arquivo_nome=rodape.arquivo_nome,
        assinante=rodape.assinante,
        data_juntada=_data_evento_paginas(paginas, rodape),
    )


# ---------------------------------------------------------------------------
# Capa
# ---------------------------------------------------------------------------
def _numero_da_capa(blob: str) -> Optional[str]:
    """Nº do processo na capa: CNJ completo primeiro; senão o 1º com dígitos.

    Exigir dígitos evita capturar pontuação solta («Processo ..»), que viraria
    nome de pasta e gravaria o resultado fora da pasta de saída.
    """
    achados = [m.group(1).strip(" ./-") for m in RE_CAPA_PROCESSO.finditer(blob)]
    for n in achados:
        if RE_CNJ.fullmatch(n):
            return n
    return next((n for n in achados if sum(c.isdigit() for c in n) >= 5), None)


def extrair_capa(paginas: list[Pagina]) -> CapaInfo:
    capa = CapaInfo()
    # Capa tipicamente páginas iniciais sem rodapé completo
    textos = []
    for p in paginas[:5]:
        if "1. Dados Processo" in p.texto_bruto or "Dados Processo" in p.texto_bruto:
            textos.append(p.texto_bruto)
        elif p.rodape.mov_num is None and p.n <= 3:
            textos.append(p.texto_bruto)
    if not textos and paginas:
        textos.append(paginas[0].texto_bruto)
    blob = "\n".join(textos)

    capa.processo = _numero_da_capa(blob)
    m = RE_CAPA_JUIZO.search(blob)
    if m:
        capa.juizo = m.group(1).strip()
    m = RE_CAPA_TIPO.search(blob)
    if m:
        capa.tipo_acao = m.group(1).strip()
    m = RE_CAPA_FASE.search(blob)
    if m:
        capa.fase = m.group(1).strip()
    m = RE_CAPA_RECEB.search(blob)
    if m:
        capa.data_recebimento = m.group(1).strip()
    m = RE_VALOR_CAUSA.search(blob)
    if m:
        capa.valor_causa = m.group(1).strip()
    for m in RE_CAPA_POLO.finditer(blob):
        polo = m.group(0).strip()
        if polo and polo not in capa.polos:
            capa.polos.append(polo)
    return capa


def obter_numero_processo(
    paginas: list[Pagina], capa: CapaInfo, pdf_stem: str
) -> str:
    if capa.processo:
        return capa.processo
    for p in paginas:
        if p.rodape.processo:
            return p.rodape.processo
    m = re.search(r"\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}", pdf_stem)
    if m:
        return m.group(0)
    return pdf_stem


# ---------------------------------------------------------------------------
# Etapa 4 — Classificação
# ---------------------------------------------------------------------------
def texto_busca_gatilhos(doc: Documento) -> str:
    """Corpo sem rodapé; se só-imagem, título + nome arquivo."""
    if all(p.so_imagem for p in doc.paginas):
        partes = [doc.mov_titulo or "", doc.arquivo_nome or ""]
        return " ".join(partes)
    return doc.corpo_completo


def tem_gatilho_41(texto: str) -> bool:
    n = normalizar(texto)
    for nome in ADVOGADOS_NOMES:
        if normalizar(nome) in n:
            return True
    for oab in OABS:
        if oab.replace(".", "") in n.replace(".", "") or oab in texto:
            return True
    for g in GATILHOS_SUBSTRING:
        if normalizar(g) in n:
            return True
    if "r$" in n or RE_VALOR_RS.search(texto):
        return True
    return False


def indica_ler_42(titulo: str, arquivo: str) -> tuple[bool, str]:
    blob = f"{titulo} {arquivo}"
    n = normalizar(blob)

    # Certidão: só tipos relevantes (não inexistência de conexas — ver 4.3)
    if "certidao" in n:
        if "inexistencia" in n and "conex" in n:
            return False, ""
        if any(
            k in n
            for k in (
                "valor",
                "bloque",
                "penhor",
                "custas",
                "cenopes",
                "alvara",
                "arquiv",
            )
        ):
            return True, "4.2 certidão de valor/bloqueio/penhora/custas/CENOPES/alvará/arquivamento"

    # Termo: relevante, exceto termo de posse (4.3)
    if "termo" in n and "termo de posse" not in n:
        return True, "4.2 indica LER: termo"

    regras: list[tuple[str, str]] = [
        ("peticao", "petição"),
        ("manifestacao", "manifestação"),
        ("juntada de peticao", "juntada de petição"),
        ("peticao inicial", "petição inicial"),
        ("planilha", "planilha"),
        ("calculo", "cálculo"),
        ("demonstrativo", "demonstrativo"),
        ("acordo", "acordo"),
        ("minuta", "minuta"),
        ("decisao", "decisão"),
        ("sentenca", "sentença"),
        ("acordao", "acórdão"),
        ("comprovante", "comprovante"),
        ("extrato", "extrato"),
        ("sisbajud", "sisbajud"),
        ("renajud", "renajud"),
        ("alvara", "alvará"),
        ("substabelecimento", "substabelecimento"),
        ("habilitacao", "habilitação"),
        ("desabilitacao", "desabilitação"),
        ("notificacao", "notificação"),
        ("procuracao", "procuração"),
        ("comprovante de matricula", "comprovante de matrícula"),
        ("matricula", "matrícula"),
        ("intimacao", "intimação"),
        ("juntada de documento", "juntada de documento"),
    ]

    for chave, rotulo in regras:
        if chave in n:
            if chave == "procuracao":
                return True, f"4.2 procuração (avaliar 4.4): {rotulo}"
            return True, f"4.2 indica LER: {rotulo}"

    # Despacho com conteúdo decisório
    if "despacho" in n:
        if any(
            k in n
            for k in (
                "decisor",
                "defer",
                "indef",
                "determina",
                "homolog",
                "julga",
                "concede",
                "nega",
            )
        ):
            return True, "4.2 despacho com conteúdo decisório"
    return False, ""


def e_boleto_guia(titulo: str, arquivo: str, corpo: str) -> bool:
    blob = normalizar(f"{titulo} {arquivo} {corpo[:800]}")
    return any(
        k in blob
        for k in (
            "boleto",
            "recibo pagador",
            "representacao do codigo de barras",
            "representação do código de barras",
            "guia de recolhimento",
            "guia_gru",
            "dam ",
        )
    ) or ("codigo de barras" in blob and "boleto" in blob)


def e_procuracao(titulo: str, arquivo: str) -> bool:
    """Documento cuja natureza principal é procuração (não petição/manifestação)."""
    n = normalizar(f"{titulo} {arquivo}")
    if "procuracao" not in n and "procuração" not in n:
        return False
    # Manifestação/petição que apenas indica/anexa procuração → 4.2, não 4.4
    if any(
        k in n
        for k in (
            "manifestacao",
            "peticao",
            "indicacao_procuracao",
            "indicacao procuracao",
        )
    ):
        return False
    return True


def cita_quatro_advogados(texto: str) -> bool:
    n = normalizar(texto)
    for nome in ADVOGADOS_NOMES:
        if normalizar(nome) in n:
            return True
    for oab in OABS:
        digits = re.sub(r"\D", "", oab)
        if digits and digits in re.sub(r"\D", "", texto):
            # evitar falso positivo curto: exigir contexto OAB ou nome próximo
            if "oab" in n or normalizar(oab) in n or oab in texto:
                return True
            if digits in n.replace(".", ""):
                return True
    return False


def e_ignorar_43(doc: Documento) -> tuple[bool, str]:
    """IGNORAR por nome/categoria inequívoca. Motivo sem prefixo IGNORAR|."""
    titulo = doc.mov_titulo or ""
    arquivo = doc.arquivo_nome or ""
    corpo = doc.corpo_completo
    blob = normalizar(f"{titulo} {arquivo}")
    arquivo_n = normalizar(arquivo)
    corpo_n = normalizar(corpo)

    # Estatuto / regimento
    if any(k in blob for k in ("estatuto", "regimento")):
        return True, "categoria_arquivo:estatuto"

    # Termo de posse, portaria, decreto (aceita colado no nome do arquivo)
    if any(
        k in blob
        for k in (
            "termo de posse",
            "termodeposse",
            "portaria",
        )
    ) or re.search(r"\bport[._]", arquivo_n) or re.search(r"decreto(?!u)", blob):
        return True, "categoria_arquivo:portaria_posse_decreto"

    # Documento pessoal
    if any(
        k in blob
        for k in (
            "documentopessoal",
            "documento pessoal",
            " documento_rg",
            "_rg.",
            "_cpf",
            " cnh",
            "_cnh",
            "identidade",
        )
    ) or (
        all(p.so_imagem for p in doc.paginas)
        # «rg» só como sigla: solto, casava com «urgência», «cargo», «embargos»...
        and re.search(r"(?<![a-z])rg(?![a-z])|cpf|cnh|identidade", blob)
    ):
        return True, "categoria_arquivo:doc_pessoal"

    # AR / rastreio Correios
    if any(
        k in blob
        for k in (
            "aviso de recebimento",
            "rastreio",
            "correios",
            " ar ",
            "_ar.",
            "objeto:",
        )
    ) or ("ar-" in blob and "correio" in blob):
        return True, "categoria_arquivo:ar_correios"

    # Tabelas mandado / guias locomoção
    if "ato_ordinatorio_recolher_guia_de_locomocao" in blob or (
        "guia de locomocao" in blob or "guia_de_locomocao" in blob
    ):
        return True, "categoria_arquivo:guia_locomocao"

    # Mandado modelo
    if "mandado expedido" in blob or (
        "mandado" in blob and "citacao" in corpo_n and "modelo" in corpo_n
    ):
        if not tem_gatilho_41(corpo) and not tem_gatilho_41(blob):
            return True, "mandado_modelo_sem_valor"

    # Mov sem arquivo — administrativas
    if doc.arquivo_nome is None and doc.arquivo_num is None:
        movs_admin = (
            "autos conclusos",
            "processo distribuido",
            "mudanca de assunto processual",
            "termino da suspensao",
            "processo arquivado",
            "processo desarquivado",
            "desarquivado",
        )
        tn = normalizar(titulo)
        for m in movs_admin:
            if m in tn:
                return True, f"mov_administrativa:{titulo}"
        if "despacho" in tn and (
            "suspensao" in tn or "sobrestamento" in tn or "->" in titulo
        ):
            if "suspens" in tn or "sobrest" in tn:
                return True, f"despacho_suspensao:{titulo}"

    # Certidão inexistência ações conexas
    if "inexistencia" in blob and "conex" in blob:
        return True, "certidao_inexistencia_conexas"
    if "certidao" in blob and "acoes conexas" in blob:
        return True, "certidao_inexistencia_conexas"

    # Procuração cartório / bispo / instituição PJ dirigente
    if "procuracao" in blob:
        if any(
            k in blob or k in corpo_n
            for k in (
                "tabelionato",
                "cartorio",
                "cartório",
                "bispo",
                "domwashington",
                "dom washington",
                "procuracao bastante que faz",
                "procuração bastante que faz",
            )
        ) and not cita_quatro_advogados(f"{titulo} {arquivo} {corpo}"):
            return True, "categoria_arquivo:procuracao_instituicao"

    # Ato ordinatório padrão prazo sem valor —
    # NÃO ignorar se pede manifestação da parte (pode ter conteúdo útil)
    if "ato ordinatorio" in blob or "ato_ordinatorio" in blob:
        if any(
            k in blob or k in corpo_n
            for k in (
                "manifest",
                "parte autora",
                "parte exequente",
                "impugn",
                "contrarrazo",
            )
        ):
            return False, ""
        if not tem_gatilho_41(corpo) and not tem_gatilho_41(blob):
            if "prazo" in blob or "prazo" in corpo_n or "intim" in blob:
                return True, "ato_ordinatorio_prazo_sem_valor"

    return False, ""


def arquivo_norm_stem(arquivo: str) -> str:
    """Nome do arquivo normalizado (case-insensitive, sem path)."""
    return normalizar(Path(arquivo or "").name)


def e_mandado_cumprido_so_imagem(doc: Documento) -> bool:
    """Mandado cumprido só-imagem: não descartar sem revisão visual."""
    titulo_n = normalizar(doc.mov_titulo or "")
    so_imagem = all(p.so_imagem for p in doc.paginas) or (
        len(doc.corpo_completo.strip()) < CORPO_SO_IMAGEM_LIMITE
    )
    return "mandado cumprido" in titulo_n and so_imagem


def classificar_procuracao_especial(
    doc: Documento, _so_imagem: bool = False
) -> Optional[tuple[str, str]]:
    """Regras explícitas por nome de arquivo (case-insensitive).

    Não depende de e_procuracao(): títulos como 'Petição Enviada' não podem
    anular procuracao2019 / bispo / procuracao_assinada.
    """
    arq = arquivo_norm_stem(doc.arquivo_nome or "")
    if "procuracao" not in arq:
        return None
    texto_proc = f"{doc.mov_titulo or ''} {doc.arquivo_nome or ''} {doc.corpo_completo}"
    tem_quatro = cita_quatro_advogados(texto_proc)

    if "procuracao2019" in arq:
        return ACAO_REVISAO, "REVISAO_VISUAL|procuracao2019"

    # bispo / instituição (também coberto em e_ignorar_43; reforço por nome)
    if any(
        k in arq
        for k in ("bispo", "domwashington", "tabelionato", "cartorio")
    ):
        if tem_quatro:
            return ACAO_LER, "LER|excecao_quatro_advogados"
        return ACAO_IGNORAR, "IGNORAR|categoria_arquivo:procuracao_instituicao"

    if "procuracao_assinada" in arq:
        if tem_quatro:
            return ACAO_REVISAO, "REVISAO_VISUAL|procuracao_assinada_quatro_advogados"
        return ACAO_IGNORAR, "IGNORAR|procuracao_assinada_sem_quatro"

    return None


def extrair_outorgante_procuracao(corpo: str) -> Optional[str]:
    padroes = [
        re.compile(
            r"(?:OUTORGANTE|Outorgante)\s*[:.]?\s*(.+?)(?:\n|$)", re.IGNORECASE
        ),
        re.compile(
            r"(?:procura[cç][aã]o.*?que\s+faz(?:em)?)\s+(.+?)(?:,|\n)",
            re.IGNORECASE,
        ),
    ]
    for p in padroes:
        m = p.search(corpo)
        if m:
            return m.group(1).strip()[:200]
    return None


def classificar_documento(doc: Documento) -> None:
    """Classifica com prioridade: categoria IGNORAR → exceção 4 advogados → LER/REDUZIDA."""
    titulo = doc.mov_titulo or ""
    arquivo = doc.arquivo_nome or ""
    corpo = doc.corpo_completo
    busca = texto_busca_gatilhos(doc)
    texto_quatro = f"{titulo} {arquivo} {corpo}"
    so_imagem = all(p.so_imagem for p in doc.paginas) or (
        len(corpo.strip()) < CORPO_SO_IMAGEM_LIMITE and bool(arquivo or titulo)
    )

    # Capa / sem movimentação
    if doc.mov_num is None and not arquivo:
        if any(
            "dados processo" in normalizar(p.texto_bruto) for p in doc.paginas
        ):
            doc.acao = ACAO_LER
            doc.motivo = "LER|capa"
            return
        if so_imagem:
            doc.acao = ACAO_REVISAO
            doc.motivo = "REVISAO_VISUAL|pagina_sem_rodape"
            return
        doc.acao = ACAO_LER
        doc.motivo = "LER|pagina_sem_rodape_duvida"
        return

    # Mandado cumprido só-imagem → REVISAO_VISUAL (conteúdo não conferido)
    if e_mandado_cumprido_so_imagem(doc):
        doc.acao = ACAO_REVISAO
        doc.motivo = "REVISAO_VISUAL|mandado_cumprido_so_imagem"
        return

    # Procurações — regras explícitas por arquivo (case-insensitive)
    esp = classificar_procuracao_especial(doc, so_imagem)
    if esp is not None:
        doc.acao, doc.motivo = esp
        outorgante = extrair_outorgante_procuracao(corpo)
        if outorgante:
            doc.metadados_extra["outorgante"] = outorgante
        if doc.data_juntada:
            doc.metadados_extra["data_procuracao"] = doc.data_juntada
        return

    # 1) IGNORAR por categoria inequívoca (vence 4.1/4.2 genéricos)
    ignora, motivo_ign = e_ignorar_43(doc)
    if ignora:
        if cita_quatro_advogados(texto_quatro):
            doc.acao = ACAO_LER
            doc.motivo = "LER|excecao_quatro_advogados"
            if so_imagem:
                doc.acao = ACAO_REVISAO
                doc.motivo = "REVISAO_VISUAL|excecao_quatro_advogados"
            return
        doc.acao = ACAO_IGNORAR
        doc.motivo = f"IGNORAR|{motivo_ign}"
        return

    # 2) Boletos/guias → LEITURA_REDUZIDA
    if e_boleto_guia(titulo, arquivo, corpo):
        doc.acao = ACAO_REDUZIDA
        doc.motivo = "LEITURA_REDUZIDA|boleto_guia"
        return

    # 3) Gatilhos 4.1 → LER (ou REVISAO se só-imagem)
    if tem_gatilho_41(busca):
        if so_imagem and not tem_gatilho_41(f"{titulo} {arquivo}"):
            pass
        else:
            if so_imagem:
                doc.acao = ACAO_REVISAO
                doc.motivo = "REVISAO_VISUAL|4.1_so_imagem"
            else:
                doc.acao = ACAO_LER
                doc.motivo = "LER|4.1"
            return

    # 4) Indicações 4.2 (petição/sentença/…)
    forcar_42, motivo_42 = indica_ler_42(titulo, arquivo)
    if forcar_42:
        so_procuracao_42 = e_procuracao(titulo, arquivo)
        if so_procuracao_42:
            pass  # decide abaixo em 4.4
        else:
            # motivo_42 já descreve o tipo; padroniza passo
            tipo = motivo_42.split(":")[-1].strip() if ":" in motivo_42 else motivo_42
            tipo_slug = normalizar(tipo).replace(" ", "_")[:40]
            if so_imagem:
                doc.acao = ACAO_REVISAO
                doc.motivo = f"REVISAO_VISUAL|4.2:{tipo_slug}"
            else:
                doc.acao = ACAO_LER
                doc.motivo = f"LER|4.2:{tipo_slug}"
            return

    # 5) Procurações restantes (natureza principal)
    if e_procuracao(titulo, arquivo):
        texto_proc = texto_quatro
        outorgante = extrair_outorgante_procuracao(corpo)
        if outorgante:
            doc.metadados_extra["outorgante"] = outorgante
        if doc.data_juntada:
            doc.metadados_extra["data_procuracao"] = doc.data_juntada
        if cita_quatro_advogados(texto_proc) or contem_normalizado(
            texto_proc, "substabel"
        ):
            if so_imagem:
                doc.acao = ACAO_REVISAO
                doc.motivo = "REVISAO_VISUAL|procuracao_quatro_ou_substabel"
            else:
                doc.acao = ACAO_LER
                doc.motivo = "LER|procuracao_quatro_ou_substabel"
            return
        doc.acao = ACAO_IGNORAR
        doc.motivo = (
            "IGNORAR|procuracao_sem_quatro "
            f"(outorgante={nao_localizado(outorgante)})"
        )
        return

    # 6) Só-imagem residual → REVISAO_VISUAL (nunca IGNORAR gera PNG)
    if so_imagem:
        doc.acao = ACAO_REVISAO
        doc.motivo = "REVISAO_VISUAL|so_imagem"
        return

    # Intimações
    if contem_normalizado(titulo, "intimacao") or contem_normalizado(
        titulo, "intimação"
    ):
        doc.acao = ACAO_LER
        doc.motivo = "LER|intimacao"
        return

    # Na dúvida → LEIA
    doc.acao = ACAO_LER
    doc.motivo = "LER|duvida"


# ---------------------------------------------------------------------------
# Etapa 4.7 — OCR / PNG
# ---------------------------------------------------------------------------
def aplicar_ocr_ou_png(
    pdf_path: Path, doc: Documento, pasta_imagens: Path
) -> None:
    if doc.acao != ACAO_REVISAO:
        return
    if not _HAS_OCR:
        _exportar_pngs(pdf_path, doc, pasta_imagens)
        doc.motivo += " | OCR indisponível — PNG gerado"
        return

    textos_ocr: list[str] = []
    try:
        pdf = pymupdf.open(pdf_path)
        for p in doc.paginas:
            page = pdf[p.n - 1]
            mat = pymupdf.Matrix(200 / 72, 200 / 72)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            ocr = pytesseract.image_to_string(img, lang="por") or ""
            textos_ocr.append(ocr.strip())
        pdf.close()
    except Exception as exc:  # noqa: BLE001
        doc.motivo += f" | OCR falhou ({exc})"
        _exportar_pngs(pdf_path, doc, pasta_imagens)
        return

    ocr_full = "\n".join(textos_ocr).strip()
    doc.ocr_texto = ocr_full
    # Curto/ruidoso → manter REVISAO_VISUAL + PNG
    limpo = re.sub(r"\s+", " ", ocr_full)
    if len(limpo) < 40 or _ocr_ruidoso(limpo):
        _exportar_pngs(pdf_path, doc, pasta_imagens)
        doc.motivo += " | OCR curto/ruidoso — PNG 90 dpi"
        return
    # OCR útil: anexar e elevar a LER se houver gatilho no OCR
    doc.motivo += " | OCR anexado [OCR]"
    if tem_gatilho_41(ocr_full) or indica_ler_42(doc.mov_titulo or "", doc.arquivo_nome or "")[0]:
        doc.acao = ACAO_LER
        doc.motivo += " → elevado a LER pelo OCR"


def _ocr_ruidoso(texto: str) -> bool:
    if not texto:
        return True
    alnum = sum(1 for c in texto if c.isalnum())
    return (alnum / max(len(texto), 1)) < 0.4


def _exportar_pngs(pdf_path: Path, doc: Documento, pasta_imagens: Path) -> None:
    pasta_imagens.mkdir(parents=True, exist_ok=True)
    pdf = pymupdf.open(pdf_path)
    try:
        for p in doc.paginas:
            page = pdf[p.n - 1]
            mat = pymupdf.Matrix(90 / 72, 90 / 72)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            out = pasta_imagens / f"p{p.n:04d}.png"
            pix.save(str(out))
    finally:
        pdf.close()


# ---------------------------------------------------------------------------
# Etapa 5 — Extrações estruturadas
# ---------------------------------------------------------------------------
FRASES_CHAVE = (
    "honorários",
    "honorarios",
    "acordo",
    "transação",
    "transacao",
    "substabelecimento",
    "sucumbência",
    "sucumbencia",
    "alvará",
    "alvara",
    "depósito",
    "deposito",
    "bloqueio",
    "penhora",
    "quitação",
    "quitacao",
    "homolog",
    "sisbajud",
    "renajud",
)


def extrair_achados(
    docs: list[Documento], usuarios_carimbo: set[str]
) -> list[Achado]:
    achados: list[Achado] = []
    for doc in docs:
        if doc.acao not in (ACAO_LER, ACAO_REDUZIDA):
            continue
        if doc.acao == ACAO_REDUZIDA:
            achados.extend(_na_pagina_certa(doc, _extrair_boleto(doc)))
            continue
        # Intimação: campos essenciais
        if contem_normalizado(doc.mov_titulo or "", "intimacao") or contem_normalizado(
            doc.arquivo_nome or "", "intimacao"
        ):
            achados.extend(_na_pagina_certa(doc, _extrair_intimacao(doc, usuarios_carimbo)))
        for p in doc.paginas:
            texto = p.corpo
            if doc.ocr_texto and p is doc.paginas[0]:
                texto = f"{texto}\n{doc.ocr_texto}".strip()
            achados.extend(
                _extrair_de_texto(
                    texto,
                    p.n,
                    doc,
                    usuarios_carimbo,
                    texto_bruto_pagina=p.texto_bruto,
                )
            )
    return achados


def _na_pagina_certa(doc: Documento, achados: list[Achado]) -> list[Achado]:
    """Aponta cada achado para a página do documento onde o valor está.

    Estes extratores leem o documento inteiro de uma vez. Sem isto, um dado da
    2ª página era atribuído à 1ª, a validação 5 acusava e o processo inteiro
    ficava sem resultado.
    """
    brutos = [(p.n, re.sub(r"\s+", "", p.texto_bruto or "")) for p in doc.paginas]
    for a in achados:
        valor = re.sub(r"\s+", "", a.valor_bruto or "")
        a.pagina_fisica = next((n for n, b in brutos if valor in b), a.pagina_fisica)
    return achados


_COM_ACENTO = {"a": "[aáàâã]", "e": "[eéê]", "i": "[ií]", "o": "[oóôõ]", "u": "[uúü]", " ": r"\s+"}


def _nome_literal(texto: str, nome: str) -> Optional[str]:
    """O nome exatamente como está escrito no texto (caixa e acentos)."""
    m = re.search("".join(_COM_ACENTO.get(c, re.escape(c)) for c in nome), texto, re.IGNORECASE)
    return m.group(0) if m else None


def _contexto(texto: str, start: int, end: int, raio: int = 80) -> str:
    a = max(0, start - raio)
    b = min(len(texto), end + raio)
    return re.sub(r"\s+", " ", texto[a:b]).strip()


def _extrair_de_texto(
    texto: str,
    pagina: int,
    doc: Documento,
    usuarios_carimbo: set[str],
    texto_bruto_pagina: str,
) -> list[Achado]:
    achados: list[Achado] = []
    nome_doc = doc.arquivo_nome or doc.mov_titulo

    for m in RE_VALOR_RS.finditer(texto):
        vb = m.group(0)
        if vb not in texto_bruto_pagina and vb not in texto:
            continue
        achados.append(
            Achado(
                pagina_fisica=pagina,
                movimentacao=doc.mov_num,
                documento=nome_doc,
                trecho=_contexto(texto, m.start(), m.end()),
                valor_bruto=vb,
                tipo="valor",
            )
        )

    for m in RE_PERCENT.finditer(texto):
        vb = m.group(0)
        achados.append(
            Achado(
                pagina_fisica=pagina,
                movimentacao=doc.mov_num,
                documento=nome_doc,
                trecho=_contexto(texto, m.start(), m.end()),
                valor_bruto=vb,
                tipo="percentual",
            )
        )

    for m in RE_DATA.finditer(texto):
        vb = m.group(1)
        achados.append(
            Achado(
                pagina_fisica=pagina,
                movimentacao=doc.mov_num,
                documento=nome_doc,
                trecho=_contexto(texto, m.start(), m.end()),
                valor_bruto=vb,
                tipo="data",
            )
        )

    for m in RE_OAB.finditer(texto):
        vb = m.group(0)
        achados.append(
            Achado(
                pagina_fisica=pagina,
                movimentacao=doc.mov_num,
                documento=nome_doc,
                trecho=_contexto(texto, m.start(), m.end()),
                valor_bruto=vb,
                tipo="oab",
            )
        )

    # Frases-chave
    n_texto = texto
    for frase in FRASES_CHAVE:
        for m in re.finditer(re.escape(frase), n_texto, re.IGNORECASE):
            achados.append(
                Achado(
                    pagina_fisica=pagina,
                    movimentacao=doc.mov_num,
                    documento=nome_doc,
                    trecho=_contexto(texto, m.start(), m.end()),
                    valor_bruto=m.group(0),
                    tipo="frase_chave",
                )
            )

    # Menções dos 4 advogados (nunca carimbo Usuário)
    for nome in ADVOGADOS_NOMES:
        for m in re.finditer(re.escape(nome), texto, re.IGNORECASE):
            trecho = _contexto(texto, m.start(), m.end())
            # rejeitar se for só o usuário de exportação
            if any(
                contem_normalizado(trecho, u) and "usuario" in normalizar(
                    _contexto(texto, max(0, m.start() - 40), m.end())
                )
                for u in usuarios_carimbo
                if u
            ):
                continue
            # se o match está na linha Usuário:
            linha_ini = texto.rfind("\n", 0, m.start()) + 1
            linha_fim = texto.find("\n", m.end())
            if linha_fim < 0:
                linha_fim = len(texto)
            linha = texto[linha_ini:linha_fim]
            if re.match(r"Usu[aá]rio:", linha, re.IGNORECASE):
                continue
            achados.append(
                Achado(
                    pagina_fisica=pagina,
                    movimentacao=doc.mov_num,
                    documento=nome_doc,
                    trecho=trecho,
                    valor_bruto=m.group(0),
                    tipo="advogado",
                )
            )

    # Blocos DrCalc / planilha
    if re.search(r"dr\s*calc|demonstrativo|planilha", texto, re.IGNORECASE):
        m = re.search(
            r"(.{0,40}(?:DrCalc|demonstrativo|planilha).{0,120})",
            texto,
            re.IGNORECASE | re.DOTALL,
        )
        if m:
            trecho = re.sub(r"\s+", " ", m.group(1)).strip()
            achados.append(
                Achado(
                    pagina_fisica=pagina,
                    movimentacao=doc.mov_num,
                    documento=nome_doc,
                    trecho=trecho,
                    valor_bruto=trecho[:120],
                    tipo="planilha_drcalc",
                )
            )

    return achados


def _extrair_boleto(doc: Documento) -> list[Achado]:
    texto = doc.corpo_completo
    nome_doc = doc.arquivo_nome or doc.mov_titulo
    pagina = doc.pag_ini
    achados: list[Achado] = []

    def add(tipo: str, valor: Optional[str], trecho: str) -> None:
        achados.append(
            Achado(
                pagina_fisica=pagina,
                movimentacao=doc.mov_num,
                documento=nome_doc,
                trecho=trecho,
                valor_bruto=nao_localizado(valor),
                tipo=tipo,
            )
        )

    m = RE_VALOR_RS.search(texto)
    add("boleto_valor", m.group(0) if m else None, m.group(0) if m else "não localizado")

    m = re.search(
        r"[Vv]encimento\s*[:.]?\s*(\d{2}/\d{2}/\d{4})", texto
    ) or RE_DATA.search(texto)
    add(
        "boleto_vencimento",
        m.group(1) if m else None,
        m.group(0) if m else "não localizado",
    )

    m = re.search(
        r"(?:parcela|sequ[eê]ncia|nosso\s+n[uú]mero)\s*[:.]?\s*([\w\-/\.]+)",
        texto,
        re.IGNORECASE,
    )
    add(
        "boleto_parcela_seq",
        m.group(1) if m else None,
        m.group(0) if m else "não localizado",
    )

    m = re.search(
        r"(?:data\s+do\s+documento|data\s+documento)\s*[:.]?\s*(\d{2}/\d{2}/\d{4})",
        texto,
        re.IGNORECASE,
    )
    add(
        "boleto_data_doc",
        m.group(1) if m else None,
        m.group(0) if m else "não localizado",
    )
    add("boleto_arquivo", nome_doc, nome_doc or "não localizado")
    return achados


def _extrair_intimacao(
    doc: Documento, usuarios_carimbo: set[str]
) -> list[Achado]:
    texto = doc.corpo_completo
    nome_doc = doc.arquivo_nome or doc.mov_titulo
    pagina = doc.pag_ini
    achados: list[Achado] = []

    data = doc.data_juntada
    m = RE_DATA.search(texto)
    if m and not data:
        data = m.group(1)
    achados.append(
        Achado(
            pagina_fisica=pagina,
            movimentacao=doc.mov_num,
            documento=nome_doc,
            trecho=f"data intimação: {nao_localizado(data)}",
            valor_bruto=nao_localizado(data),
            tipo="intimacao_data",
        )
    )

    m_ref = re.search(
        r"(?:movimenta[cç][aã]o|mov\.?)\s*(?:n[ºo°.]?\s*)?(\d+)",
        texto,
        re.IGNORECASE,
    )
    achados.append(
        Achado(
            pagina_fisica=pagina,
            movimentacao=doc.mov_num,
            documento=nome_doc,
            trecho=m_ref.group(0) if m_ref else "mov referida: não localizado",
            valor_bruto=m_ref.group(1) if m_ref else "não localizado",
            tipo="intimacao_mov_referida",
        )
    )

    m_dest = re.search(
        r"(?:destinat[aá]rio|intimado|para)\s*[:.]?\s*(.+?)(?:\n|$)",
        texto,
        re.IGNORECASE,
    )
    achados.append(
        Achado(
            pagina_fisica=pagina,
            movimentacao=doc.mov_num,
            documento=nome_doc,
            trecho=m_dest.group(0).strip() if m_dest else "destinatário: não localizado",
            valor_bruto=m_dest.group(1).strip() if m_dest else "não localizado",
            tipo="intimacao_destinatario",
        )
    )

    # Advogados citados (não carimbo; "Adv(s). de SGC" sem nome não prova)
    if re.search(r"Adv\(s\)\.?\s*de\s*SGC", texto, re.IGNORECASE):
        # só registra se houver nome explícito dos quatro
        if not cita_quatro_advogados(texto):
            achados.append(
                Achado(
                    pagina_fisica=pagina,
                    movimentacao=doc.mov_num,
                    documento=nome_doc,
                    trecho="Adv(s). de SGC sem nome — não prova intimação dos quatro",
                    valor_bruto="não localizado",
                    tipo="intimacao_advogados",
                )
            )
            return achados

    for nome in ADVOGADOS_NOMES:
        if contem_normalizado(texto, nome):
            # excluir carimbo
            if any(contem_normalizado(u, nome) for u in usuarios_carimbo):
                # ainda pode estar no corpo; checar linha Usuário
                pass
            achados.append(
                Achado(
                    pagina_fisica=pagina,
                    movimentacao=doc.mov_num,
                    documento=nome_doc,
                    trecho=nome,
                    valor_bruto=_nome_literal(texto, nome) or nome,
                    tipo="intimacao_advogado",
                )
            )
    return achados


# ---------------------------------------------------------------------------
# Etapa 6/7 — Saídas
# ---------------------------------------------------------------------------
def _eh_capa_doc(d: Documento) -> bool:
    return d.mov_num is None and not d.arquivo_nome


RE_FRASE_INI = re.compile(r"A movimenta[cç][aã]o:\s*\(", re.IGNORECASE)
RE_FRASE_FIM = re.compile(
    r"\)\s*do dia\s+(\d{2}/\d{2}/\d{4}(?:\s+\d{2}:\d{2}:\d{2})?)\s+"
    r"n[aã]o possui\s*\"?Arquivos\"?\.?",
    re.IGNORECASE | re.DOTALL,
)
FRASE_NAO_LOCALIZADA = "frase da movimentação não localizada no texto da página"
FRASE_TRUNCADA = " [trecho truncado]"


def extrair_frase_mov(texto: str) -> dict[str, Optional[str]]:
    """Extrai 'A movimentação: ( título ) do dia ... não possui "Arquivos".'

    Duas âncoras: inicial e final (última ocorrência, captura gulosa), para
    suportar parênteses internos no título. Devolve dict com
    frase, titulo, data e status (completa | truncada | nao_localizada).
    """
    t = re.sub(r"\s+", " ", texto or "")
    ini = RE_FRASE_INI.search(t)
    if not ini:
        return {
            "frase": FRASE_NAO_LOCALIZADA,
            "titulo": None,
            "data": None,
            "status": "nao_localizada",
        }
    fins = list(RE_FRASE_FIM.finditer(t, ini.end()))
    if not fins:
        return {
            "frase": t[ini.start() : ini.end()] + t[ini.end() : ini.end() + 250] + FRASE_TRUNCADA,
            "titulo": None,
            "data": None,
            "status": "truncada",
        }
    fim = fins[-1]
    return {
        "frase": t[ini.start() : fim.end()].strip(),
        "titulo": t[ini.end() : fim.start()].strip(),
        "data": fim.group(1),
        "status": "completa",
    }


def _frase_mov_sem_arquivo(doc: Documento) -> dict[str, Optional[str]]:
    """Frase da movimentação (páginas do doc, na ordem); primeira completa vence."""
    melhor: Optional[dict[str, Optional[str]]] = None
    for p in doc.paginas:
        r = extrair_frase_mov(p.texto_bruto or "")
        if r["status"] == "completa":
            return r
        if melhor is None or (melhor["status"] == "nao_localizada" and r["status"] != "nao_localizada"):
            melhor = r
    return melhor or extrair_frase_mov("")


def precisa_marcador(doc: Documento, ultima: Optional[Documento]) -> bool:
    """IGNORAR sem arquivo + título relevante, ou última mov sem página no corpo."""
    if doc.acao in (ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO):
        return False
    if doc.arquivo_nome or doc.arquivo_num is not None:
        return False
    if ultima is not None and doc is ultima:
        return True
    titulo_n = normalizar(doc.mov_titulo or "")
    return bool(RE_MARCADOR_TITULO.search(titulo_n))


def enriquecer_datas_timeline(docs: list[Documento], capa: CapaInfo) -> dict[str, int]:
    """Preenche data_display/fonte_data. Retorna contagem V-DATA por categoria."""
    ordenados = sorted(
        docs, key=lambda d: (d.mov_num if d.mov_num is not None else 10**9, d.pag_ini)
    )
    cats = {
        "data_real": 0,
        "n/a (capa)": 0,
        "vizinha (aprox.)": 0,
        "sem data no texto (so-imagem)": 0,
    }

    for i, d in enumerate(ordenados):
        if _eh_capa_doc(d):
            if capa.data_recebimento:
                d.data_display = capa.data_recebimento
                d.fonte_data = "capa"
                d.data_juntada = d.data_juntada or capa.data_recebimento
            else:
                d.data_display = "n/a (capa)"
                d.fonte_data = "capa"
            continue

        # (a) rodapé / data_juntada já preenchida
        if d.data_juntada:
            d.data_display = d.data_juntada
            d.fonte_data = "rodape"
            continue

        # (a/b) buscar no texto bruto
        achou = False
        for p in d.paginas:
            m = RE_ASSINADO_EM.search(p.texto_bruto or "")
            if m:
                d.data_juntada = m.group(1).strip()
                d.data_display = d.data_juntada
                d.fonte_data = "rodape"
                achou = True
                break
            m = RE_DATA_MOV_SEM_ARQUIVO.search(p.texto_bruto or "")
            if m:
                d.data_juntada = m.group(1).strip()
                d.data_display = d.data_juntada
                d.fonte_data = "frase da movimentacao"
                achou = True
                break
        if achou:
            continue

        # (c) vizinha aproximada (já enriquecidas antes / depois)
        viz: Optional[str] = None
        for j in range(i - 1, -1, -1):
            prev = ordenados[j].data_juntada or ""
            if re.match(r"\d{2}/\d{2}/\d{4}", prev):
                viz = prev
                break
        if viz is None:
            for j in range(i + 1, len(ordenados)):
                nxt = ordenados[j].data_juntada or ""
                if re.match(r"\d{2}/\d{2}/\d{4}", nxt):
                    viz = nxt
                    break
                # ainda não enriquecido: tentar texto
                for p in ordenados[j].paginas:
                    m = RE_ASSINADO_EM.search(p.texto_bruto or "")
                    if m:
                        viz = m.group(1).strip()
                        break
                if viz:
                    break
        if viz:
            d.data_display = f"[≈{viz[:19]}]"
            d.fonte_data = "vizinha (aprox.)"
            d.data_aprox_vizinha = True
            continue

        # (d)
        d.data_display = "sem data no texto (so-imagem)"
        d.fonte_data = "-"

    cats = {
        "data_real": 0,
        "n/a (capa)": 0,
        "vizinha (aprox.)": 0,
        "sem data no texto (so-imagem)": 0,
    }
    for d in docs:
        if d.fonte_data == "capa":
            cats["n/a (capa)"] += 1
        elif d.data_aprox_vizinha:
            cats["vizinha (aprox.)"] += 1
        elif (d.data_display or "").startswith("sem data"):
            cats["sem data no texto (so-imagem)"] += 1
        else:
            cats["data_real"] += 1
    return cats


def montar_linha_do_tempo(docs: list[Documento]) -> list[dict[str, Any]]:
    linhas: list[dict[str, Any]] = []

    def chave(d: Documento) -> tuple:
        # Capa primeiro; demais por nº de movimentação
        if _eh_capa_doc(d):
            return (-1, d.pag_ini)
        return (d.mov_num if d.mov_num is not None else 10**9, d.pag_ini)

    ordenados = sorted(docs, key=chave)
    for i, d in enumerate(ordenados, start=1):
        ha_arquivo = "sim" if d.arquivo_nome else "nao"
        if _eh_capa_doc(d):
            tipo = "CAPA / dados do processo (data de recebimento)"
        else:
            tipo = d.mov_titulo or "sem titulo"
        acao_exib = ACAO_MARCADOR if d.tem_marcador else d.acao
        data_exib = d.data_display or d.data_juntada or "sem data no texto (so-imagem)"
        linhas.append(
            {
                "n": i,
                "data": data_exib,
                "fonte_data": d.fonte_data or "-",
                "tipo": tipo,
                "assinante": nao_localizado(d.assinante),
                "ha_arquivo": ha_arquivo,
                "pag_orig": f"{d.pag_ini}-{d.pag_fim}",
                "pag_neste": d.pag_neste_pdf,
                "acao_triagem": acao_exib,
                "movimentacao": d.mov_num if d.mov_num is not None else "",
            }
        )
    return linhas


def escrever_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)


def gerar_texto_para_ia(docs: list[Documento], capa: CapaInfo) -> str:
    blocos: list[str] = []
    if capa.processo or capa.juizo or capa.valor_causa:
        cabe = [
            "### DOC | CAPA | Dados do Processo",
            f"processo: {nao_localizado(capa.processo)}",
            f"juizo: {nao_localizado(capa.juizo)}",
            f"tipo_acao: {nao_localizado(capa.tipo_acao)}",
            f"fase: {nao_localizado(capa.fase)}",
            f"data_recebimento: {nao_localizado(capa.data_recebimento)}",
            f"valor_causa: {nao_localizado(capa.valor_causa)}",
            f"polos: {'; '.join(capa.polos) if capa.polos else 'não localizado'}",
            "",
        ]
        # Capa já pode estar em um doc LER; evita duplicar corpo se houver doc capa
        blocos.append("\n".join(cabe))

    # Destaque da última mov (mesmo critério do PDF reduzido)
    blocos.append("\n".join(_linhas_destaque_ultima_mov(docs)) + "\n")

    for doc in docs:
        if doc.acao not in (ACAO_LER, ACAO_REDUZIDA):
            continue
        header = (
            f"### DOC | mov={doc.mov_num if doc.mov_num is not None else 'n/a'} "
            f"| {doc.mov_titulo or 'sem título'} "
            f"| arquivo={doc.arquivo_nome or 'sem arquivo'} "
            f"| págs_orig={doc.pag_ini}-{doc.pag_fim} "
            f"| ação={doc.acao}"
        )
        # LER e REDUZIDA: texto das páginas mantidas (V7 precisa dos R$)
        corpo = doc.corpo_completo
        if doc.ocr_texto:
            corpo = f"{corpo}\n\n[OCR]\n{doc.ocr_texto}".strip()
        blocos.append(f"{header}\n{corpo}\n")

    total_orig = max((d.pag_fim for d in docs), default=0)
    n_corpo, n_marc = _n_paginas_corpo(docs)
    capa_d = _achar_capa(docs)
    n_capa = (capa_d.pag_fim - capa_d.pag_ini + 1) if capa_d is not None else 0
    blocos.append(
        "\n".join(
            _linhas_timeline_para_pdf(docs, total_orig, n_corpo, n_marc, 1, n_capa)
        )
        + "\n"
    )
    return "\n".join(blocos).strip() + "\n"


def _ultima_mov_com_numero(docs: list[Documento]) -> Optional[Documento]:
    ultima: Optional[Documento] = None
    for d in docs:
        if d.mov_num is None:
            continue
        if ultima is None or (d.mov_num or -1) >= (ultima.mov_num or -1):
            ultima = d
    return ultima


def _fmt_pag_neste_doc(d: Documento) -> str:
    return d.pag_neste_pdf or "ausente"


def _linhas_destaque_ultima_mov(
    docs: list[Documento], pag_marcador_neste: Optional[int] = None
) -> list[str]:
    u = _ultima_mov_com_numero(docs)
    linhas = [
        "DESTAQUE - ÚLTIMA MOVIMENTAÇÃO DO PROCESSO (situação observada no original)",
        "Leia isto antes do corpo. Marcadores administrativos entram no corpo na ordem das páginas originais.",
        "",
    ]
    if u is None:
        linhas.append("Última movimentação: sem número de movimentação")
        return linhas
    data_ex = u.data_display or u.data_juntada or "sem data no texto (so-imagem)"
    linhas.extend(
        [
            f"Mov. {u.mov_num}: {u.mov_titulo or 'sem título'}",
            f"Data: {data_ex} (fonte: {u.fonte_data or '-'})",
            f"Página no PDF ORIGINAL: {u.pag_ini}-{u.pag_fim}",
            f"Triagem: {u.acao} | motivo: {u.motivo}",
            f"Arquivo: {nao_localizado(u.arquivo_nome)}",
        ]
    )
    if pag_marcador_neste is not None:
        linhas.append(f"Página do MARCADOR neste PDF: {pag_marcador_neste}")
    elif u.pag_neste_pdf and u.pag_neste_pdf != "ausente":
        linhas.append(f"Página neste PDF: {u.pag_neste_pdf}")
    else:
        linhas.append("Página neste PDF: ver linha do tempo / marcador no corpo")
    return linhas


def _n_paginas_corpo(docs: list[Documento]) -> tuple[int, int]:
    """(páginas do original no corpo sem a capa, nº de marcadores)."""
    capa = _achar_capa(docs)
    n = 0
    m = 0
    for d in docs:
        if d is capa:
            continue
        if d.acao in (ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO):
            n += d.pag_fim - d.pag_ini + 1
        elif d.tem_marcador:
            m += 1
    return n, m


def _linhas_timeline_para_pdf(
    docs: list[Documento],
    total_orig: int,
    n_corpo: int,
    n_marcadores: int,
    n_destaque: int = 1,
    n_capa: int = 1,
) -> list[str]:
    """Timeline com página no original e neste PDF + fonte da data."""

    def chave(d: Documento) -> tuple:
        if _eh_capa_doc(d):
            return (-1, d.pag_ini)
        return (d.mov_num if d.mov_num is not None else 10**9, d.pag_ini)

    linhas = [
        "LINHA DO TEMPO COMPLETA (todas as movimentações, inclusive sem arquivo)",
        f"NOTA: Orig = página no PDF original ({total_orig} págs). Neste = página NESTE arquivo.",
        (
            f"Este arquivo = destaque ({n_destaque}) + capa ({n_capa}) + corpo ({n_corpo}) "
            f"+ marcadores ({n_marcadores}) + esta linha do tempo."
        ),
        "Neste = 'ausente' => não está no corpo deste PDF (só na linha do tempo).",
        "Não use Orig para folhear ESTE arquivo.",
        "",
        (
            f"{'Mov':>5}  {'Data':<22}  {'Fonte':<18}  {'Arq':<3}  "
            f"{'Ação':<10}  {'Orig':<9}  {'Neste':<9}  Título"
        ),
        "-" * 120,
    ]
    for d in sorted(docs, key=chave):
        if _eh_capa_doc(d):
            titulo = "CAPA / dados do processo (data de recebimento)"
        else:
            titulo = (d.mov_titulo or "sem título")[:45]
        mov = f"{d.mov_num}" if d.mov_num is not None else "-"
        data = (d.data_display or "sem data no texto (so-imagem)")[:22]
        fonte = (d.fonte_data or "-")[:18]
        arq = "sim" if d.arquivo_nome else "não"
        acao = ACAO_MARCADOR if d.tem_marcador else d.acao
        orig = f"{d.pag_ini}-{d.pag_fim}"
        neste = _fmt_pag_neste_doc(d)
        linhas.append(
            f"{mov:>5}  {data:<22}  {fonte:<18}  {arq:<3}  "
            f"{acao:<10}  {orig:<9}  {neste:<9}  {titulo}"
        )
    linhas.append("")
    u = _ultima_mov_com_numero(docs)
    if u is not None:
        linhas.append(
            f"ÚLTIMA MOVIMENTAÇÃO: Mov. {u.mov_num} | "
            f"{u.mov_titulo or 'sem título'} | "
            f"data={u.data_display or '-'} | fonte={u.fonte_data or '-'} | "
            f"orig={u.pag_ini}-{u.pag_fim} | neste={_fmt_pag_neste_doc(u)} | "
            f"ação={ACAO_MARCADOR if u.tem_marcador else u.acao}"
        )
    return linhas


# ---------------------------------------------------------------------------
# Fontes e escrita de páginas novas (Unicode / acentos)
# ---------------------------------------------------------------------------
FONTES_TEXTO_CAND = ("arial.ttf", "calibri.ttf", "segoeui.ttf", "DejaVuSans.ttf")
FONTES_MONO_CAND = ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf")
AVISO_FONTE_SEM_UNICODE = "FONTE_SEM_UNICODE"
_FONTES_CACHE: dict[str, Any] = {}


def _dirs_fontes() -> list[Path]:
    dirs: list[Path] = []
    # Fontes embutidas (exe PyInstaller ou pasta do projeto): têm prioridade
    base = getattr(sys, "_MEIPASS", None)
    if base:
        dirs.append(Path(base) / "fontes")
    dirs.append(Path(__file__).resolve().parent / "fontes")
    win = os.environ.get("WINDIR")
    if win:
        dirs.append(Path(win) / "Fonts")
    dirs.append(Path("C:/Windows/Fonts"))
    dirs.append(Path("/usr/share/fonts/truetype/dejavu"))
    return dirs


def _fonte_extrai_limpo(path: Path) -> bool:
    """A fonte devolve na extração o mesmo texto inserido (sem NBSP/hífen suave)?"""
    amostra = "Mov. 47 | 5569998-64 (ç ã õ é ú) 12/05/2020 R$ 1.000,00"
    try:
        d = pymupdf.open()
        try:
            pg = d.new_page()
            pg.insert_font(fontname="F_t", fontfile=str(path))
            pg.insert_text((40, 60), amostra, fontname="F_t", fontsize=10)
            return (pg.get_text() or "").strip() == amostra
        finally:
            d.close()
    except Exception:  # noqa: BLE001
        return False


def _achar_fonte(cands: tuple[str, ...]) -> Optional[Path]:
    """Primeira candidata (na ordem) que existe e extrai texto limpo; se nenhuma
    extrair limpo, a primeira que existir."""
    existentes: list[Path] = []
    for nome in cands:
        for d in _dirs_fontes():
            p = d / nome
            try:
                if p.is_file():
                    existentes.append(p)
                    break
            except OSError:
                continue
    for p in existentes:
        if _fonte_extrai_limpo(p):
            return p
    return existentes[0] if existentes else None


def _norm_ext(t: str) -> str:
    """Normaliza texto extraído de PDF (NBSP, hífens especiais) para comparação."""
    t = (t or "").replace("\xa0", " ").replace("\xad", "-").replace("\u2010", "-")
    return re.sub(r"\s+", " ", t).strip()


def escolher_fontes() -> dict[str, Any]:
    """Fontes TrueType com Latin-1; se ausentes, base-14 + cp1252 (com aviso)."""
    if _FONTES_CACHE:
        return _FONTES_CACHE
    t = _achar_fonte(FONTES_TEXTO_CAND)
    m = _achar_fonte(FONTES_MONO_CAND)
    unicode_ok = t is not None and m is not None
    _FONTES_CACHE.update(
        {
            "texto_path": t,
            "mono_path": m,
            "texto_nome": t.name if t else "helv",
            "mono_nome": m.name if m else "cour",
            "unicode": unicode_ok,
            "aviso": "" if unicode_ok else AVISO_FONTE_SEM_UNICODE,
        }
    )
    return _FONTES_CACHE


def _fonte_obj(mono: bool) -> Any:
    f = escolher_fontes()
    path = f["mono_path"] if mono else f["texto_path"]
    if path is not None:
        return pymupdf.Font(fontfile=str(path))
    return pymupdf.Font("cour" if mono else "helv")


def _txt_exibicao(texto: str, mono: bool) -> str:
    f = escolher_fontes()
    path = f["mono_path"] if mono else f["texto_path"]
    if path is not None:
        return texto
    return texto.encode("cp1252", errors="replace").decode("cp1252")


def _nova_pagina_texto(out: Any, mono: bool) -> tuple[Any, str]:
    page = out.new_page()
    f = escolher_fontes()
    path = f["mono_path"] if mono else f["texto_path"]
    nome = "F_mono" if mono else "F_texto"
    if path is not None:
        page.insert_font(fontname=nome, fontfile=str(path))
        return page, nome
    return page, ("cour" if mono else "helv")


def _quebrar_texto(font: Any, texto: str, size: float, largura: float) -> list[str]:
    """Quebra por palavras (e por caracteres, se uma palavra não couber)."""
    saida: list[str] = []
    atual = ""
    for palavra in texto.split(" "):
        cand = palavra if not atual else f"{atual} {palavra}"
        if font.text_length(cand, fontsize=size) <= largura:
            atual = cand
            continue
        if atual:
            saida.append(atual)
            atual = ""
        while font.text_length(palavra, fontsize=size) > largura and len(palavra) > 1:
            k = len(palavra)
            while k > 1 and font.text_length(palavra[:k], fontsize=size) > largura:
                k -= 1
            saida.append(palavra[:k])
            palavra = palavra[k:]
        atual = palavra
    if atual or not saida:
        saida.append(atual)
    return saida


def _inserir_paginas_texto(
    out: Any,
    linhas: list[str],
    bookmark_title: str,
    toc: list[list[Any]],
    *,
    mono: bool = False,
    fontsize: float = 8,
    quebrar: bool = True,
    registro: Optional[dict[int, str]] = None,
) -> int:
    """Insere páginas com texto Unicode; retorna quantas páginas foram adicionadas."""
    margem = 28
    line_h = fontsize + 2.5
    largura = 595 - 2 * margem
    fonte = _fonte_obj(mono)
    antes = out.page_count
    pagina, fname = _nova_pagina_texto(out, mono)
    toc.append([1, bookmark_title, out.page_count])
    y = margem + fontsize
    max_y = pagina.rect.height - margem
    buf: list[str] = []

    def fechar() -> None:
        if registro is not None:
            registro[out.page_count] = "\n".join(buf)
        buf.clear()

    for linha in linhas:
        linha = _txt_exibicao(linha, mono)
        if quebrar:
            partes = _quebrar_texto(fonte, linha, fontsize, largura)
        else:
            k = len(linha)
            while k > 1 and fonte.text_length(linha[:k], fontsize=fontsize) > largura:
                k -= 1
            partes = [linha[:k]]
        for parte in partes:
            if y + line_h > max_y:
                fechar()
                pagina, fname = _nova_pagina_texto(out, mono)
                y = margem + fontsize
            pagina.insert_text((margem, y), parte, fontsize=fontsize, fontname=fname)
            buf.append(parte)
            y += line_h
    fechar()
    return out.page_count - antes


def _inserir_pagina_marcador(
    out: Any,
    doc: Documento,
    toc: list[list[Any]],
    registro: Optional[dict[int, str]] = None,
) -> tuple[int, dict[str, Any]]:
    """Insere 1 página-marcador; retorna (nº da página neste PDF, info da frase)."""
    pag_n = out.page_count + 1
    data_ex = doc.data_display or doc.data_juntada or "sem data no texto (so-imagem)"
    fr = _frase_mov_sem_arquivo(doc)
    linhas = [
        "[MARCADOR - página original não incluída neste PDF]",
        "",
        f"Mov. {doc.mov_num if doc.mov_num is not None else '-'} | "
        f"{doc.mov_titulo or 'sem título'}",
        f"Data: {data_ex} (fonte: {doc.fonte_data or '-'})",
        f"Pág. no original: {doc.pag_ini}-{doc.pag_fim}",
        "",
        f"Texto da movimentação: {fr['frase']}",
    ]
    fonte = _fonte_obj(False)
    page, fname = _nova_pagina_texto(out, False)
    y = 72.0
    buf: list[str] = []
    for ln in linhas:
        ln = _txt_exibicao(ln, False)
        for parte in _quebrar_texto(fonte, ln, 10, 595 - 72):
            page.insert_text((36, y), parte, fontsize=10, fontname=fname)
            buf.append(parte)
            y += 15
    if registro is not None:
        registro[pag_n] = "\n".join(buf)
    toc.append(
        [
            1,
            f"MARCADOR mov {doc.mov_num} | {(doc.mov_titulo or '')[:60]}",
            pag_n,
        ]
    )
    info = {
        "mov": doc.mov_num,
        "pag_neste": pag_n,
        "pag_orig": doc.pag_ini,
        "frase": fr["frase"],
        "status": fr["status"],
        "data_frase": fr["data"],
        "data_marcador": doc.data_display,
    }
    return pag_n, info


def _achar_capa(docs: list[Documento]) -> Optional[Documento]:
    """Capa por conteúdo: '1. Dados Processo' + 'Fase Processual'."""
    for d in docs:
        for p in d.paginas:
            t = p.texto_bruto or ""
            if "1. Dados Processo" in t and "Fase Processual" in t:
                return d
    return None


def gerar_pdf_para_leitura(
    pdf_origem: Path,
    docs: list[Documento],
    destino: Path,
) -> dict[str, Any]:
    """PDF: destaque + capa + corpo (LER/REDUZIDA/REVISAO + marcadores, por pág.
    original) + linha do tempo.

    Atualiza docs[].pag_neste_pdf e tem_marcador. Não altera triagem.
    """
    acoes_corpo = {ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO}
    ultima = _ultima_mov_com_numero(docs)
    total_orig = max((d.pag_fim for d in docs), default=0)
    capa = _achar_capa(docs)

    # Corpo ordenado explicitamente por página original (capa fora)
    itens: list[tuple[str, Documento]] = []
    for d in sorted(docs, key=lambda x: (x.pag_ini, x.pag_fim)):
        if d is capa:
            continue
        if d.acao in acoes_corpo:
            itens.append(("pdf", d))
        elif precisa_marcador(d, ultima):
            itens.append(("marker", d))

    n_capa = (capa.pag_fim - capa.pag_ini + 1) if capa is not None else 0

    # nº de páginas do destaque (texto fixo curto; conta em doc temporário)
    tmp = pymupdf.open()
    try:
        n_dest = _inserir_paginas_texto(
            tmp, _linhas_destaque_ultima_mov(docs, 0), "x", [], fontsize=9
        )
    finally:
        tmp.close()

    cursor = n_dest + 1 + n_capa
    pag_marcador_ultima: Optional[int] = None
    for tipo, d in itens:
        if tipo == "pdf":
            cursor += d.pag_fim - d.pag_ini + 1
        else:
            if ultima is not None and d is ultima:
                pag_marcador_ultima = cursor
            cursor += 1

    src = pymupdf.open(pdf_origem)
    out = pymupdf.open()
    toc: list[list[Any]] = []
    mapa: dict[int, int] = {}
    n_marcadores = 0
    pags_marcador: set[int] = set()
    origem_pag: dict[int, tuple[str, int]] = {}
    registro: dict[int, str] = {}
    marcadores_info: list[dict[str, Any]] = []

    def copiar(d: Documento, rotulo: str) -> None:
        ini, fim = d.pag_ini - 1, d.pag_fim - 1
        if ini < 0 or fim >= len(src) or ini > fim:
            return
        pag_bookmark = out.page_count + 1
        for i, orig in enumerate(range(d.pag_ini, d.pag_fim + 1)):
            mapa[orig] = pag_bookmark + i
            origem_pag[pag_bookmark + i] = ("orig", orig)
        out.insert_pdf(src, from_page=ini, to_page=fim)
        d.pag_neste_pdf = (
            str(pag_bookmark)
            if d.pag_ini == d.pag_fim
            else f"{pag_bookmark}-{pag_bookmark + (d.pag_fim - d.pag_ini)}"
        )
        toc.append([1, rotulo, pag_bookmark])

    try:
        # 1) Destaque
        _inserir_paginas_texto(
            out,
            _linhas_destaque_ultima_mov(docs, pag_marcador_ultima),
            "DESTAQUE - ÚLTIMA MOVIMENTAÇÃO",
            toc,
            fontsize=9,
            registro=registro,
        )
        for p in range(1, n_dest + 1):
            origem_pag[p] = ("destaque", 0)

        # 2) Capa
        capa_pag: Optional[int] = None
        if capa is not None:
            capa_pag = out.page_count + 1
            copiar(capa, "CAPA - Dados do Processo")

        # 3) Corpo (ordem por pág. original)
        corpo_ini = out.page_count + 1
        for tipo, d in itens:
            if tipo == "pdf":
                copiar(
                    d,
                    f"mov {d.mov_num if d.mov_num is not None else '-'} | "
                    f"{(d.mov_titulo or 'sem título')[:70]} | {d.acao}",
                )
            else:
                pag_m, info = _inserir_pagina_marcador(out, d, toc, registro)
                d.tem_marcador = True
                d.pag_neste_pdf = str(pag_m)
                mapa[d.pag_ini] = pag_m
                origem_pag[pag_m] = ("marker", d.pag_ini)
                marcadores_info.append(info)
                n_marcadores += 1
                pags_marcador.add(pag_m)

        corpo_fim = out.page_count
        n_corpo_orig = sum(
            d.pag_fim - d.pag_ini + 1 for t, d in itens if t == "pdf"
        )

        # Docs sem página no corpo → ausente
        for d in docs:
            if d.pag_neste_pdf == "ausente" or not d.pag_neste_pdf:
                if d.acao in acoes_corpo:
                    nums = [mapa[n] for n in range(d.pag_ini, d.pag_fim + 1) if n in mapa]
                    if nums:
                        d.pag_neste_pdf = (
                            str(nums[0])
                            if nums[0] == nums[-1]
                            else f"{nums[0]}-{nums[-1]}"
                        )
                elif not d.tem_marcador:
                    d.pag_neste_pdf = "ausente"

        # 4) Linha do tempo (números reais)
        timeline_ini = out.page_count + 1
        _inserir_paginas_texto(
            out,
            _linhas_timeline_para_pdf(
                docs, total_orig, n_corpo_orig, n_marcadores, n_dest, n_capa
            ),
            "LINHA DO TEMPO COMPLETA",
            toc,
            mono=True,
            fontsize=6.5,
            quebrar=False,
            registro=registro,
        )

        if toc:
            try:
                out.set_toc(toc)
            except Exception:  # noqa: BLE001
                pass
        parcial = destino.with_name(destino.name + ".parcial")
        out.save(str(parcial), garbage=4, deflate=True)
        try:
            os.replace(parcial, destino)
        except PermissionError as exc:
            parcial.unlink(missing_ok=True)
            raise PermissionError(
                f"Feche o arquivo {destino.name}, que está aberto em outro programa, "
                "e processe de novo."
            ) from exc

        fontes = escolher_fontes()
        return {
            "paginas": out.page_count,
            "n_marcadores": n_marcadores,
            "mapa_orig": mapa,
            "pags_marcador": sorted(pags_marcador),
            "corpo_ini": corpo_ini,
            "corpo_fim": corpo_fim,
            "timeline_ini": timeline_ini,
            "destaque_pags": n_dest,
            "capa_pag": capa_pag,
            "capa_pags": n_capa,
            "n_corpo_orig": n_corpo_orig,
            "pag_marcador_ultima": pag_marcador_ultima,
            "origem_pag": origem_pag,
            "registro_textos": registro,
            "marcadores_info": marcadores_info,
            "fonte_texto": fontes["texto_nome"],
            "fonte_mono": fontes["mono_nome"],
            "aviso_fonte": fontes["aviso"],
        }
    finally:
        out.close()
        src.close()


def gerar_relatorio_documentos(docs: list[Documento]) -> list[dict[str, Any]]:
    """Relatório do que ficou (para a IA) e do que saiu (ignorado)."""
    acoes_ficou = {ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO}
    rows: list[dict[str, Any]] = []
    for d in docs:
        ficou = d.acao in acoes_ficou or d.tem_marcador
        rows.append(
            {
                "status": "FICOU" if ficou else "SAIU",
                "acao": ACAO_MARCADOR if d.tem_marcador else d.acao,
                "movimentacao": d.mov_num if d.mov_num is not None else "",
                "titulo": d.mov_titulo or "",
                "arquivo": d.arquivo_nome or "",
                "pag_ini": d.pag_ini,
                "pag_fim": d.pag_fim,
                "motivo": d.motivo,
            }
        )
    return rows


def _texto_pagina_reduzido(
    pdf_red: Any, pag_neste: int, pags_excluir: set[int]
) -> str:
    if pag_neste < 1 or pag_neste > len(pdf_red):
        return ""
    if pag_neste in pags_excluir:
        return ""
    return pdf_red[pag_neste - 1].get_text() or ""


def _remover_carimbo_usuario(texto: str) -> str:
    return re.sub(
        r"^Usu[aá]rio\s*:.*?$",
        "",
        texto or "",
        flags=re.IGNORECASE | re.MULTILINE,
    )


def validar_preservacao(
    docs: list[Documento],
    pdf_reduzido: Path,
    meta_pdf: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Compara valores/OAB/advogados/datas entre original (mantido) e reduzido.

    Retorna (status, rows_csv, resumo).
    status: OK | FALHA_PRESERVACAO | ALERTA
    """
    acoes_mant = {ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO}
    mapa: dict[int, int] = meta_pdf.get("mapa_orig") or {}
    pags_marcador = set(meta_pdf.get("pags_marcador") or [])
    destaque = int(meta_pdf.get("destaque_pags") or 1)
    timeline_ini = int(meta_pdf.get("timeline_ini") or 10**9)
    excluir = set(range(1, destaque + 1)) | pags_marcador
    # excluir timeline: todas páginas >= timeline_ini
    pdf_red = pymupdf.open(pdf_reduzido)
    try:
        for p in range(timeline_ini, len(pdf_red) + 1):
            excluir.add(p)

        rows: list[dict[str, Any]] = []
        ausentes = 0
        presentes = 0
        alertas_ignorar = 0
        erro_adv_ignorar = 0
        adv_por_nome: dict[str, int] = {a: 0 for a in ADVOGADOS_NOMES}

        # --- Valores em páginas mantidas ---
        for d in docs:
            if d.acao not in acoes_mant:
                continue
            for p in d.paginas:
                corpo = p.corpo or ""
                for m in RE_VALOR_PRESERVACAO.finditer(corpo):
                    valor = re.sub(r"\s+", "", m.group(0))
                    pag_neste = mapa.get(p.n)
                    presente = "NAO"
                    if pag_neste:
                        txt = _texto_pagina_reduzido(pdf_red, pag_neste, excluir)
                        if valor in re.sub(r"\s+", "", txt) or m.group(0) in txt:
                            presente = "SIM"
                    if presente == "SIM":
                        presentes += 1
                    else:
                        ausentes += 1
                    rows.append(
                        {
                            "tipo": "valor",
                            "pag_orig": p.n,
                            "pag_neste": pag_neste or "",
                            "valor": valor,
                            "presente": presente,
                            "acao": d.acao,
                            "trecho": "",
                        }
                    )

        # --- Valores em IGNORAR (alerta) ---
        for d in docs:
            if d.acao != ACAO_IGNORAR:
                continue
            for p in d.paginas:
                for m in RE_VALOR_PRESERVACAO.finditer(p.corpo or ""):
                    valor = re.sub(r"\s+", "", m.group(0))
                    alertas_ignorar += 1
                    trecho = (p.corpo or "")[
                        max(0, m.start() - 40) : m.end() + 40
                    ].replace("\n", " ")
                    rows.append(
                        {
                            "tipo": "valor_ignorar",
                            "pag_orig": p.n,
                            "pag_neste": "",
                            "valor": valor,
                            "presente": "ALERTA",
                            "acao": ACAO_IGNORAR,
                            "trecho": trecho[:120],
                        }
                    )

        # --- Advogados / OAB ---
        oab_alts = []
        for oab in OABS:
            oab_alts.append(re.escape(oab))
            oab_alts.append(re.escape(oab.replace(".", "")))
        re_oab = re.compile(r"(?<!\d)(?:" + "|".join(oab_alts) + r")(?!\d)")

        for d in docs:
            for p in d.paginas:
                texto_busca = _remover_carimbo_usuario(p.corpo or "")
                ntexto = normalizar(texto_busca)
                hits_adv: list[str] = []
                for nome in ADVOGADOS_NOMES:
                    if normalizar(nome) in ntexto:
                        hits_adv.append(nome)
                        adv_por_nome[nome] = adv_por_nome.get(nome, 0) + 1
                hits_oab = list(re_oab.finditer(texto_busca))

                if d.acao == ACAO_IGNORAR and (hits_adv or hits_oab):
                    erro_adv_ignorar += 1
                    rows.append(
                        {
                            "tipo": "advogado_em_ignorar",
                            "pag_orig": p.n,
                            "pag_neste": "",
                            "valor": ",".join(hits_adv)
                            + (";" + ",".join(h.group(0) for h in hits_oab) if hits_oab else ""),
                            "presente": "ERRO",
                            "acao": ACAO_IGNORAR,
                            "trecho": "",
                        }
                    )
                    continue

                if d.acao not in acoes_mant:
                    continue
                pag_neste = mapa.get(p.n)
                txt_red = (
                    _remover_carimbo_usuario(
                        _texto_pagina_reduzido(pdf_red, pag_neste, excluir)
                    )
                    if pag_neste
                    else ""
                )
                nred = normalizar(txt_red)
                for nome in hits_adv:
                    presente = "SIM" if normalizar(nome) in nred else "NAO"
                    if presente == "SIM":
                        presentes += 1
                    else:
                        ausentes += 1
                    rows.append(
                        {
                            "tipo": "advogado",
                            "pag_orig": p.n,
                            "pag_neste": pag_neste or "",
                            "valor": nome,
                            "presente": presente,
                            "acao": d.acao,
                            "trecho": "",
                        }
                    )
                for h in hits_oab:
                    oab_txt = h.group(0)
                    presente = (
                        "SIM"
                        if oab_txt in txt_red
                        or oab_txt.replace(".", "") in txt_red.replace(".", "")
                        else "NAO"
                    )
                    if presente == "SIM":
                        presentes += 1
                    else:
                        ausentes += 1
                    rows.append(
                        {
                            "tipo": "oab",
                            "pag_orig": p.n,
                            "pag_neste": pag_neste or "",
                            "valor": oab_txt,
                            "presente": presente,
                            "acao": d.acao,
                            "trecho": "",
                        }
                    )

        # --- Datas ---
        for d in docs:
            if d.acao not in acoes_mant:
                continue
            for p in d.paginas:
                for m in RE_DATA_PRESERVACAO.finditer(p.corpo or ""):
                    data = m.group(0)
                    pag_neste = mapa.get(p.n)
                    presente = "NAO"
                    if pag_neste:
                        txt = _texto_pagina_reduzido(pdf_red, pag_neste, excluir)
                        if data in txt:
                            presente = "SIM"
                    if presente == "SIM":
                        presentes += 1
                    else:
                        ausentes += 1
                    rows.append(
                        {
                            "tipo": "data",
                            "pag_orig": p.n,
                            "pag_neste": pag_neste or "",
                            "valor": data,
                            "presente": presente,
                            "acao": d.acao,
                            "trecho": "",
                        }
                    )

        if erro_adv_ignorar or ausentes:
            status = "FALHA_PRESERVACAO"
        elif alertas_ignorar:
            status = "ALERTA"
        else:
            status = "OK"

        resumo = {
            "status": status,
            "valores_presentes": presentes,
            "valores_ausentes": ausentes,
            "alertas_valor_ignorar": alertas_ignorar,
            "erro_adv_em_ignorar": erro_adv_ignorar,
            "advogados_por_nome": adv_por_nome,
            "total_linhas": len(rows),
        }
        return status, rows, resumo
    finally:
        pdf_red.close()


def _ws(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def validar_ordem_frase_acento(
    docs: list[Documento],
    meta: dict[str, Any],
    pdf_reduzido: Path,
    pdf_origem: Path,
) -> tuple[list[str], dict[str, bool], list[dict[str, Any]]]:
    """V-ORDEM, V-FRASE e V-ACENTO. Retorna (mensagens, flags, frases)."""
    msgs: list[str] = []
    pdf = pymupdf.open(pdf_reduzido)
    src = pymupdf.open(pdf_origem)
    try:
        n = len(pdf)
        txt = lambda i: _norm_ext(pdf[i - 1].get_text() or "")  # noqa: E731
        # ---------------- V-ORDEM
        f: list[str] = []
        capa_pag = meta.get("capa_pag")
        if "DESTAQUE" not in txt(1):
            f.append("(a) pág.1 sem DESTAQUE")
        t2 = txt(2) if n >= 2 else ""
        if capa_pag is None:
            msgs.append("AVISO V-ORDEM(b): capa Projudi não encontrada no PDF (n/a)")
        elif "1. Dados Processo" not in t2 or "Fase Processual" not in t2 or capa_pag != 2:
            f.append(f"(b) pág.2 não é a capa (capa_pag={capa_pag})")
        origem: dict[int, tuple[str, int]] = meta.get("origem_pag") or {}
        origs = [o for (k, o) in origem.values() if k == "orig"]
        if len(origs) != len(set(origs)):
            f.append("(c) página original duplicada")
        c_ini = int(meta.get("corpo_ini") or 0)
        t_ini = int(meta.get("timeline_ini") or 0)
        seq = []
        for pg in range(c_ini, t_ini):
            kind, o = origem.get(pg, ("?", -1))
            seq.append(o)
        if any(b <= a for a, b in zip(seq, seq[1:])) or -1 in seq:
            f.append("(d) corpo sem pag_original estritamente crescente")
        # (e)
        for d in docs:
            ps = str(d.pag_neste_pdf or "")
            if not ps or ps == "ausente":
                continue
            try:
                pn = int(ps.split("-")[0])
            except ValueError:
                f.append(f"(e) pag_neste inválida mov={d.mov_num}")
                continue
            if pn < 1 or pn > n:
                f.append(f"(e) pag fora do PDF mov={d.mov_num}")
                continue
            if d.tem_marcador:
                ok = f"Mov. {d.mov_num}" in txt(pn) and "[MARCADOR" in txt(pn)
            elif capa_pag is not None and d.pag_ini == origem.get(pn, ("", -1))[1] and _eh_capa_doc(d):
                ok = "1. Dados Processo" in txt(pn)
            else:
                ok = _ws(txt(pn)) == _norm_ext(src[d.pag_ini - 1].get_text() or "")
            if not ok:
                f.append(f"(e) mov={d.mov_num} orig={d.pag_ini} pág.{pn} diverge")
        # (f)
        n_tl = n - t_ini + 1
        esperado = (
            int(meta.get("destaque_pags") or 1)
            + int(meta.get("capa_pags") or 0)
            + (t_ini - c_ini)
            + n_tl
        )
        if esperado != n or "LINHA DO TEMPO" not in txt(t_ini):
            f.append(f"(f) total={n} esperado={esperado}")
        ordem_ok = not f
        msgs.append(
            "OK V-ORDEM: destaque=1 capa=2 corpo "
            f"{c_ini}-{t_ini - 1} timeline {t_ini}-{n} total={n}"
            if ordem_ok
            else "FALHA V-ORDEM: " + "; ".join(f[:10])
        )

        # ---------------- V-FRASE
        frases = list(meta.get("marcadores_info") or [])
        ff: list[str] = []
        for fr in frases:
            frase = fr["frase"]
            st = fr["status"]
            ok_forma = (
                (
                    st == "completa"
                    and frase.startswith("A movimentação: (")
                    and frase.endswith('não possui "Arquivos".')
                )
                or (st == "truncada" and frase.endswith(FRASE_TRUNCADA))
                or (st == "nao_localizada" and frase == FRASE_NAO_LOCALIZADA)
            )
            if not ok_forma:
                ff.append(f"mov={fr['mov']} forma")
            if _ws(frase) not in _ws(txt(fr["pag_neste"])):
                ff.append(f"mov={fr['mov']} frase não está inteira na página")
            dm = (fr.get("data_marcador") or "")[:19]
            df = fr.get("data_frase") or ""
            if df and dm and not dm.startswith("[") and not dm.startswith("sem data"):
                if not dm.startswith(df[:10]) or (len(df) > 10 and df != dm):
                    ff.append(f"mov={fr['mov']} data frase={df} != marcador={dm}")
        frases_ok = not ff
        msgs.append(
            f"OK V-FRASE: {len(frases)} marcadores"
            if frases_ok
            else "FALHA V-FRASE: " + "; ".join(ff[:10])
        )

        # ---------------- V-ACENTO
        fa: list[str] = []
        t1 = txt(1)
        if not ("MOVIMENTAÇÃO" in t1 or "Movimentação" in t1) or (
            _ultima_mov_com_numero(docs) is not None and "Página" not in t1
        ):
            fa.append("pág.1 sem MOVIMENTAÇÃO/Página")
        pm = meta.get("pags_marcador") or []
        if pm:
            tm = txt(pm[0])
            if "página original não incluída" not in tm or "movimentação" not in tm:
                fa.append("marcador sem acentos esperados")
        acentuadas = set("çãõéúáâêíóôÇÃÕÉÚÁÂÊÍÓÔ")
        for pg, origem_txt in (meta.get("registro_textos") or {}).items():
            ext = txt(pg)
            if "\ufffd" in ext or re.search(r"[A-Za-z]\?[A-Za-z]", ext):
                fa.append(f"pág.{pg} com \\ufffd/?")
            falt = {c for c in origem_txt if c in acentuadas and c not in ext}
            if falt:
                fa.append(f"pág.{pg} perdeu {''.join(sorted(falt))}")
        if meta.get("aviso_fonte"):
            fa.append("aviso " + meta["aviso_fonte"])
        acento_ok = not [x for x in fa if not x.startswith("aviso")]
        msgs.append(
            f"OK V-ACENTO: fonte texto={meta.get('fonte_texto')} mono={meta.get('fonte_mono')}"
            if acento_ok and not meta.get("aviso_fonte")
            else (
                "FALHA V-ACENTO: " + "; ".join(fa[:10])
                if not acento_ok
                else f"AVISO {meta['aviso_fonte']}: fonte base-14 + cp1252"
            )
        )
        return msgs, {"ordem_ok": ordem_ok, "frases_ok": frases_ok, "acento_ok": acento_ok}, frases
    finally:
        pdf.close()
        src.close()


def validar_v_data_v_marc(
    docs: list[Documento],
    meta_pdf: dict[str, Any],
    cats_data: dict[str, int],
    pdf_reduzido: Path,
) -> list[str]:
    """V-DATA e V-MARC. Retorna lista de mensagens OK/FALHA."""
    msgs: list[str] = []
    # V-DATA
    invalidas = []
    for d in docs:
        dd = d.data_display or ""
        ok_cat = (
            bool(re.match(r"\d{2}/\d{2}/\d{4}", dd))
            or dd.startswith("[≈")
            or dd.startswith("n/a (capa)")
            or dd.startswith("sem data no texto")
        )
        if not ok_cat or "nao localizado" in dd.lower() or "não localizado" in dd.lower():
            invalidas.append(
                f"mov={d.mov_num} pag={d.pag_ini} data={dd!r}"
            )
    if invalidas:
        msgs.append("FALHA V-DATA: " + "; ".join(invalidas[:8]))
    else:
        det = ", ".join(f"{k}={v}" for k, v in cats_data.items())
        msgs.append(f"OK V-DATA: {det}")

    # V-MARC
    ultima = _ultima_mov_com_numero(docs)
    falhas_m: list[str] = []
    for d in docs:
        if d.acao != ACAO_IGNORAR:
            continue
        if d.arquivo_nome or d.arquivo_num is not None:
            continue
        if RE_MARCADOR_TITULO.search(normalizar(d.mov_titulo or "")):
            if not d.tem_marcador:
                falhas_m.append(f"sem marcador mov={d.mov_num}")
            elif d.pag_neste_pdf == "ausente":
                falhas_m.append(f"marcador ausente na timeline mov={d.mov_num}")
    if ultima is not None and ultima.acao == ACAO_IGNORAR and not ultima.tem_marcador:
        # última pode estar no corpo se LER
        if ultima.acao not in (ACAO_LER, ACAO_REDUZIDA, ACAO_REVISAO):
            falhas_m.append(f"ultima mov={ultima.mov_num} sem marcador")
    elif ultima is not None and ultima.acao in (
        ACAO_LER,
        ACAO_REDUZIDA,
        ACAO_REVISAO,
    ):
        pass  # já no corpo
    elif ultima is not None and not ultima.tem_marcador:
        falhas_m.append(f"ultima mov={ultima.mov_num} sem marcador")

    # Conferir texto do marcador no PDF
    pdf = pymupdf.open(pdf_reduzido)
    try:
        for d in docs:
            if not d.tem_marcador:
                continue
            try:
                pn = int(str(d.pag_neste_pdf).split("-")[0])
            except ValueError:
                falhas_m.append(f"pag_neste invalida mov={d.mov_num}")
                continue
            if pn < 1 or pn > len(pdf):
                falhas_m.append(f"pag marcador fora do PDF mov={d.mov_num}")
                continue
            txt = pdf[pn - 1].get_text() or ""
            if "[MARCADOR" not in txt:
                falhas_m.append(f"pag {pn} sem texto MARCADOR mov={d.mov_num}")
            if d.mov_num is not None and f"Mov. {d.mov_num}" not in txt:
                falhas_m.append(f"pag {pn} sem Mov. {d.mov_num}")
    finally:
        pdf.close()

    if falhas_m:
        msgs.append("FALHA V-MARC: " + "; ".join(falhas_m[:10]))
    else:
        msgs.append(
            f"OK V-MARC: marcadores={meta_pdf.get('n_marcadores', 0)} "
            f"ultima={ultima.mov_num if ultima else '-'}"
        )
    return msgs


def gerar_cobertura(
    docs: list[Documento],
    total_paginas: int,
    validacoes: list[str],
    texto_final_chars: Optional[int] = None,
    preservacao: Optional[dict[str, Any]] = None,
    n_marcadores: int = 0,
) -> str:
    contagem = {ACAO_LER: 0, ACAO_REDUZIDA: 0, ACAO_IGNORAR: 0, ACAO_REVISAO: 0}
    pags = {k: 0 for k in contagem}
    for d in docs:
        contagem[d.acao] = contagem.get(d.acao, 0) + 1
        n_pags = d.pag_fim - d.pag_ini + 1
        pags[d.acao] = pags.get(d.acao, 0) + n_pags

    linhas = [
        "# Cobertura",
        "",
        f"- Total de páginas no PDF: {total_paginas}",
        f"- Documentos: {len(docs)}",
        "",
        "## Por ação (documentos / páginas)",
    ]
    for acao in (ACAO_LER, ACAO_REDUZIDA, ACAO_IGNORAR, ACAO_REVISAO):
        linhas.append(f"- {acao}: {contagem.get(acao, 0)} docs / {pags.get(acao, 0)} págs")
    linhas.append(f"- {ACAO_MARCADOR}: {n_marcadores} pags no PDF reduzido")
    _f = escolher_fontes()
    linhas.append(f"- Fonte (texto/linha do tempo): {_f['texto_nome']} / {_f['mono_nome']}")
    if _f["aviso"]:
        linhas.append(f"- AVISO {_f['aviso']}: fonte base-14 com cp1252 (acentos fora do cp1252 viram '?')")
    linhas.append("")
    pag_ign = pags.get(ACAO_IGNORAR, 0)
    chars = texto_final_chars if texto_final_chars is not None else -1
    if preservacao:
        linhas.append("## Preservação")
        linhas.append(f"- Status: {preservacao.get('status')}")
        linhas.append(
            f"- Itens conferidos (presentes/ausentes): "
            f"{preservacao.get('valores_presentes')}/"
            f"{preservacao.get('valores_ausentes')}"
        )
        linhas.append(
            f"- Alertas de valores em páginas IGNORAR: "
            f"{preservacao.get('alertas_valor_ignorar')}"
        )
        linhas.append(
            f"- Erros de advogado em IGNORAR: "
            f"{preservacao.get('erro_adv_em_ignorar')}"
        )
        advs = preservacao.get("advogados_por_nome") or {}
        for nome, qtd in advs.items():
            linhas.append(f"- Ocorrências '{nome}' (páginas mantidas): {qtd}")
        linhas.append("")

    linhas.append("## Meta economia")
    linhas.append(
        f"- Meta: ≥{META_IGNORAR_PAGS_MIN} págs IGNORAR e "
        f"≤{META_TEXTO_CHARS_MAX} chars no texto final"
    )
    linhas.append(f"- Atual: IGNORAR={pag_ign} págs; texto_final_chars={chars}")
    if pag_ign >= META_IGNORAR_PAGS_MIN and (
        chars < 0 or chars <= META_TEXTO_CHARS_MAX
    ):
        linhas.append("- Meta economia: ATINGIDA")
    else:
        linhas.append(
            "- Meta economia: NÃO ATINGIDA — não se afrouxa V8; "
            "categoria inequívoca já priorizada; restante exige LER/REDUZIDA"
        )
    linhas.append("")
    linhas.append("## Validações")
    for v in validacoes:
        linhas.append(f"- {v}")
    linhas.append("")
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# Validações
# ---------------------------------------------------------------------------
def _ignorar_permitido_com_41_42(doc: Documento) -> bool:
    """Categoria inequívoca / regra especial pode IGNORAR apesar de 4.1/4.2.

    Exceto se cita os quatro advogados (aí não pode IGNORAR).
    """
    texto = f"{doc.mov_titulo or ''} {doc.arquivo_nome or ''} {doc.corpo_completo}"
    if cita_quatro_advogados(texto):
        return False
    ignora, _ = e_ignorar_43(doc)
    if ignora:
        return True
    # mandado cumprido só-imagem agora é REVISAO, não IGNORAR
    arq = arquivo_norm_stem(doc.arquivo_nome or "")
    if "procuracao_assinada" in arq:
        return True
    if e_procuracao(doc.mov_titulo or "", doc.arquivo_nome or ""):
        # procuração sem os quatro (já checado acima)
        return True
    return False


def _valores_rs_em_texto(texto: str) -> set[str]:
    """Extrai valores com prefixo R$ (normalizados, sem espaços)."""
    achados: set[str] = set()
    for m in re.finditer(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}", texto or "", re.IGNORECASE):
        raw = re.sub(r"\s+", "", m.group(0))
        num = re.sub(r"^R\$", "", raw, flags=re.IGNORECASE)
        if num:
            achados.add(num)
    # 6.289,63 pode aparecer sem R$ na planilha (p.81)
    if "6.289,63" in re.sub(r"\s+", "", texto or ""):
        achados.add("6.289,63")
    return achados


def _processo_e_regressao_v8(docs: list[Documento], capa: Optional[CapaInfo]) -> bool:
    alvo = normalizar(str(REGRESSAO_V8["processo"]))
    if capa and capa.processo and alvo in normalizar(capa.processo):
        return True
    for d in docs:
        for p in d.paginas:
            if p.rodape.processo and alvo in normalizar(p.rodape.processo):
                return True
    return False


def validar(
    docs: list[Documento],
    total_paginas: int,
    achados: list[Achado],
    paginas: list[Pagina],
    usuarios_carimbo: set[str],
    texto_final: str = "",
    capa: Optional[CapaInfo] = None,
) -> tuple[bool, list[str]]:
    msgs: list[str] = []
    ok = True
    bruto_por_pag = {p.n: p.texto_bruto for p in paginas}
    corpo_por_pag = {p.n: p.corpo for p in paginas}

    # 1. Soma de páginas
    soma = 0
    for d in docs:
        soma += d.pag_fim - d.pag_ini + 1
    cobertas: set[int] = set()
    for d in docs:
        for n in range(d.pag_ini, d.pag_fim + 1):
            if n in cobertas:
                ok = False
                msgs.append(f"FALHA 1: página {n} em mais de um documento")
            cobertas.add(n)
        if d.acao not in (ACAO_LER, ACAO_REDUZIDA, ACAO_IGNORAR, ACAO_REVISAO):
            ok = False
            msgs.append(f"FALHA 1: ação inválida {d.acao} págs {d.pag_ini}-{d.pag_fim}")
    if soma != total_paginas or len(cobertas) != total_paginas:
        ok = False
        msgs.append(
            f"FALHA 1: soma páginas classificadas={soma} "
            f"cobertas={len(cobertas)} total_pdf={total_paginas}"
        )
    else:
        msgs.append(
            f"OK 1: soma LER+REDUZIDA+IGNORAR+REVISAO_VISUAL == {total_paginas}"
        )

    # 2. Doc 4.2 IGNORAR só ok se categoria inequívoca (sem os 4 advogados)
    for d in docs:
        if d.acao != ACAO_IGNORAR:
            continue
        forcar, motivo = indica_ler_42(d.mov_titulo or "", d.arquivo_nome or "")
        if not forcar:
            continue
        if _ignorar_permitido_com_41_42(d):
            continue
        ok = False
        msgs.append(
            f"FALHA 2: doc 4.2 IGNORAR sem categoria inequívoca mov={d.mov_num} "
            f"arquivo={d.arquivo_nome} ({motivo})"
        )
    if not any(m.startswith("FALHA 2") for m in msgs):
        msgs.append(
            "OK 2: IGNORAR com 4.2 só quando categoria inequívoca "
            "(exceto 4 advogados)"
        )

    # 3. Gatilho 4.1 em IGNORAR só ok se categoria inequívoca (sem os 4)
    for d in docs:
        if d.acao != ACAO_IGNORAR:
            continue
        busca = texto_busca_gatilhos(d)
        if not tem_gatilho_41(busca):
            continue
        if _ignorar_permitido_com_41_42(d):
            continue
        ok = False
        msgs.append(
            f"FALHA 3: gatilho 4.1 em IGNORAR sem categoria inequívoca "
            f"mov={d.mov_num} arquivo={d.arquivo_nome}"
        )
    if not any(m.startswith("FALHA 3") for m in msgs):
        msgs.append(
            "OK 3: IGNORAR com 4.1 só quando categoria inequívoca "
            "(exceto 4 advogados)"
        )

    # 4. Nome usuário carimbo NÃO em achados como advogado
    for a in achados:
        if a.tipo not in ("advogado", "intimacao_advogado"):
            continue
        for u in usuarios_carimbo:
            if u and contem_normalizado(a.valor_bruto, u):
                if normalizar(u) == normalizar(a.valor_bruto) or contem_normalizado(
                    a.trecho, f"Usuário: {u}"
                ):
                    ok = False
                    msgs.append(
                        f"FALHA 4: usuário carimbo em achados como advogado: {u}"
                    )
    if not any(m.startswith("FALHA 4") for m in msgs):
        msgs.append("OK 4: carimbo Usuário não aparece como advogado em achados")

    # 5. Cada valor em achados literalmente em texto_bruto da página
    for a in achados:
        if a.valor_bruto in (None, "não localizado", ""):
            continue
        bruto = bruto_por_pag.get(a.pagina_fisica, "")
        vb_compacto = re.sub(r"\s+", "", a.valor_bruto)
        bruto_compacto = re.sub(r"\s+", "", bruto)
        if a.valor_bruto in bruto or vb_compacto in bruto_compacto:
            continue
        em_ocr = any(
            d.ocr_texto and a.valor_bruto in d.ocr_texto
            for d in docs
            if d.pag_ini <= a.pagina_fisica <= d.pag_fim
        )
        if em_ocr:
            continue
        if a.tipo == "boleto_arquivo" and any(
            a.valor_bruto == (d.arquivo_nome or "")
            for d in docs
            if d.pag_ini <= a.pagina_fisica <= d.pag_fim
        ):
            continue
        ok = False
        msgs.append(
            f"FALHA 5: valor_bruto não está no texto_bruto "
            f"pág {a.pagina_fisica}: {a.valor_bruto!r} tipo={a.tipo}"
        )
    if not any(m.startswith("FALHA 5") for m in msgs):
        msgs.append("OK 5: valores de achados presentes no texto_bruto da página")

    # 6. so_imagem=True ⇒ corpo < 60
    for p in paginas:
        if not p.so_imagem:
            continue
        if len((p.corpo or "").strip()) >= CORPO_SO_IMAGEM_LIMITE:
            ok = False
            msgs.append(
                f"FALHA 6: página {p.n} marcada so_imagem com "
                f"corpo≥{CORPO_SO_IMAGEM_LIMITE} (len={len(p.corpo.strip())})"
            )
    if not any(m.startswith("FALHA 6") for m in msgs):
        msgs.append("OK 6: so_imagem só com corpo < 60")

    # 7. Valores R$ no corpo (corte correto) de LER/REDUZIDA → texto final
    texto_final_compacto = re.sub(r"\s+", "", texto_final or "")
    valores_esperados: set[str] = set()
    for d in docs:
        if d.acao not in (ACAO_LER, ACAO_REDUZIDA):
            continue
        for p in d.paginas:
            valores_esperados |= _valores_rs_em_texto(corpo_por_pag.get(p.n) or "")
    # explícito: 6.289,63 se estiver no corpo de página LER/REDUZIDA
    for d in docs:
        if d.acao not in (ACAO_LER, ACAO_REDUZIDA):
            continue
        for p in d.paginas:
            if "6.289,63" in re.sub(r"\s+", "", corpo_por_pag.get(p.n) or ""):
                valores_esperados.add("6.289,63")
    faltando_v7: list[str] = []
    for v in sorted(valores_esperados):
        num = re.sub(r"^R\$", "", re.sub(r"\s+", "", v), flags=re.IGNORECASE)
        if num in texto_final_compacto or f"R${num}" in texto_final_compacto:
            continue
        faltando_v7.append(v)
    if not (texto_final or "").strip():
        ok = False
        msgs.append("FALHA 7: texto_final vazio — texto_para_ia não gerado")
    elif faltando_v7:
        ok = False
        amostra = ", ".join(faltando_v7[:12])
        msgs.append(
            f"FALHA 7: valores R$ de LER/REDUZIDA ausentes no texto final: {amostra}"
        )
    else:
        msgs.append(
            "OK 7: valores R$ de páginas LER/REDUZIDA presentes no texto final "
            "(incl. 6.289,63 quando aplicável)"
        )

    # 8. Regressão processo-alvo (skip se PDF diferente)
    if not _processo_e_regressao_v8(docs, capa):
        msgs.append(
            "OK 8: V8 skip — processo ≠ "
            f"{REGRESSAO_V8['processo']} (regressão não aplicável)"
        )
    else:
        falhas_v8: list[str] = []
        tf = texto_final or ""
        tf_n = normalizar(tf)
        # valores fortes
        for val in REGRESSAO_V8["valores_fortes"]:  # type: ignore[attr-defined]
            if str(val) not in tf and str(val) not in re.sub(r"\s+", "", tf):
                falhas_v8.append(f"valor ausente: {val}")
        # 2 substabelecimentos (arquivo ou título)
        n_subs = sum(
            1
            for d in docs
            if "substabel" in normalizar(f"{d.mov_titulo or ''} {d.arquivo_nome or ''}")
            and d.acao != ACAO_IGNORAR
        )
        if n_subs < int(REGRESSAO_V8["substabelecimentos_min"]):  # type: ignore[arg-type]
            # fallback: ocorrência no texto
            if tf_n.count("substabel") < 2:
                falhas_v8.append(
                    f"substabelecimentos<{REGRESSAO_V8['substabelecimentos_min']} "
                    f"(docs={n_subs})"
                )
        # bloqueio / SISBAJUD
        if not any(normalizar(m) in tf_n for m in REGRESSAO_V8["bloqueio_markers"]):  # type: ignore[union-attr]
            tem_doc_bloq = any(
                any(normalizar(m) in normalizar(d.arquivo_nome or "") for m in REGRESSAO_V8["bloqueio_markers"])  # type: ignore[union-attr]
                and d.acao != ACAO_IGNORAR
                for d in docs
            )
            if not tem_doc_bloq:
                falhas_v8.append("bloqueio/SISBAJUD ausente")
        # alvará
        if not any(normalizar(m) in tf_n for m in REGRESSAO_V8["alvara_markers"]):  # type: ignore[union-attr]
            tem_alvara = any(
                "alvar" in normalizar(f"{d.mov_titulo or ''} {d.arquivo_nome or ''}")
                and d.acao != ACAO_IGNORAR
                for d in docs
            )
            if not tem_alvara:
                falhas_v8.append("alvará ausente")
        # 15 boletos / págs REDUZIDA
        pags_boleto = 0
        for d in docs:
            if d.acao != ACAO_REDUZIDA:
                continue
            if e_boleto_guia(d.mov_titulo or "", d.arquivo_nome or "", d.corpo_completo):
                pags_boleto += d.pag_fim - d.pag_ini + 1
        ref = str(REGRESSAO_V8["boleto_arquivo_ref"])
        tem_ref = any(
            ref.lower() in (d.arquivo_nome or "").lower() and d.acao == ACAO_REDUZIDA
            for d in docs
        )
        if pags_boleto < int(REGRESSAO_V8["boletos_paginas_min"]) and not (  # type: ignore[arg-type]
            tem_ref and pags_boleto >= 15
        ):
            falhas_v8.append(
                f"boletos REDUZIDA págs={pags_boleto} "
                f"(mín {REGRESSAO_V8['boletos_paginas_min']}; ref={ref})"
            )
        if falhas_v8:
            ok = False
            msgs.append("FALHA 8: regressão V8 — " + "; ".join(falhas_v8))
        else:
            msgs.append(
                "OK 8: regressão V8 "
                f"({REGRESSAO_V8['processo']}: valores, substabel×2, "
                "bloqueio, alvará, ≥15 págs boleto)"
            )

    return ok, msgs


# ---------------------------------------------------------------------------
# Pipeline por PDF
# ---------------------------------------------------------------------------
def processar_pdf(pdf_path: Path, saida_raiz: Path) -> dict[str, Any]:
    print(f"\n=== Processando: {pdf_path.name} ===")
    paginas = extrair_paginas(pdf_path)
    total = len(paginas)
    print(f"  Páginas: {total}")

    capa = extrair_capa(paginas)
    numero = obter_numero_processo(paginas, capa, pdf_path.stem)
    # sanitizar pasta / nome do resumo
    numero_safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", numero).strip(" .") or "processo"
    pasta_proc = saida_raiz / numero_safe
    pasta_proc.mkdir(parents=True, exist_ok=True)
    pasta_img = pasta_proc / "imagens"

    # PNGs de uma execução anterior não valem para a triagem atual
    for antigo in pasta_img.glob("p[0-9]*.png"):
        antigo.unlink(missing_ok=True)

    docs = agrupar_documentos(paginas)
    print(f"  Documentos agrupados: {len(docs)} (PDF com {total} páginas)")

    usuarios_carimbo: set[str] = set()
    for p in paginas:
        if p.rodape.usuario_exportacao:
            usuarios_carimbo.add(p.rodape.usuario_exportacao)

    for i, doc in enumerate(docs, 1):
        classificar_documento(doc)
        if total >= 50 and (i % 25 == 0 or i == len(docs)):
            print(f"  Triagem: {i}/{len(docs)} documentos", flush=True)

    revisao = [d for d in docs if d.acao == ACAO_REVISAO]
    for i, doc in enumerate(revisao, 1):
        aplicar_ocr_ou_png(pdf_path, doc, pasta_img)
        if revisao and (i % 5 == 0 or i == len(revisao)):
            print(f"  OCR/PNG: {i}/{len(revisao)} docs REVISAO_VISUAL", flush=True)

    achados = extrair_achados(docs, usuarios_carimbo)

    # Filtrar achados: carimbo usuário nunca como advogado
    achados_limpos: list[Achado] = []
    for a in achados:
        if a.tipo in ("advogado", "intimacao_advogado"):
            skip = False
            for u in usuarios_carimbo:
                if u and normalizar(a.valor_bruto) == normalizar(u):
                    skip = True
                    break
            if skip:
                continue
        achados_limpos.append(a)
    achados = achados_limpos

    # Datas da timeline (Ajuste 2) — não altera triagem
    cats_data = enriquecer_datas_timeline(docs, capa)

    # texto para IA (LER + REDUZIDA com corpos) — antes de validar (V7/V8)
    texto_ia = gerar_texto_para_ia(docs, capa)
    ok, mensagens_val = validar(
        docs, total, achados, paginas, usuarios_carimbo, texto_final=texto_ia, capa=capa
    )
    for m in mensagens_val:
        print(f"  [VALIDAÇÃO] {m}")
    if not ok:
        raise RuntimeError(
            f"Validação falhou para {pdf_path.name}. "
            + " | ".join(m for m in mensagens_val if m.startswith("FALHA"))
        )

    # triagem.csv
    triagem_rows = []
    for d in docs:
        row = {
            "pag_ini": d.pag_ini,
            "pag_fim": d.pag_fim,
            "movimentacao": d.mov_num if d.mov_num is not None else "",
            "titulo": d.mov_titulo or "",
            "arquivo": d.arquivo_nome or "",
            "acao": d.acao,
            "motivo": d.motivo,
        }
        if d.metadados_extra:
            row["motivo"] = (
                f"{d.motivo} | meta={json.dumps(d.metadados_extra, ensure_ascii=False)}"
            )
        triagem_rows.append(row)
    escrever_csv(
        pasta_proc / "triagem.csv",
        triagem_rows,
        ["pag_ini", "pag_fim", "movimentacao", "titulo", "arquivo", "acao", "motivo"],
    )

    # achados.json
    with (pasta_proc / "achados.json").open("w", encoding="utf-8") as f:
        json.dump([a.as_dict() for a in achados], f, ensure_ascii=False, indent=2)

    # PDF Para_Leitura (marcadores + timeline) — Ajustes 2/3
    nome_pdf = f"{numero_safe}_Para_Leitura.pdf"
    path_pdf = pasta_proc / nome_pdf
    meta_pdf = gerar_pdf_para_leitura(pdf_path, docs, path_pdf)
    n_pdf = int(meta_pdf.get("paginas") or 0)
    n_marc = int(meta_pdf.get("n_marcadores") or 0)

    # Regenerar texto_ia após pag_neste/marcadores preenchidos
    texto_ia = gerar_texto_para_ia(docs, capa)
    path_txt = pasta_proc / "texto_para_ia.txt"
    path_txt.write_text(texto_ia, encoding="utf-8")
    path_txt_num = pasta_proc / f"{numero_safe}_texto_para_ia.txt"
    if path_txt_num.resolve() != path_txt.resolve():
        path_txt_num.write_text(texto_ia, encoding="utf-8")

    # linha_do_tempo.csv (com fonte_data e pag_neste)
    lt = montar_linha_do_tempo(docs)
    escrever_csv(
        pasta_proc / "linha_do_tempo.csv",
        lt,
        [
            "n",
            "data",
            "fonte_data",
            "tipo",
            "assinante",
            "ha_arquivo",
            "pag_orig",
            "pag_neste",
            "acao_triagem",
            "movimentacao",
        ],
    )

    # Ajuste 1 — preservação
    status_pres, rows_pres, resumo_pres = validar_preservacao(
        docs, path_pdf, meta_pdf
    )
    escrever_csv(
        pasta_proc / "preservacao.csv",
        rows_pres,
        [
            "tipo",
            "pag_orig",
            "pag_neste",
            "valor",
            "presente",
            "acao",
            "trecho",
        ],
    )
    msgs_vm = validar_v_data_v_marc(docs, meta_pdf, cats_data, path_pdf)
    for m in msgs_vm:
        print(f"  [VALIDAÇÃO] {m}")
        mensagens_val.append(m)
    msgs_ofa, flags_ofa, frases_marc = validar_ordem_frase_acento(
        docs, meta_pdf, path_pdf, pdf_path
    )
    for m in msgs_ofa:
        print(f"  [VALIDAÇÃO] {m}")
        mensagens_val.append(m)
    for fr in frases_marc:
        print(f"  [FRASE] mov={fr['mov']} pág.{fr['pag_neste']}: {fr['frase']}")
    msgs_vm = msgs_vm + [m for m in msgs_ofa if m.startswith("FALHA")]
    print(f"  [PRESERVACAO] status={status_pres} ausentes={resumo_pres.get('valores_ausentes')}")

    if status_pres == "FALHA_PRESERVACAO" or any(
        m.startswith("FALHA") for m in msgs_vm
    ):
        # Relata e marca status; ainda gera cobertura
        print(f"  AVISO: FALHA_PRESERVACAO/V-DATA/V-MARC em {pdf_path.name}")

    nome_rel = f"{numero_safe}_Relatorio_Documentos.csv"
    rel_rows = gerar_relatorio_documentos(docs)
    escrever_csv(
        pasta_proc / nome_rel,
        rel_rows,
        [
            "status",
            "acao",
            "movimentacao",
            "titulo",
            "arquivo",
            "pag_ini",
            "pag_fim",
            "motivo",
        ],
    )
    n_ficou = sum(1 for r in rel_rows if r["status"] == "FICOU")
    n_saiu = sum(1 for r in rel_rows if r["status"] == "SAIU")
    print(
        f"  PDF para leitura: {nome_pdf} ({n_pdf} páginas, marcadores={n_marc}) | "
        f"relatório: {nome_rel} (FICOU={n_ficou} SAIU={n_saiu})"
    )

    # cobertura.md
    (pasta_proc / "cobertura.md").write_text(
        gerar_cobertura(
            docs,
            total,
            mensagens_val,
            texto_final_chars=len(texto_ia),
            preservacao=resumo_pres,
            n_marcadores=n_marc,
        ),
        encoding="utf-8",
    )

    contagem = {ACAO_LER: 0, ACAO_REDUZIDA: 0, ACAO_IGNORAR: 0, ACAO_REVISAO: 0}
    for d in docs:
        n_pags = d.pag_fim - d.pag_ini + 1
        contagem[d.acao] = contagem.get(d.acao, 0) + n_pags

    status_final = "OK"
    if status_pres == "FALHA_PRESERVACAO" or any(
        m.startswith("FALHA") for m in msgs_vm
    ):
        status_final = "FALHA_PRESERVACAO"
    elif status_pres == "ALERTA":
        status_final = "ALERTA"

    resumo = {
        "pdf": pdf_path.name,
        "processo": numero,
        "paginas": total,
        "paginas_reduzido": n_pdf,
        "documentos": len(docs),
        "pag_ler": contagem.get(ACAO_LER, 0),
        "pag_reduzida": contagem.get(ACAO_REDUZIDA, 0),
        "pag_ignorar": contagem.get(ACAO_IGNORAR, 0),
        "pag_revisao_visual": contagem.get(ACAO_REVISAO, 0),
        "n_marcadores": n_marc,
        "itens_ausentes_preservacao": resumo_pres.get("valores_ausentes", 0),
        "alertas_valor_ignorar": resumo_pres.get("alertas_valor_ignorar", 0),
        "achados": len(achados),
        "pasta": str(pasta_proc),
        "validacao": status_final,
        "ordem_ok": "SIM" if flags_ofa["ordem_ok"] else "NAO",
        "frases_ok": "SIM" if flags_ofa["frases_ok"] else "NAO",
        "fonte_usada": f"{meta_pdf.get('fonte_texto')} + {meta_pdf.get('fonte_mono')}",
        "aviso_fonte": meta_pdf.get("aviso_fonte") or "",
    }
    print(
        f"  Resultado: LER={resumo['pag_ler']} REDUZIDA={resumo['pag_reduzida']} "
        f"IGNORAR={resumo['pag_ignorar']} REVISAO={resumo['pag_revisao_visual']} "
        f"MARCADOR={n_marc} status={status_final}"
    )
    return resumo


def _resumos_anteriores(path: Path, novos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Linhas já gravadas que não foram refeitas agora (chave: pdf + processo)."""
    if not path.is_file():
        return []
    refeitos = {(str(r.get("pdf")), str(r.get("processo"))) for r in novos}
    with path.open(encoding="utf-8", newline="") as f:
        return [
            r for r in csv.DictReader(f) if (r.get("pdf"), r.get("processo")) not in refeitos
        ]


def escrever_resumos(
    resumos: list[dict[str, Any]], saida: Path, *, acumular: bool = False
) -> None:
    """Grava resumo_geral.csv e resumo_lote.csv na raiz da saída.

    Com `acumular`, o resumo_geral mantém as linhas dos lotes anteriores; o
    resumo_lote traz sempre só o lote atual.
    """
    geral = saida / "resumo_geral.csv"
    escrever_csv(
        geral,
        (_resumos_anteriores(geral, resumos) if acumular else []) + resumos,
        [
            "pdf",
            "processo",
            "paginas",
            "paginas_reduzido",
            "documentos",
            "pag_ler",
            "pag_reduzida",
            "pag_ignorar",
            "pag_revisao_visual",
            "n_marcadores",
            "itens_ausentes_preservacao",
            "alertas_valor_ignorar",
            "achados",
            "pasta",
            "validacao",
            "ordem_ok",
            "frases_ok",
            "fonte_usada",
            "aviso_fonte",
        ],
    )
    lote_rows = [
        {
            "processo": r.get("processo"),
            "paginas_originais": r.get("paginas"),
            "paginas_reduzido": r.get("paginas_reduzido"),
            "itens_ausentes_preservacao": r.get("itens_ausentes_preservacao"),
            "alertas_valor_ignorar": r.get("alertas_valor_ignorar"),
            "n_marcadores": r.get("n_marcadores"),
            "status": r.get("validacao"),
            "ordem_ok": r.get("ordem_ok"),
            "frases_ok": r.get("frases_ok"),
            "fonte_usada": r.get("fonte_usada"),
            "aviso_fonte": r.get("aviso_fonte"),
        }
        for r in resumos
    ]
    escrever_csv(
        saida / "resumo_lote.csv",
        lote_rows,
        [
            "processo",
            "paginas_originais",
            "paginas_reduzido",
            "itens_ausentes_preservacao",
            "alertas_valor_ignorar",
            "n_marcadores",
            "status",
            "ordem_ok",
            "frases_ok",
            "fonte_usada",
            "aviso_fonte",
        ],
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Pré-processador de PDFs Projudi/TJGO"
    )
    parser.add_argument(
        "--entrada", required=True, help="Pasta com PDFs de entrada"
    )
    parser.add_argument(
        "--saida", required=True, help="Pasta de saída"
    )
    args = parser.parse_args()

    entrada = Path(args.entrada)
    saida = Path(args.saida)
    if not entrada.is_dir():
        print(f"Erro: pasta de entrada não encontrada: {entrada}", file=sys.stderr)
        return 1
    saida.mkdir(parents=True, exist_ok=True)

    pdfs = sorted(entrada.glob("*.pdf")) + sorted(entrada.glob("*.PDF"))
    # dedup case-insensitive no Windows
    vistos: set[str] = set()
    pdfs_unicos: list[Path] = []
    for p in pdfs:
        key = str(p.resolve()).lower()
        if key not in vistos:
            vistos.add(key)
            pdfs_unicos.append(p)

    if not pdfs_unicos:
        print(f"Nenhum PDF em {entrada}")
        return 1

    print(f"PDFs encontrados: {len(pdfs_unicos)}")
    resumos: list[dict[str, Any]] = []
    erros: list[str] = []

    for pdf in pdfs_unicos:
        try:
            resumos.append(processar_pdf(pdf, saida))
        except Exception as exc:  # noqa: BLE001
            msg = f"{pdf.name}: {exc}"
            print(f"  ERRO — parado neste PDF: {msg}", file=sys.stderr)
            erros.append(msg)
            # Spec: se validação falhar, PARE e relate
            break

    if resumos:
        escrever_resumos(resumos, saida)
        print(f"\nresumo_geral.csv → {saida / 'resumo_geral.csv'}")
        print(f"resumo_lote.csv → {saida / 'resumo_lote.csv'}")

    if erros:
        print("\nProcessamento interrompido por falha de validação/erro:")
        for e in erros:
            print(f"  - {e}")
        return 2

    # Em lote, falha de preservação não interrompe o loop, mas reflete no status
    if any(r.get("validacao") == "FALHA_PRESERVACAO" for r in resumos):
        print("\nConcluído com FALHA_PRESERVACAO em um ou mais processos.")
        return 3

    print("\nConcluído com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
