"""Lógica do painel sem interface: configuração, log, relatório e PDFs locais.

Separado de `painel_app.py` para ser testado sem abrir janela.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

import preprocessar
from projudi.util import cnj_valido, digitos_numero, mesmo_processo

logger = logging.getLogger(__name__)

MAX_SERVENTIAS_RECENTES = 8

# Situações de um item na fila
PENDENTE = "pendente"
RODANDO = "rodando"
OK = "ok"
SEM_ACESSO = "sem_acesso"
ERRO = "erro"
PULADO = "pulado"

ROTULOS = {
    PENDENTE: "Na fila",
    RODANDO: "Em andamento",
    OK: "Concluído",
    SEM_ACESSO: "Sem acesso",
    ERRO: "Falha",
    PULADO: "Já concluído",
}


# ---------------------------------------------------------------------------
# Configuração e log
# ---------------------------------------------------------------------------
def pasta_config() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "ExtraiProcesso"


def carregar_config() -> dict[str, Any]:
    """Lê a configuração descartando o que tiver tipo inesperado."""
    try:
        bruto = json.loads((pasta_config() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(bruto, dict):
        return {}
    tipos: dict[str, type] = {
        "pasta_saida": str,
        "pasta_bruta": str,
        "serventia": str,
        "serventias_recentes": list,
        "pedir_acesso": bool,
        "pular_concluidos": bool,
    }
    cfg = {k: v for k, v in bruto.items() if k not in tipos or isinstance(v, tipos[k])}
    if "serventias_recentes" in cfg:
        cfg["serventias_recentes"] = [s for s in cfg["serventias_recentes"] if isinstance(s, str)]
    return cfg


def salvar_config(cfg: dict[str, Any]) -> bool:
    """Grava de uma vez só: uma queda no meio não corrompe a configuração."""
    destino = pasta_config() / "config.json"
    parcial = destino.with_suffix(".parcial")
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        parcial.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(parcial, destino)
        return True
    except OSError:
        logger.warning("Não foi possível salvar a configuração", exc_info=True)
        return False


def lembrar_serventia(cfg: dict[str, Any], nome: str) -> None:
    """Põe a serventia no topo das recentes."""
    nome = nome.strip()
    if not nome:
        return
    recentes = [s for s in cfg.get("serventias_recentes", []) if s.casefold() != nome.casefold()]
    cfg["serventias_recentes"] = [nome, *recentes][:MAX_SERVENTIAS_RECENTES]


def configurar_log() -> Path | None:
    """Log técnico em arquivo (o .exe não tem console). Retorna o caminho."""
    caminho = pasta_config() / "logs" / "extrai_processo.log"
    raiz = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in raiz.handlers):
        return caminho
    try:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            caminho, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError:
        return None
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    raiz.addHandler(handler)
    raiz.setLevel(logging.INFO)
    logging.getLogger("projudi").setLevel(logging.DEBUG)
    return caminho


# ---------------------------------------------------------------------------
# Números e resultados existentes
# ---------------------------------------------------------------------------
def avaliar_numeros(numeros: list[str]) -> tuple[list[str], list[str]]:
    """Separa (incompletos, com dígito verificador errado).

    A forma curta (sequencial + dígito, 8 ou 9 algarismos) é aceita no Projudi.
    """
    incompletos = [n for n in numeros if len(digitos_numero(n)) not in (8, 9, 20)]
    invalidos = [n for n in numeros if len(digitos_numero(n)) == 20 and not cnj_valido(n)]
    return incompletos, invalidos


def pdf_leitura_da_pasta(pasta: Path) -> Path | None:
    try:
        return next(iter(sorted(pasta.glob("*_Para_Leitura.pdf"))), None)
    except OSError:
        return None


def resultado_existente(pasta_saida: Path, numero: str) -> Path | None:
    """PDF para leitura já gerado para este número, se houver."""
    try:
        pastas = [p for p in pasta_saida.iterdir() if p.is_dir()]
    except OSError:
        return None
    for p in pastas:
        if mesmo_processo(p.name, numero):
            achado = pdf_leitura_da_pasta(p)
            if achado:
                return achado
    return None


# ---------------------------------------------------------------------------
# Relatório do lote
# ---------------------------------------------------------------------------
def _celula(valor: Any) -> str:
    """Texto seguro para planilha: não deixa o Excel tratar como fórmula."""
    texto = "" if valor is None else " ".join(str(valor).split())
    return f"'{texto}" if texto[:1] in ("=", "+", "-", "@") else texto


def gravar_relatorio_lote(itens: list[dict[str, Any]], pasta_saida: Path) -> Path:
    """Uma linha por item da fila, inclusive falhas e o que não foi processado.

    Ponto e vírgula + BOM: abre direto no Excel em português.
    """
    pasta_saida.mkdir(parents=True, exist_ok=True)
    destino = pasta_saida / f"relatorio_lote_{time.strftime('%Y%m%d-%H%M%S')}.csv"
    with destino.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(
            ["Processo", "Situação", "Páginas no original", "Páginas para leitura",
             "Validação", "Detalhe", "Pasta"]
        )
        for it in itens:
            r = it.get("resumo") or {}
            w.writerow(
                [_celula(v) for v in (
                    it.get("rotulo"),
                    "Não processado"
                    if it.get("situacao") == PENDENTE
                    else ROTULOS.get(it.get("situacao", ""), it.get("situacao")),
                    r.get("paginas"),
                    r.get("paginas_reduzido"),
                    r.get("validacao"),
                    it.get("detalhe"),
                    r.get("pasta"),
                )]
            )
    return destino


# ---------------------------------------------------------------------------
# PDFs locais
# ---------------------------------------------------------------------------
def processar_locais(
    pdfs: list[Path],
    pasta_saida: Path,
    *,
    cancelar: Callable[[], bool],
    pausado: Callable[[], bool],
    on_evento: Callable[[str, Any], None],
    preprocessar_fn: Callable[[Path, Path], dict[str, Any]] = preprocessar.processar_pdf,
) -> None:
    """Processa PDFs do computador. Uma falha não interrompe os demais."""
    feitos: dict[str, str] = {}
    try:
        for i, pdf in enumerate(pdfs):
            while pausado() and not cancelar():
                time.sleep(0.2)
            if cancelar():
                on_evento("log", "Parado pelo usuário.")
                break
            chave = str(pdf)
            on_evento("inicio_processo", {"indice": i, "total": len(pdfs), "numero": chave})
            try:
                numeros = preprocessar.numeros_no_inicio_do_pdf(pdf, max_paginas=1)
                anterior = feitos.get(numeros[0]) if numeros else None
                if anterior:
                    raise ValueError(
                        f"É do mesmo processo de {anterior}, já feito neste lote. "
                        "Não processei para não sobrescrever o resultado."
                    )
                resumo = preprocessar_fn(pdf, pasta_saida)
                if numeros:
                    feitos[numeros[0]] = pdf.name
                on_evento("sucesso", {"numero": chave, "resumo": resumo, "pdf": chave})
            except Exception as exc:  # noqa: BLE001
                logger.error("Falha em %s:\n%s", pdf.name, traceback.format_exc())
                on_evento("log", f"ERRO em {pdf.name}: {exc}")
                on_evento("erro", {"numero": chave, "mensagem": str(exc)})
    finally:
        on_evento("fim", None)
