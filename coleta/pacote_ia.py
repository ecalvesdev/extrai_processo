"""Montagem do pacote_ia/ compacto (sem páginas IGNORAR indevidas)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from coleta.constantes import (
    ACAO_IGNORAR,
    ACAO_PENDENCIA_VISUAL,
    ACAO_VARRER,
    ACAO_VARRER_REDUZIDO,
    MAX_CARACTERES_PACOTE_PADRAO,
    STATUS_CANDIDATO,
    VERSAO_REGRAS,
)
from coleta.coletas import ColetasResultado
from coleta.documentos import DocumentosResultado
from coleta.separacao import SeparacaoResultado
from coleta.triagem import TriagemPagina


@dataclass
class PacoteIAResultado:
    manifesto: dict
    chars_usados: int
    bloqueado: bool = False
    motivo_bloqueio: str = ""


def _acao_map(triagem: list[TriagemPagina]) -> dict[int, TriagemPagina]:
    return {t.pagina: t for t in triagem}


def montar_pacote_ia(
    pasta: Path,
    sep: SeparacaoResultado,
    docs: DocumentosResultado,
    triagem: list[TriagemPagina],
    coletas: ColetasResultado,
    sha256: str,
    max_chars: int = MAX_CARACTERES_PACOTE_PADRAO,
    multiplos_bloqueia: bool = True,
) -> PacoteIAResultado:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)

    if sep.multiplos_processos and multiplos_bloqueia:
        manifesto = {
            "versao_regras": VERSAO_REGRAS,
            "sha256": sha256,
            "bloqueado": True,
            "motivo": "MULTIPLOS_PROCESSOS",
            "processos": sep.processos_encontrados,
        }
        (pasta / "manifesto.json").write_text(
            json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return PacoteIAResultado(
            manifesto=manifesto, chars_usados=0, bloqueado=True, motivo_bloqueio="MULTIPLOS_PROCESSOS"
        )

    acoes = _acao_map(triagem)
    chars = 0

    # cronologia.jsonl — pode incluir referência a IGNORAR só como inventário/justificativa
    cron_path = pasta / "cronologia.jsonl"
    with cron_path.open("w", encoding="utf-8") as f:
        for c in docs.cronologia_sem_arquivo:
            rec = dict(c)
            rec["tipo"] = "cronologia_sem_arquivo"
            line = json.dumps(rec, ensure_ascii=False)
            f.write(line + "\n")
            chars += len(line)
        for d in docs.documentos:
            rec = {
                "doc_id": d.doc_id,
                "mov_num": d.mov_num,
                "mov_titulo": d.mov_titulo,
                "arquivo_nome": d.arquivo_nome,
                "pag_inicio": d.pag_inicio,
                "pag_fim": d.pag_fim,
                "tem_arquivo": d.tem_arquivo,
            }
            line = json.dumps(rec, ensure_ascii=False)
            f.write(line + "\n")
            chars += len(line)

    # evidencias por família (só páginas não IGNORAR)
    familias = {
        "evidencias_valores.jsonl": ("valores.csv", "percentuais.csv", "excecoes_valores.csv"),
        "evidencias_datas.jsonl": ("datas_eventos.csv",),
        "evidencias_advogados.jsonl": ("advogados.csv", "assinaturas.csv"),
        "evidencias_movimentos.jsonl": ("linha_do_tempo.csv", "vinculos.csv"),
        "evidencias_diversos.jsonl": (
            "acordos.csv",
            "pagamentos.csv",
            "honorarios.csv",
            "substabelecimentos.csv",
            "bloqueios_depositos.csv",
            "boletos.csv",
            "intimacoes.csv",
            "matriculas.csv",
        ),
    }

    for out_name, fontes in familias.items():
        with (pasta / out_name).open("w", encoding="utf-8") as f:
            for fonte in fontes:
                rows = coletas.por_arquivo.get(fonte, [])
                for r in rows:
                    if r.get("status") != STATUS_CANDIDATO:
                        continue
                    pag = int(r.get("pagina") or 0)
                    if pag and acoes.get(pag) and acoes[pag].acao == ACAO_IGNORAR:
                        continue
                    if chars >= max_chars:
                        break
                    line = json.dumps(r, ensure_ascii=False)
                    f.write(line + "\n")
                    chars += len(line)

    # revisao_visual.jsonl
    with (pasta / "revisao_visual.jsonl").open("w", encoding="utf-8") as f:
        for t in triagem:
            if t.acao == ACAO_PENDENCIA_VISUAL:
                rec = {
                    "pagina": t.pagina,
                    "acao": t.acao,
                    "motivo": t.motivo,
                    "png": t.png,
                }
                line = json.dumps(rec, ensure_ascii=False)
                f.write(line + "\n")
                chars += len(line)

    # recuperar.csv — páginas IGNORAR com justificativa (inventário, não conteúdo)
    with (pasta / "recuperar.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["pagina", "acao", "regra", "motivo"])
        w.writeheader()
        for t in triagem:
            if t.acao == ACAO_IGNORAR:
                w.writerow(
                    {
                        "pagina": t.pagina,
                        "acao": t.acao,
                        "regra": t.regra,
                        "motivo": t.motivo,
                    }
                )

    # justificativas de IGNORAR no manifesto (sem texto da página)
    ignoradas = [
        {"pagina": t.pagina, "regra": t.regra, "motivo": t.motivo}
        for t in triagem
        if t.acao == ACAO_IGNORAR
    ]

    manifesto = {
        "versao_regras": VERSAO_REGRAS,
        "sha256": sha256,
        "cnj": sep.cnj,
        "cnj_origem": sep.cnj_origem,
        "max_caracteres": max_chars,
        "caracteres_usados": chars,
        "paginas_varrer": sum(1 for t in triagem if t.acao == ACAO_VARRER),
        "paginas_varrer_reduzido": sum(
            1 for t in triagem if t.acao == ACAO_VARRER_REDUZIDO
        ),
        "paginas_ignorar": len(ignoradas),
        "paginas_pendencia_visual": sum(
            1 for t in triagem if t.acao == ACAO_PENDENCIA_VISUAL
        ),
        "ignoradas_justificativas": ignoradas,
        "bloqueado": False,
    }
    (pasta / "manifesto.json").write_text(
        json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return PacoteIAResultado(manifesto=manifesto, chars_usados=chars)
