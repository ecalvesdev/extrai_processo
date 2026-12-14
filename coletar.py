#!/usr/bin/env python3
"""CLI — Coleta Projudi/TJGO (Etapa 1): inventário, triagem e pacote local."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Optional

# stdout UTF-8 no Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

# python -I não inclui o diretório do script em sys.path
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from coleta.constantes import DPI_PADRAO, MAX_CARACTERES_PACOTE_PADRAO, VERSAO_REGRAS
from coleta.pipeline import ResultadoPDF, processar_pdf
from coleta.saida import marcar_piloto_ok, piloto_valido_para_lote

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(message)s",
)
logger = logging.getLogger("coletar")


def _listar_pdfs(entrada: Path) -> list[Path]:
    entrada = Path(entrada)
    if entrada.is_file():
        if entrada.suffix.lower() != ".pdf":
            raise SystemExit(f"Entrada nao e PDF: {entrada}")
        return [entrada]
    if entrada.is_dir():
        pdfs = sorted(entrada.rglob("*.pdf"))
        if not pdfs:
            raise SystemExit(f"Nenhum PDF em {entrada}")
        return pdfs
    raise SystemExit(f"Entrada inexistente: {entrada}")


def _escolher_piloto(
    pdfs: list[Path], pdf_piloto: Optional[Path], seed: Optional[int]
) -> Path:
    if pdf_piloto is not None:
        p = Path(pdf_piloto)
        if not p.is_file():
            raise SystemExit(f"--pdf-piloto inexistente: {p}")
        return p
    if seed is not None:
        import random

        rng = random.Random(seed)
        return rng.choice(list(pdfs))
    return pdfs[0]


def _relatorio_manual(saida: Path, resultados: list[ResultadoPDF]) -> None:
    linhas = [
        "# Relatorio manual da coleta",
        "",
        f"Versao regras: {VERSAO_REGRAS}",
        "",
    ]
    for r in resultados:
        linhas.append(
            f"- pdf_sha={r.sha256[:16] if r.sha256 else '?'}… cnj={r.cnj} "
            f"aprovado={r.aprovado} msg={r.mensagem} pasta={r.pasta}"
        )
    (saida / "relatorio_manual.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")


def run_piloto(
    pdfs: list[Path],
    saida: Path,
    args: argparse.Namespace,
) -> tuple[bool, list[ResultadoPDF]]:
    piloto = _escolher_piloto(pdfs, args.pdf_piloto, args.seed)
    logger.info("Modo piloto: %s", piloto)
    r = processar_pdf(
        piloto,
        saida,
        seed=args.seed,
        dpi=args.dpi,
        max_caracteres_pacote=args.max_caracteres_pacote,
        gerar_xlsx=args.xlsx,
        retomar=args.retomar,
        modo="piloto",
    )
    resultados = [r]
    if args.relatorio_manual:
        _relatorio_manual(saida, resultados)
    if r.aprovado and r.sucesso:
        marcar_piloto_ok(saida, args.seed)
        logger.info("Piloto OK → %s", r.pasta)
        return True, resultados
    logger.error("Piloto FALHOU: %s", r.mensagem)
    return False, resultados


def run_lote(
    pdfs: list[Path],
    saida: Path,
    args: argparse.Namespace,
    *,
    pular_piloto_pdf: Optional[Path] = None,
) -> list[ResultadoPDF]:
    if not piloto_valido_para_lote(saida, args.seed):
        logger.info("Lote sem piloto valido — executando piloto antes")
        ok, _ = run_piloto(pdfs, saida, args)
        if not ok:
            raise SystemExit("Lote abortado: piloto nao aprovado")

    resultados: list[ResultadoPDF] = []
    for pdf in pdfs:
        if pular_piloto_pdf and pdf.resolve() == pular_piloto_pdf.resolve():
            continue
        logger.info("Processando: %s", pdf.name)
        r = processar_pdf(
            pdf,
            saida,
            seed=args.seed,
            dpi=args.dpi,
            max_caracteres_pacote=args.max_caracteres_pacote,
            gerar_xlsx=args.xlsx,
            retomar=args.retomar,
            modo="lote",
        )
        resultados.append(r)
        if not r.aprovado:
            logger.error("Falha em %s: %s — lote interrompido", pdf.name, r.mensagem)
            break
    if args.relatorio_manual:
        _relatorio_manual(saida, resultados)
    return resultados


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="coletar.py",
        description=(
            "Coleta deterministica Projudi/TJGO (Etapa 1): inventario, "
            "separacao, triagem, evidencias literais e pacote_ia."
        ),
    )
    p.add_argument("--entrada", required=True, help="Arquivo PDF ou pasta")
    p.add_argument("--saida", required=True, help="Pasta de saida da coleta")
    p.add_argument(
        "--modo",
        choices=("piloto", "lote"),
        default=None,
        help="piloto | lote; omitido = piloto e, se OK, lote",
    )
    p.add_argument("--pdf-piloto", type=Path, default=None, help="PDF forçado no piloto")
    p.add_argument(
        "--relatorio-manual",
        action="store_true",
        help="Gera relatorio_manual.md na saida",
    )
    p.add_argument(
        "--xlsx",
        action="store_true",
        help="Exporta coleta.xlsx se openpyxl estiver instalado",
    )
    p.add_argument(
        "--retomar",
        action="store_true",
        help="Pula PDFs ja aprovados com mesma versao de regras",
    )
    p.add_argument("--seed", type=int, default=None, help="Seed deterministico")
    p.add_argument(
        "--max-caracteres-pacote",
        type=int,
        default=MAX_CARACTERES_PACOTE_PADRAO,
        help=f"Limite de chars do pacote_ia (default {MAX_CARACTERES_PACOTE_PADRAO})",
    )
    p.add_argument(
        "--dpi",
        type=int,
        default=DPI_PADRAO,
        help=f"DPI dos PNG de PENDENCIA_VISUAL (default {DPI_PADRAO})",
    )
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    entrada = Path(args.entrada)
    saida = Path(args.saida)
    pdfs = _listar_pdfs(entrada)

    if args.modo == "piloto":
        ok, _ = run_piloto(pdfs, saida, args)
        return 0 if ok else 1

    if args.modo == "lote":
        resultados = run_lote(pdfs, saida, args)
        return 0 if resultados and all(r.aprovado for r in resultados) else 1

    # Sem --modo: piloto → se OK, lote
    ok, res_piloto = run_piloto(pdfs, saida, args)
    if not ok:
        return 1
    # lote (com --retomar, o PDF do piloto já aprovado é pulado)
    resultados = run_lote(pdfs, saida, args)
    ok_lote = all(r.aprovado for r in resultados) if resultados else True
    # se só havia 1 PDF, lote pode ficar vazio de novos — ok
    if len(pdfs) == 1 and ok:
        return 0
    return 0 if ok_lote else 1


if __name__ == "__main__":
    raise SystemExit(main())
