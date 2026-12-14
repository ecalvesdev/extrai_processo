"""Abrir PDF, hash SHA-256, extrair texto/blocos por página (sem OCR/JS)."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional

logger = logging.getLogger(__name__)

try:
    import pymupdf
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # type: ignore


@dataclass
class BlocoTexto:
    pagina: int  # 1-based
    texto: str
    x0: float
    y0: float
    x1: float
    y1: float
    offset_inicio: int  # no texto da página (inclusivo)
    offset_fim: int  # exclusivo


@dataclass
class PaginaExtraida:
    numero: int  # 1-based
    texto: str
    blocos: list[BlocoTexto] = field(default_factory=list)
    largura: float = 0.0
    altura: float = 0.0
    falha: Optional[str] = None


def sha256_arquivo(caminho: Path, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def abrir_pdf(caminho: Path) -> Any:
    """Abre PDF somente leitura. Não executa JS/anexos."""
    # filetype explícito; flags seguras quando disponíveis
    doc = pymupdf.open(caminho)
    try:
        # Desabilitar JS se API existir
        if hasattr(doc, "is_encrypted") and doc.is_encrypted:
            raise ValueError(f"PDF criptografado: {caminho}")
    except Exception:
        raise
    return doc


def extrair_pagina(doc: Any, indice0: int) -> PaginaExtraida:
    """Extrai texto e blocos com coords de uma página (índice 0-based)."""
    n = indice0 + 1
    try:
        page = doc[indice0]
        rect = page.rect
        # dict: blocos com bbox e lines/spans
        d = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)
        partes: list[str] = []
        blocos: list[BlocoTexto] = []
        offset = 0
        for bloco in d.get("blocks", []):
            if bloco.get("type", 0) != 0:
                continue
            linhas_txt: list[str] = []
            for line in bloco.get("lines", []):
                spans = line.get("spans", [])
                linha = "".join(s.get("text", "") for s in spans)
                linhas_txt.append(linha)
            texto_bloco = "\n".join(linhas_txt).rstrip()
            if not texto_bloco:
                continue
            bbox = bloco.get("bbox", (0, 0, 0, 0))
            ini = offset
            # adiciona \n entre blocos no texto agregado
            if partes:
                partes.append("\n")
                offset += 1
                ini = offset
            partes.append(texto_bloco)
            offset += len(texto_bloco)
            blocos.append(
                BlocoTexto(
                    pagina=n,
                    texto=texto_bloco,
                    x0=float(bbox[0]),
                    y0=float(bbox[1]),
                    x1=float(bbox[2]),
                    y1=float(bbox[3]),
                    offset_inicio=ini,
                    offset_fim=offset,
                )
            )
        texto = "".join(partes)
        if not texto.strip():
            # fallback plain
            texto = page.get_text("text") or ""
            if texto and not blocos:
                blocos.append(
                    BlocoTexto(
                        pagina=n,
                        texto=texto,
                        x0=0.0,
                        y0=0.0,
                        x1=float(rect.width),
                        y1=float(rect.height),
                        offset_inicio=0,
                        offset_fim=len(texto),
                    )
                )
        return PaginaExtraida(
            numero=n,
            texto=texto,
            blocos=blocos,
            largura=float(rect.width),
            altura=float(rect.height),
        )
    except Exception as exc:  # noqa: BLE001 — capturar falha técnica por página
        logger.warning("Falha ao extrair página %s: %s", n, exc)
        return PaginaExtraida(numero=n, texto="", falha=str(exc))


def iter_paginas(doc: Any) -> Iterator[PaginaExtraida]:
    for i in range(len(doc)):
        yield extrair_pagina(doc, i)


def render_png(doc: Any, indice0: int, caminho_saida: Path, dpi: int = 90) -> None:
    """Renderiza página em PNG. Só deve ser chamado para PENDENCIA_VISUAL."""
    page = doc[indice0]
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    caminho_saida.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(caminho_saida))


def criar_pdf_sintetico(caminho: Path, paginas_texto: list[str]) -> Path:
    """Utilitário de teste: gera PDF com uma página por string."""
    doc = pymupdf.open()
    for texto in paginas_texto:
        page = doc.new_page(width=595, height=842)
        # insert_text simples; multilinha via textwriter se necessário
        y = 50
        for linha in texto.splitlines() or [""]:
            page.insert_text((50, y), linha[:200], fontsize=10)
            y += 14
            if y > 800:
                break
    caminho.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(caminho))
    doc.close()
    return caminho
