"""4.3 Documentos/movimentos: tripla mov+arquivo; documentos.csv; cronologia."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from coleta.separacao import PaginaSeparada, SeparacaoResultado


@dataclass
class Documento:
    doc_id: str
    mov_num: Optional[int]
    mov_titulo: Optional[str]
    arquivo_num: Optional[int]
    arquivo_nome: Optional[str]
    pag_inicio: int
    pag_fim: int
    paginas: list[int] = field(default_factory=list)
    tem_arquivo: bool = False
    processo: Optional[str] = None


@dataclass
class DocumentosResultado:
    documentos: list[Documento]
    cronologia_sem_arquivo: list[dict]


def agrupar_documentos(sep: SeparacaoResultado) -> DocumentosResultado:
    """Agrupa páginas pela tripla (processo, mov, arquivo) quando existir."""
    docs: list[Documento] = []
    cronologia: list[dict] = []
    atual: Optional[Documento] = None
    seq = 0

    for p in sep.paginas:
        if p.eh_exclusao_tecnica:
            continue
        r = p.rodape
        tem_mov = r.mov_num is not None
        tem_arq = r.arquivo_num is not None and bool(r.arquivo_nome)

        if tem_mov and not tem_arq:
            # cronologia sem arquivo
            cronologia.append(
                {
                    "pagina": p.numero,
                    "mov_num": r.mov_num,
                    "mov_titulo": r.mov_titulo or "",
                    "processo": r.processo or "",
                    "tipo": "cronologia_sem_arquivo",
                }
            )

        if not tem_mov and not p.eh_capa:
            # página sem metadado de movimento — anexar ao doc atual se houver
            if atual is not None:
                atual.paginas.append(p.numero)
                atual.pag_fim = p.numero
            continue

        if p.eh_capa and not tem_mov:
            seq += 1
            atual = Documento(
                doc_id=f"DOC{seq:04d}",
                mov_num=None,
                mov_titulo="CAPA",
                arquivo_num=None,
                arquivo_nome=None,
                pag_inicio=p.numero,
                pag_fim=p.numero,
                paginas=[p.numero],
                tem_arquivo=False,
                processo=r.processo,
            )
            docs.append(atual)
            continue

        if atual is not None:
            # Mesmo documento se mesma mov+arquivo (pag_doc varia)
            mesma = (
                atual.processo == r.processo
                and atual.mov_num == r.mov_num
                and atual.arquivo_num == r.arquivo_num
                and atual.arquivo_nome == r.arquivo_nome
            )
        else:
            mesma = False

        if atual is None or not mesma:
            seq += 1
            atual = Documento(
                doc_id=f"DOC{seq:04d}",
                mov_num=r.mov_num,
                mov_titulo=r.mov_titulo,
                arquivo_num=r.arquivo_num,
                arquivo_nome=r.arquivo_nome,
                pag_inicio=p.numero,
                pag_fim=p.numero,
                paginas=[p.numero],
                tem_arquivo=tem_arq,
                processo=r.processo,
            )
            docs.append(atual)
        else:
            atual.paginas.append(p.numero)
            atual.pag_fim = p.numero
            if tem_arq:
                atual.tem_arquivo = True

    return DocumentosResultado(documentos=docs, cronologia_sem_arquivo=cronologia)


def gravar_documentos_csv(docs: list[Documento], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    campos = [
        "doc_id",
        "mov_num",
        "mov_titulo",
        "arquivo_num",
        "arquivo_nome",
        "pag_inicio",
        "pag_fim",
        "paginas",
        "tem_arquivo",
        "processo",
    ]
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for d in docs:
            w.writerow(
                {
                    "doc_id": d.doc_id,
                    "mov_num": d.mov_num if d.mov_num is not None else "",
                    "mov_titulo": d.mov_titulo or "",
                    "arquivo_num": d.arquivo_num if d.arquivo_num is not None else "",
                    "arquivo_nome": d.arquivo_nome or "",
                    "pag_inicio": d.pag_inicio,
                    "pag_fim": d.pag_fim,
                    "paginas": ";".join(str(x) for x in d.paginas),
                    "tem_arquivo": "1" if d.tem_arquivo else "0",
                    "processo": d.processo or "",
                }
            )


def gravar_cronologia_csv(cronologia: list[dict], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    campos = ["pagina", "mov_num", "mov_titulo", "processo", "tipo"]
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for c in cronologia:
            w.writerow(c)
