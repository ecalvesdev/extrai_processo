"""Coletas C01–C14 + complementos: evidências literais com offsets."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from coleta.carimbo import intervalo_coincide_carimbo, mascarar_carimbos_usuario
from coleta.constantes import (
    ADVOGADOS_FIXOS,
    STATUS_CANDIDATO,
    STATUS_NAO_LOCALIZADO,
)
from coleta.separacao import PaginaSeparada, SeparacaoResultado, normalizar
from coleta.triagem import TriagemPagina

RE_VALOR_RS = re.compile(
    r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}|\b\d{1,3}(?:\.\d{3})*,\d{2}\b"
)
RE_PERCENT = re.compile(r"\d{1,3}(?:[.,]\d+)?\s*%")
RE_DATA = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
RE_OAB = re.compile(r"\bOAB(?:/[A-Z]{2})?\s*[nNº°.]?\s*([\d.]+)", re.IGNORECASE)
RE_MATRICULA = re.compile(
    r"[Mm]atr[ií]cula\s*(?:n[ºo°.]?)?\s*[:.]?\s*([\d./\-]+)", re.IGNORECASE
)

# Offsets de evidência: sempre relativos ao texto_completo da página.
# Buscas temáticas/ADV usam texto com carimbo Usuário/Data mascarado.


@dataclass
class Evidencia:
    campo: str
    texto: str
    pagina: int
    offset_inicio: int
    offset_fim: int
    origem: str
    status: str = STATUS_CANDIDATO
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            "campo": self.campo,
            "texto": self.texto,
            "pagina": self.pagina,
            "offset_inicio": self.offset_inicio,
            "offset_fim": self.offset_fim,
            "origem": self.origem,
            "status": self.status,
        }
        d.update(self.extra)
        return d


def _find_all(
    pattern: re.Pattern[str],
    texto: str,
    pagina: int,
    campo: str,
    origem: str,
) -> list[Evidencia]:
    """Busca no texto sem carimbo; offsets e trecho literais no texto completo."""
    out: list[Evidencia] = []
    busca = mascarar_carimbos_usuario(texto)
    for m in pattern.finditer(busca):
        if intervalo_coincide_carimbo(m.start(), m.end(), texto):
            continue
        out.append(
            Evidencia(
                campo=campo,
                texto=texto[m.start() : m.end()],
                pagina=pagina,
                offset_inicio=m.start(),
                offset_fim=m.end(),
                origem=origem,
            )
        )
    return out


def _nao_localizado(campo: str) -> Evidencia:
    return Evidencia(
        campo=campo,
        texto="",
        pagina=0,
        offset_inicio=0,
        offset_fim=0,
        origem="coleta",
        status=STATUS_NAO_LOCALIZADO,
    )


def _paginas_uteis(
    sep: SeparacaoResultado, triagem: list[TriagemPagina]
) -> list[PaginaSeparada]:
    ignorar = {t.pagina for t in triagem if t.acao == "IGNORAR"}
    return [p for p in sep.paginas if p.numero not in ignorar]


@dataclass
class ColetasResultado:
    por_arquivo: dict[str, list[dict]] = field(default_factory=dict)
    cobertura_campos: list[dict] = field(default_factory=list)
    resumo_advogados: list[dict] = field(default_factory=list)


def coletar_tudo(
    sep: SeparacaoResultado,
    triagem: list[TriagemPagina],
) -> ColetasResultado:
    pags = _paginas_uteis(sep, triagem)
    res = ColetasResultado()

    # C01 identificação
    ident: list[dict] = []
    if sep.cnj and not str(sep.cnj).startswith("SEM_CNJ"):
        # localizar ocorrência
        found = False
        for p in pags:
            idx = p.texto_completo.find(sep.cnj)
            if idx >= 0:
                ident.append(
                    Evidencia(
                        "cnj",
                        sep.cnj,
                        p.numero,
                        idx,
                        idx + len(sep.cnj),
                        "capa_ou_cabecalho",
                    ).to_dict()
                )
                found = True
                break
        if not found:
            ident.append(
                Evidencia(
                    "cnj",
                    sep.cnj,
                    0,
                    0,
                    0,
                    sep.cnj_origem,
                    STATUS_CANDIDATO,
                ).to_dict()
            )
    else:
        ident.append(_nao_localizado("cnj").to_dict())
        if sep.cnj:
            ident.append(
                {
                    "campo": "identificador",
                    "texto": sep.cnj,
                    "pagina": 0,
                    "offset_inicio": 0,
                    "offset_fim": 0,
                    "origem": "SEM_CNJ",
                    "status": STATUS_CANDIDATO,
                }
            )
    res.por_arquivo["identificacao.csv"] = ident

    # C02 valores / C03 percentuais / C04 datas
    valores: list[dict] = []
    percents: list[dict] = []
    datas: list[dict] = []
    for p in pags:
        valores.extend(
            e.to_dict()
            for e in _find_all(RE_VALOR_RS, p.texto_completo, p.numero, "valor", "corpo_ou_rodape")
        )
        percents.extend(
            e.to_dict()
            for e in _find_all(RE_PERCENT, p.texto_completo, p.numero, "percentual", "corpo_ou_rodape")
        )
        datas.extend(
            e.to_dict()
            for e in _find_all(RE_DATA, p.texto_completo, p.numero, "data", "corpo_ou_rodape")
        )
    if not valores:
        valores = [_nao_localizado("valor").to_dict()]
    if not percents:
        percents = [_nao_localizado("percentual").to_dict()]
    if not datas:
        datas = [_nao_localizado("data").to_dict()]
    res.por_arquivo["valores.csv"] = valores
    res.por_arquivo["percentuais.csv"] = percents
    res.por_arquivo["datas_eventos.csv"] = datas

    # C05 acordos / C06 pagamentos / C07 honorarios — por palavra-chave + contexto
    def _por_keyword(keywords: tuple[str, ...], campo: str) -> list[dict]:
        out: list[dict] = []
        for p in pags:
            completo = p.texto_completo
            n = normalizar(mascarar_carimbos_usuario(completo))
            for kw in keywords:
                pos = 0
                while True:
                    i = n.find(kw, pos)
                    if i < 0:
                        break
                    ini = max(0, i - 20)
                    fim = min(len(completo), i + len(kw) + 40)
                    if intervalo_coincide_carimbo(i, i + len(kw), completo):
                        pos = i + len(kw)
                        continue
                    trecho = completo[ini:fim]
                    out.append(
                        Evidencia(
                            campo,
                            trecho.strip().replace("\n", " ")[:120],
                            p.numero,
                            ini,
                            fim,
                            f"keyword:{kw}",
                        ).to_dict()
                    )
                    pos = i + len(kw)
        return out or [_nao_localizado(campo).to_dict()]

    res.por_arquivo["acordos.csv"] = _por_keyword(("acordo", "transacao", "transa"), "acordo")
    res.por_arquivo["pagamentos.csv"] = _por_keyword(
        ("pagamento", "pago", "quitacao", "quita"), "pagamento"
    )
    res.por_arquivo["honorarios.csv"] = _por_keyword(
        ("honorario", "honorarios", "sucumb"), "honorario"
    )

    # C08 advogados + resumo 4 linhas + assinaturas
    # Offsets relativos ao texto_completo; intervalo no carimbo Usuário/Data → descartado.
    adv_rows: list[dict] = []
    assinaturas: list[dict] = []
    for adv in ADVOGADOS_FIXOS:
        achou = False
        for p in pags:
            completo = p.texto_completo
            # Preferência: corpo sem rodapé; fallback texto completo — ambos sem carimbo
            base = p.corpo if (p.corpo is not None and p.corpo.strip()) else completo
            busca = mascarar_carimbos_usuario(base)
            ntxt = normalizar(busca)
            nome_n = normalizar(adv.nome)
            offs: list[int] = []
            pos_nome = ntxt.find(nome_n)
            if pos_nome < 0:
                for parte in nome_n.split():
                    if len(parte) > 4 and parte in ntxt:
                        pos_nome = ntxt.find(parte)
                        break
            pos_oab = busca.find(adv.oab)
            if pos_oab >= 0:
                offs.append(pos_oab)
            if pos_nome >= 0:
                offs.append(pos_nome)
            for off_local in offs:
                # Mapear offset do `base` → texto_completo (corpo é prefixo quando rodapé cortado)
                if base is completo or completo.startswith(base):
                    off = off_local
                else:
                    trecho_ref = base[off_local : off_local + 20]
                    off = completo.find(trecho_ref)
                    if off < 0:
                        off = off_local
                match_fim = min(len(completo), off + max(len(adv.oab), 8))
                if intervalo_coincide_carimbo(off, match_fim, completo):
                    continue
                fim = min(len(completo), off + 80)
                if intervalo_coincide_carimbo(off, fim, completo):
                    # encolher trecho até sair do carimbo se overlap só no fim
                    fim = match_fim
                    if intervalo_coincide_carimbo(off, fim, completo):
                        continue
                trecho = completo[off:fim]
                adv_rows.append(
                    Evidencia(
                        "advogado",
                        trecho.replace("\n", " "),
                        p.numero,
                        off,
                        fim,
                        "menção",
                        extra={"codigo": adv.codigo, "nome": adv.nome, "oab": adv.oab},
                    ).to_dict()
                )
                achou = True
                break
            if achou:
                break
        if not achou:
            e = _nao_localizado("advogado").to_dict()
            e["codigo"] = adv.codigo
            e["nome"] = adv.nome
            e["oab"] = adv.oab
            adv_rows.append(e)

        res.resumo_advogados.append(
            {
                "codigo": adv.codigo,
                "nome": adv.nome,
                "oab": adv.oab,
                "mencoes": sum(
                    1
                    for r in adv_rows
                    if r.get("codigo") == adv.codigo
                    and r.get("status") == STATUS_CANDIDATO
                ),
            }
        )

    for p in pags:
        completo = p.texto_completo
        busca = mascarar_carimbos_usuario(completo)
        for m in re.finditer(r"Assinado por\s+(.+?)(?:\n|$)", busca, re.IGNORECASE):
            if intervalo_coincide_carimbo(m.start(), m.end(), completo):
                continue
            assinaturas.append(
                Evidencia(
                    "assinatura",
                    completo[m.start() : m.end()].strip(),
                    p.numero,
                    m.start(),
                    m.end(),
                    "fora_carimbo",
                ).to_dict()
            )
    if not assinaturas:
        assinaturas = [_nao_localizado("assinatura").to_dict()]
    res.por_arquivo["advogados.csv"] = adv_rows
    res.por_arquivo["assinaturas.csv"] = assinaturas
    res.por_arquivo["advogados_resumo.csv"] = res.resumo_advogados

    # C09 substabelecimentos
    res.por_arquivo["substabelecimentos.csv"] = _por_keyword(
        ("substabelec", "substabel"), "substabelecimento"
    )
    # C10 bloqueios/depósitos
    res.por_arquivo["bloqueios_depositos.csv"] = _por_keyword(
        ("bloqueio", "bloque", "deposito", "deposit", "sisbajud", "penhora", "alvara", "alvará"),
        "bloqueio_deposito",
    )
    # C11 atualizações/cálculos
    res.por_arquivo["atualizacoes_calculos.csv"] = _por_keyword(
        ("atualizacao", "atualização", "calculo", "cálculo", "memoria de calculo"),
        "atualizacao_calculo",
    )
    # C12 boletos
    res.por_arquivo["boletos.csv"] = _por_keyword(("boleto", "linha digitavel", "linha digitável"), "boleto")
    # C13 intimações
    res.por_arquivo["intimacoes.csv"] = _por_keyword(("intimacao", "intimação", "intimar"), "intimacao")

    # C14 linha do tempo (movimentos)
    linha: list[dict] = []
    for p in pags:
        r = p.rodape
        if r.mov_num is not None:
            linha.append(
                {
                    "campo": "movimento",
                    "texto": f"Movimentacao {r.mov_num}: {r.mov_titulo or ''}",
                    "pagina": p.numero,
                    "offset_inicio": max(0, p.rodape.inicio_rodape),
                    "offset_fim": max(0, p.rodape.inicio_rodape)
                    + len(p.rodape.texto_rodape[:80]),
                    "origem": "rodape",
                    "status": STATUS_CANDIDATO,
                    "mov_num": r.mov_num,
                    "mov_titulo": r.mov_titulo or "",
                    "arquivo": r.arquivo_nome or "",
                }
            )
    if not linha:
        linha = [_nao_localizado("movimento").to_dict()]
    res.por_arquivo["linha_do_tempo.csv"] = linha

    # complementos
    mats: list[dict] = []
    for p in pags:
        mats.extend(
            e.to_dict()
            for e in _find_all(RE_MATRICULA, p.texto_completo, p.numero, "matricula", "corpo")
        )
    res.por_arquivo["matriculas.csv"] = mats or [_nao_localizado("matricula").to_dict()]

    fases = _por_keyword(("fase", "conhecimento", "execucao", "execução", "cumprimento"), "fase_candidata")
    res.por_arquivo["fases_candidatas.csv"] = fases

    # divergências candidatas: múltiplos CNJs / valores distintos simples
    divs: list[dict] = []
    if sep.multiplos_processos:
        divs.append(
            {
                "campo": "divergencia",
                "texto": "MULTIPLOS_PROCESSOS:" + ",".join(sep.processos_encontrados),
                "pagina": 0,
                "offset_inicio": 0,
                "offset_fim": 0,
                "origem": "separacao",
                "status": STATUS_CANDIDATO,
            }
        )
    res.por_arquivo["divergencias_candidatas.csv"] = divs or [
        _nao_localizado("divergencia").to_dict()
    ]

    # vínculos mov↔arquivo
    vins: list[dict] = []
    for p in pags:
        r = p.rodape
        if r.mov_num is not None and r.arquivo_num is not None:
            vins.append(
                {
                    "campo": "vinculo_mov_arquivo",
                    "texto": f"mov={r.mov_num};arq={r.arquivo_num}:{r.arquivo_nome}",
                    "pagina": p.numero,
                    "offset_inicio": 0,
                    "offset_fim": 0,
                    "origem": "rodape",
                    "status": STATUS_CANDIDATO,
                }
            )
    res.por_arquivo["vinculos.csv"] = vins or [_nao_localizado("vinculo_mov_arquivo").to_dict()]

    # exceções de valores (contexto honorários/acordo perto de valor)
    excecoes: list[dict] = []
    for p in pags:
        n = normalizar(p.texto_completo)
        if any(k in n for k in ("honor", "acordo", "sucumb")):
            for e in _find_all(RE_VALOR_RS, p.texto_completo, p.numero, "excecao_valor", "contexto"):
                excecoes.append(e.to_dict())
    res.por_arquivo["excecoes_valores.csv"] = excecoes or [
        _nao_localizado("excecao_valor").to_dict()
    ]

    # cobertura_campos
    cob: list[dict] = []
    for nome, rows in res.por_arquivo.items():
        localizados = sum(
            1 for r in rows if r.get("status") == STATUS_CANDIDATO and r.get("texto")
        )
        nao_loc = sum(1 for r in rows if r.get("status") == STATUS_NAO_LOCALIZADO)
        cob.append(
            {
                "arquivo": nome,
                "registros": len(rows),
                "candidatos": localizados,
                "nao_localizados": nao_loc,
            }
        )
    res.cobertura_campos = cob
    res.por_arquivo["cobertura_campos.csv"] = cob

    return res


def _campos_comuns() -> list[str]:
    return [
        "campo",
        "texto",
        "pagina",
        "offset_inicio",
        "offset_fim",
        "origem",
        "status",
    ]


def gravar_coletas_csv(coletas: ColetasResultado, pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    for nome, rows in coletas.por_arquivo.items():
        path = pasta / nome
        if not rows:
            path.write_text("", encoding="utf-8")
            continue
        # união de chaves
        keys: list[str] = []
        seen: set[str] = set()
        for r in rows:
            for k in r.keys():
                if k not in seen:
                    seen.add(k)
                    keys.append(k)
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
