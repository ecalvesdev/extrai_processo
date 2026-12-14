"""4.4 Triagem dois níveis: proteção ADV primeiro; ações I01–I06."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from coleta.constantes import (
    ACAO_FALHA_TECNICA,
    ACAO_IGNORAR,
    ACAO_PENDENCIA_VISUAL,
    ACAO_VARRER,
    ACAO_VARRER_REDUZIDO,
    ADVOGADOS_FIXOS,
    ADVOGADOS_NOMES_BUSCA,
    I01,
    I02,
    I03,
    I04,
    I05,
    I06,
    LIMITE_TEXTO_VAZIO,
    OABS_BUSCA,
)
from coleta.carimbo import mascarar_carimbos_usuario
from coleta.documentos import DocumentosResultado
from coleta.pdf_io import PaginaExtraida
from coleta.separacao import PaginaSeparada, SeparacaoResultado, normalizar


@dataclass
class TriagemPagina:
    pagina: int
    acao: str
    regra: str
    motivo: str
    protecao_adv: bool
    png: str = ""


def texto_busca_adv(ps: PaginaSeparada | str) -> str:
    """Texto para match ADV: prefer corpo; sempre sem carimbo Usuário/Data."""
    if isinstance(ps, str):
        return mascarar_carimbos_usuario(ps)
    # Corpo (sem rodapé Projudi) + máscara residual do carimbo
    base = ps.corpo if ps.corpo is not None else ps.texto_completo
    return mascarar_carimbos_usuario(base)


def pagina_cita_advogado_fixo(texto: str) -> bool:
    """True se menciona nome/OAB dos 4 advogados FORA do carimbo Usuário/Data.

    O carimbo do exportador nunca conta como ADV. Preferir passar o retorno de
    `texto_busca_adv(PaginaSeparada)` (corpo sem rodapé + máscara).
    """
    if not texto:
        return False
    texto = mascarar_carimbos_usuario(texto)
    n = normalizar(texto)
    for nome in ADVOGADOS_NOMES_BUSCA:
        if nome in n:
            return True
    # OAB com ou sem pontos
    for oab in OABS_BUSCA:
        if oab.lower() in n.replace(" ", ""):
            # exigir contexto mínimo OAB ou dígitos com ponto típico
            if oab in texto or oab.replace(".", "") in re.sub(r"\D", "", texto):
                return True
        # busca explícita do padrão com pontos
        if "." in oab and oab in texto:
            return True
    # OAB via regex próximo a menção
    for adv in ADVOGADOS_FIXOS:
        if adv.oab in texto or adv.oab_digitos in re.sub(r"[^\d]", "", texto):
            # evita falso positivo: exigir "oab" perto ou nome
            if re.search(
                rf"OAB.*?{re.escape(adv.oab)}|{re.escape(adv.oab)}",
                texto,
                re.IGNORECASE,
            ):
                return True
            if any(parte in n for parte in normalizar(adv.nome).split()):
                return True
    return False


def _densidade_baixa(texto: str) -> bool:
    t = texto.strip()
    if len(t) < 120:
        return True
    # muitas linhas curtas repetitivas
    linhas = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if len(linhas) >= 5:
        unicas = set(normalizar(x) for x in linhas)
        if len(unicas) <= max(2, len(linhas) // 4):
            return True
    return False


def triar_paginas(
    sep: SeparacaoResultado,
    inv_paginas: list[PaginaExtraida],
    docs_res: DocumentosResultado,
    estrutura_incerta: bool,
) -> list[TriagemPagina]:
    """Aplica proteção ADV primeiro, depois I02–I06."""
    # mapa página → tem arquivo / mov relevante
    paginas_com_doc: set[int] = set()
    for d in docs_res.documentos:
        if d.tem_arquivo or d.mov_titulo == "CAPA":
            paginas_com_doc.update(d.paginas)
        elif d.mov_num is not None:
            paginas_com_doc.update(d.paginas)

    falhas = {p.numero: p.falha for p in inv_paginas}
    out: list[TriagemPagina] = []

    for ps in sep.paginas:
        n = ps.numero
        texto = ps.texto_completo
        # I01: ADV só fora do carimbo (corpo / texto mascarado)
        protecao = pagina_cita_advogado_fixo(texto_busca_adv(ps))
        falha = falhas.get(n)

        # I04 falha técnica
        if falha:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_FALHA_TECNICA,
                    regra=I04,
                    motivo=f"falha_leitura:{falha[:80]}",
                    protecao_adv=protecao,
                )
            )
            continue

        # I01 proteção ADV — nunca IGNORAR
        if protecao:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_VARRER,
                    regra=I01,
                    motivo="protecao_advogado_fixo",
                    protecao_adv=True,
                )
            )
            continue

        # I02 exclusão técnica (carimbo buscas)
        if ps.eh_exclusao_tecnica:
            if estrutura_incerta or sep.estrutura_incerta_global:
                # ESTRUTURA_INCERTA impede IGNORAR
                out.append(
                    TriagemPagina(
                        pagina=n,
                        acao=ACAO_VARRER_REDUZIDO,
                        regra=I02,
                        motivo="exclusao_tecnica_bloqueada_por_estrutura_incerta",
                        protecao_adv=False,
                    )
                )
            else:
                out.append(
                    TriagemPagina(
                        pagina=n,
                        acao=ACAO_IGNORAR,
                        regra=I02,
                        motivo=ps.motivo_exclusao or "carimbo_usuario_de_buscas",
                        protecao_adv=False,
                    )
                )
            continue

        # I03 sem texto
        if len(texto.strip()) < LIMITE_TEXTO_VAZIO:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_PENDENCIA_VISUAL,
                    regra=I03,
                    motivo="pagina_sem_texto_extraivel",
                    protecao_adv=False,
                )
            )
            continue

        # estrutura incerta: não IGNORAR
        if ps.estrutura_incerta or estrutura_incerta:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_VARRER,
                    regra=I05,
                    motivo="estrutura_incerta_preservar",
                    protecao_adv=False,
                )
            )
            continue

        # I05 movimento/arquivo relevante
        if n in paginas_com_doc or ps.eh_capa or ps.rodape.mov_num is not None:
            # I06 baixa densidade → reduzido
            if _densidade_baixa(ps.corpo) and not ps.eh_capa:
                out.append(
                    TriagemPagina(
                        pagina=n,
                        acao=ACAO_VARRER_REDUZIDO,
                        regra=I06,
                        motivo="baixa_densidade_apos_cobertura",
                        protecao_adv=False,
                    )
                )
            else:
                out.append(
                    TriagemPagina(
                        pagina=n,
                        acao=ACAO_VARRER,
                        regra=I05,
                        motivo="movimento_ou_arquivo_relevante",
                        protecao_adv=False,
                    )
                )
            continue

        # fallback: varrer reduzido; IGNORAR só com justificativa clara
        if _densidade_baixa(texto) and not estrutura_incerta:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_VARRER_REDUZIDO,
                    regra=I06,
                    motivo="pagina_baixa_densidade",
                    protecao_adv=False,
                )
            )
        else:
            out.append(
                TriagemPagina(
                    pagina=n,
                    acao=ACAO_VARRER,
                    regra=I05,
                    motivo="preservar_na_duvida",
                    protecao_adv=False,
                )
            )

    return out


def gravar_triagem_csv(triagem: list[TriagemPagina], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    campos = ["pagina", "acao", "regra", "motivo", "protecao_adv", "png"]
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for t in triagem:
            w.writerow(
                {
                    "pagina": t.pagina,
                    "acao": t.acao,
                    "regra": t.regra,
                    "motivo": t.motivo,
                    "protecao_adv": "1" if t.protecao_adv else "0",
                    "png": t.png,
                }
            )
