"""4.2 Separação Projudi: capa, âncora Processo: antes de Movimentacao, exclusões."""

from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from coleta.pdf_io import PaginaExtraida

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
# Uma linha ou quebrada; ver também coleta.carimbo.RE_CARIMBO_USUARIO
RE_USUARIO_CARIMBO = re.compile(
    r"Usu[aá]rio:\s*(.+?)\s*-\s*Data:",
    re.IGNORECASE | re.DOTALL,
)
RE_USUARIO_BUSCAS = re.compile(
    r"Usu[aá]rio\s+de\s+buscas|Usuario\s+de\s+buscas",
    re.IGNORECASE,
)
# CNJ estrutural (capa / cabeçalhos) — padrão NNNNNNN-DD.AAAA.J.TR.OOOO
RE_CNJ = re.compile(
    r"\b(\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4})\b"
)
RE_CAPA_PROCESSO = re.compile(
    r"(?:N[ºo°.]?\s*(?:do\s+)?[Pp]rocesso|[Pp]rocesso)\s*"
    r"(?:n[ºo°.]?|[:.])?\s*([\d./\-]+)",
    re.IGNORECASE,
)


def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def _candidato_e_rodape_projudi(trecho: str) -> bool:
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
    """Índice de 'Processo:' logo antes de Movimentacao — NÃO a 1ª Processo:."""
    m_mov = RE_MOVIMENTACAO.search(texto)
    if m_mov:
        prefixo = texto[: m_mov.start()]
        ultimo = -1
        for m in RE_PROCESSO_LINHA.finditer(prefixo):
            fim_linha = prefixo.find("\n", m.start())
            linha = prefixo[m.start() : fim_linha if fim_linha >= 0 else len(prefixo)]
            if re.match(r"^Processo:\s*([\d./\-]+)", linha, re.IGNORECASE):
                ultimo = m.start()
        if ultimo >= 0:
            return ultimo

    for m in RE_PROCESSO_LINHA.finditer(texto):
        fim_linha = texto.find("\n", m.start())
        linha = texto[m.start() : fim_linha if fim_linha >= 0 else len(texto)]
        if not re.match(r"^Processo:\s*([\d./\-]+)", linha, re.IGNORECASE):
            continue
        candidato = texto[m.start() :]
        if _candidato_e_rodape_projudi(candidato):
            return m.start()
    return -1


@dataclass
class RodapeInfo:
    processo: Optional[str] = None
    mov_num: Optional[int] = None
    mov_titulo: Optional[str] = None
    arquivo_num: Optional[int] = None
    arquivo_nome: Optional[str] = None
    pag_doc: Optional[int] = None
    pag_doc_total: Optional[int] = None
    usuario_exportacao: Optional[str] = None
    texto_rodape: str = ""
    inicio_rodape: int = -1


@dataclass
class PaginaSeparada:
    numero: int
    texto_completo: str
    corpo: str
    rodape: RodapeInfo
    eh_capa: bool = False
    eh_exclusao_tecnica: bool = False
    motivo_exclusao: str = ""
    estrutura_incerta: bool = False


@dataclass
class SeparacaoResultado:
    paginas: list[PaginaSeparada]
    cnj: Optional[str]
    cnj_origem: str  # capa|rodape|SEM_CNJ|MULTIPLOS
    multiplos_processos: bool = False
    processos_encontrados: list[str] = field(default_factory=list)
    exclusoes: list[dict] = field(default_factory=list)
    estrutura_incerta_global: bool = False


def parsear_rodape(texto_rodape: str) -> RodapeInfo:
    info = RodapeInfo(texto_rodape=texto_rodape)
    m = RE_PROCESSO_LINHA.search(texto_rodape)
    if m:
        info.processo = m.group(1).strip()
    m = RE_MOVIMENTACAO.search(texto_rodape)
    if m:
        info.mov_num = int(m.group(1))
        info.mov_titulo = (m.group(2) or "").strip() or None
    m = RE_ARQUIVO.search(texto_rodape)
    if m:
        info.arquivo_num = int(m.group(1))
        info.arquivo_nome = m.group(2).strip()
        info.pag_doc = int(m.group(3))
        info.pag_doc_total = int(m.group(4))
    m = RE_USUARIO_CARIMBO.search(texto_rodape)
    if m:
        info.usuario_exportacao = m.group(1).strip()
    return info


def _eh_carimbo_buscas(texto: str) -> bool:
    if RE_USUARIO_BUSCAS.search(texto):
        return True
    # página só com carimbo típico de exportação de buscas
    n = normalizar(texto)
    if "usuario de buscas" in n:
        return True
    return False


