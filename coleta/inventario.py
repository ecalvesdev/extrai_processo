"""4.1 Inventário: texto/página, blocos.jsonl, paginas.csv, mapa offset↔página."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from coleta.pdf_io import PaginaExtraida, abrir_pdf, extrair_pagina, sha256_arquivo


@dataclass
class MapaOffsets:
    """Mapa reverso: offset global no texto concatenado → página."""

    # lista de (offset_inicio_global, offset_fim_global, pagina)
    segmentos: list[tuple[int, int, int]] = field(default_factory=list)
    texto_busca: str = ""

    def pagina_de_offset(self, offset: int) -> int | None:
        for ini, fim, pag in self.segmentos:
            if ini <= offset < fim:
                return pag
        return None


@dataclass
class InventarioResultado:
    caminho_pdf: Path
    sha256: str
    total_paginas: int
    paginas: list[PaginaExtraida]
    mapa: MapaOffsets
    # caminhos relativos sob a pasta de trabalho
    arquivos_txt: list[str] = field(default_factory=list)


def inventariar_pdf(caminho_pdf: Path, pasta_trabalho: Path) -> InventarioResultado:
    """Extrai todas as páginas, grava texto/pNNNNNN.txt e monta mapa de busca."""
    caminho_pdf = Path(caminho_pdf)
    pasta_trabalho = Path(pasta_trabalho)
    texto_dir = pasta_trabalho / "texto"
    texto_dir.mkdir(parents=True, exist_ok=True)

    digest = sha256_arquivo(caminho_pdf)
    doc = abrir_pdf(caminho_pdf)
    try:
        total = len(doc)
        paginas: list[PaginaExtraida] = []
        arquivos_txt: list[str] = []
        segmentos: list[tuple[int, int, int]] = []
        partes_busca: list[str] = []
        offset_global = 0

        for i in range(total):
            pag = extrair_pagina(doc, i)
            paginas.append(pag)
            nome = f"p{pag.numero:06d}.txt"
            dest = texto_dir / nome
            dest.write_text(pag.texto, encoding="utf-8")
            arquivos_txt.append(f"texto/{nome}")

            # separador entre páginas no texto auxiliar de busca
            if partes_busca:
                partes_busca.append("\n\n")
                offset_global += 2
            ini = offset_global
            partes_busca.append(pag.texto)
            offset_global += len(pag.texto)
            segmentos.append((ini, offset_global, pag.numero))

        mapa = MapaOffsets(segmentos=segmentos, texto_busca="".join(partes_busca))
        return InventarioResultado(
            caminho_pdf=caminho_pdf,
            sha256=digest,
            total_paginas=total,
            paginas=paginas,
            mapa=mapa,
            arquivos_txt=arquivos_txt,
        )
    finally:
        doc.close()


def gravar_blocos_jsonl(paginas: list[PaginaExtraida], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8") as f:
        for pag in paginas:
            for b in pag.blocos:
                rec = {
                    "pagina": b.pagina,
                    "texto": b.texto,
                    "x0": b.x0,
                    "y0": b.y0,
                    "x1": b.x1,
                    "y1": b.y1,
                    "offset_inicio": b.offset_inicio,
                    "offset_fim": b.offset_fim,
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def gravar_paginas_csv(paginas: list[PaginaExtraida], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "pagina",
                "chars",
                "blocos",
                "largura",
                "altura",
                "falha",
                "arquivo_txt",
            ],
        )
        w.writeheader()
        for p in paginas:
            w.writerow(
                {
                    "pagina": p.numero,
                    "chars": len(p.texto),
                    "blocos": len(p.blocos),
                    "largura": f"{p.largura:.2f}",
                    "altura": f"{p.altura:.2f}",
                    "falha": p.falha or "",
                    "arquivo_txt": f"texto/p{p.numero:06d}.txt",
                }
            )


def inventariar_e_gravar(caminho_pdf: Path, pasta_trabalho: Path) -> InventarioResultado:
    inv = inventariar_pdf(caminho_pdf, pasta_trabalho)
    gravar_blocos_jsonl(inv.paginas, pasta_trabalho / "blocos.jsonl")
    gravar_paginas_csv(inv.paginas, pasta_trabalho / "paginas.csv")
    # visão auxiliar de busca
    (pasta_trabalho / "texto_busca.txt").write_text(
        inv.mapa.texto_busca, encoding="utf-8"
    )
    mapa_path = pasta_trabalho / "mapa_offsets.json"
    mapa_path.write_text(
        json.dumps(
            {
                "segmentos": [
                    {"inicio": a, "fim": b, "pagina": p}
                    for a, b, p in inv.mapa.segmentos
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return inv