def extrair_cnjs_texto(texto: str) -> list[str]:
    found = RE_CNJ.findall(texto)
    # dedupe preservando ordem
    seen: set[str] = set()
    out: list[str] = []
    for c in found:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def detectar_cnj_capa(paginas: list[PaginaExtraida], max_paginas: int = 3) -> Optional[str]:
    for p in paginas[:max_paginas]:
        # Preferir padrão CNJ completo
        cnjs = extrair_cnjs_texto(p.texto)
        if cnjs:
            return cnjs[0]
        m = RE_CAPA_PROCESSO.search(p.texto)
        if m:
            cand = m.group(1).strip()
            if RE_CNJ.fullmatch(cand) or RE_CNJ.search(cand):
                mm = RE_CNJ.search(cand)
                return mm.group(1) if mm else cand
            # número solto só se parecer CNJ-like
            if re.search(r"\d{7}-\d{2}\.", cand):
                return cand
    return None


def separar_paginas(
    paginas: list[PaginaExtraida],
    sha256: str,
) -> SeparacaoResultado:
    """Separa corpo/rodapé, marca capa, exclusões técnicas e CNJ."""
    resultado_paginas: list[PaginaSeparada] = []
    exclusoes: list[dict] = []
    processos: list[str] = []
    estrutura_incerta_global = False

    cnj_capa = detectar_cnj_capa(paginas)

    for i, pag in enumerate(paginas):
        texto = pag.texto or ""
        inicio = localizar_inicio_rodape(texto)
        if inicio >= 0:
            corpo = texto[:inicio]
            rodape_txt = texto[inicio:]
            rodape = parsear_rodape(rodape_txt)
            rodape.inicio_rodape = inicio
            estrutura_incerta = False
        else:
            corpo = texto
            rodape = RodapeInfo()
            # Sem âncora Projudi: estrutura incerta (exceto capa inicial)
            estrutura_incerta = i > 0 and bool(texto.strip())
            if estrutura_incerta:
                estrutura_incerta_global = True

        if rodape.processo:
            if rodape.processo not in processos:
                processos.append(rodape.processo)

        eh_capa = i == 0 and (
            cnj_capa is not None
            or bool(RE_CAPA_PROCESSO.search(texto))
            or "capa" in normalizar(texto[:200])
            or inicio < 0
        )
        # primeira página sem rodapé típico também pode ser capa
        if i == 0 and inicio < 0:
            eh_capa = True
            estrutura_incerta = False

        eh_excl = False
        motivo_excl = ""
        if _eh_carimbo_buscas(texto):
            # página predominantemente carimbo de buscas
            corpo_limpo = corpo.strip()
            if len(corpo_limpo) < 80 or _eh_carimbo_buscas(corpo):
                eh_excl = True
                motivo_excl = "carimbo_usuario_de_buscas"
                exclusoes.append(
                    {
                        "pagina": pag.numero,
                        "motivo": motivo_excl,
                        "trecho": texto[:200].replace("\n", " "),
                    }
                )

        resultado_paginas.append(
            PaginaSeparada(
                numero=pag.numero,
                texto_completo=texto,
                corpo=corpo,
                rodape=rodape,
                eh_capa=eh_capa,
                eh_exclusao_tecnica=eh_excl,
                motivo_exclusao=motivo_excl,
                estrutura_incerta=estrutura_incerta,
            )
        )

    # CNJ final
    multiplos = False
    cnj: Optional[str] = None
    origem = "SEM_CNJ"

    cnjs_norm: list[str] = []
    for p in processos:
        m = RE_CNJ.search(p)
        if m:
            cnjs_norm.append(m.group(1))
        elif p not in cnjs_norm:
            cnjs_norm.append(p)

    unicos = list(dict.fromkeys(cnjs_norm))
    if cnj_capa:
        if unicos and any(u != cnj_capa for u in unicos if RE_CNJ.search(u or "")):
            # conflito capa vs rodapés distintos
            outros = [u for u in unicos if u != cnj_capa]
            if outros:
                multiplos = True
        cnj = cnj_capa
        origem = "capa"
    elif len(unicos) == 1:
        cnj = unicos[0]
        origem = "rodape"
    elif len(unicos) > 1:
        multiplos = True
        origem = "MULTIPLOS"
        cnj = None
    else:
        # SEM_CNJ_<hash curto>
        cnj = f"SEM_CNJ_{sha256[:16]}"
        origem = "SEM_CNJ"

    if multiplos:
        origem = "MULTIPLOS"

    return SeparacaoResultado(
        paginas=resultado_paginas,
        cnj=cnj if not multiplos else None,
        cnj_origem=origem,
        multiplos_processos=multiplos,
        processos_encontrados=unicos if unicos else ([cnj_capa] if cnj_capa else []),
        exclusoes=exclusoes,
        estrutura_incerta_global=estrutura_incerta_global
        or any(p.estrutura_incerta for p in resultado_paginas),
    )


def gravar_exclusoes_csv(exclusoes: list[dict], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["pagina", "motivo", "trecho"])
        w.writeheader()
        for e in exclusoes:
            w.writerow(e)


def identificador_pasta(sep: SeparacaoResultado, sha256: str) -> str:
    """Retorna o identificador de pasta (CNJ ou SEM_CNJ_hash)."""
    if sep.multiplos_processos:
        return f"MULTIPLOS_PROCESSOS_{sha256[:16]}"
    if sep.cnj:
        return sep.cnj
    return f"SEM_CNJ_{sha256[:16]}"
