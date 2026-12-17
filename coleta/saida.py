"""Escrita atômica, CSVs auxiliares, cobertura.md, resumo_geral."""

from __future__ import annotations

import csv
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

from coleta.constantes import FRASE_COBERTURA_OBRIGATORIA, VERSAO_REGRAS
from coleta.inventario import InventarioResultado
from coleta.separacao import SeparacaoResultado
from coleta.triagem import TriagemPagina
from coleta.validacoes import ValidacaoResultado


def criar_pasta_tmp(saida_raiz: Path) -> Path:
    saida_raiz.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="coleta_tmp_", dir=str(saida_raiz)))


def publicar_atomicamente(tmp: Path, destino: Path) -> bool:
    """Move pasta temporária para destino final (replace). Retorna True se ok.

    A versão anterior só é apagada depois que a nova está no lugar; se a troca
    falhar, ela volta.
    """
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    antigo: Optional[Path] = None
    try:
        if destino.exists():
            antigo = Path(tempfile.mkdtemp(prefix="coleta_antigo_", dir=str(destino.parent)))
            os.replace(str(destino), str(antigo / destino.name))
        # rename atômico no mesmo volume
        os.replace(str(tmp), str(destino))
    except OSError:
        if antigo is not None:
            guardado = antigo / destino.name
            if guardado.exists() and not destino.exists():
                os.replace(str(guardado), str(destino))
            if not guardado.exists():
                shutil.rmtree(antigo, ignore_errors=True)
        return False
    if antigo is not None:
        shutil.rmtree(antigo, ignore_errors=True)
    return True


def gravar_meta(
    pasta: Path,
    *,
    sha256: str,
    cnj: Optional[str],
    origem_cnj: str,
    pdf_nome: str,
    seed: Optional[int],
    aprovado: bool,
) -> None:
    meta = {
        "versao_regras": VERSAO_REGRAS,
        "sha256": sha256,
        "cnj": cnj,
        "cnj_origem": origem_cnj,
        "pdf_nome": pdf_nome,
        "seed": seed,
        "aprovado": aprovado,
    }
    (pasta / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def gravar_cobertura_md(
    pasta: Path,
    inv: InventarioResultado,
    sep: SeparacaoResultado,
    triagem: list[TriagemPagina],
    val: ValidacaoResultado,
) -> None:
    contagem: dict[str, int] = {}
    for t in triagem:
        contagem[t.acao] = contagem.get(t.acao, 0) + 1
    linhas = [
        "# Cobertura da coleta",
        "",
        f"- Versão das regras: `{VERSAO_REGRAS}`",
        f"- SHA-256: `{inv.sha256}`",
        f"- Identificador: `{sep.cnj}` (origem: {sep.cnj_origem})",
        f"- Páginas: {inv.total_paginas}",
        f"- Estrutura incerta: {'sim' if sep.estrutura_incerta_global else 'nao'}",
        f"- Múltiplos processos: {'sim' if sep.multiplos_processos else 'nao'}",
        "",
        "## Triagem",
        "",
    ]
    for acao, n in sorted(contagem.items()):
        linhas.append(f"- {acao}: {n}")
    linhas.extend(
        [
            "",
            "## Validações",
            "",
        ]
    )
    for i in val.itens:
        linhas.append(f"- {i.codigo}: {i.resultado} — {i.detalhe}")
    linhas.extend(
        [
            "",
            "## Aviso",
            "",
            FRASE_COBERTURA_OBRIGATORIA,
            "",
        ]
    )
    (pasta / "cobertura.md").write_text("\n".join(linhas), encoding="utf-8")


def atualizar_resumo_geral(
    saida_raiz: Path,
    linha: dict[str, Any],
) -> None:
    path = saida_raiz / "resumo_geral.csv"
    campos = [
        "cnj",
        "sha256",
        "pdf",
        "paginas",
        "aprovado",
        "modo",
        "pasta",
        "cnj_origem",
        "versao_regras",
    ]
    existe = path.is_file()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        if not existe:
            w.writeheader()
        w.writerow({k: linha.get(k, "") for k in campos})


def marcar_piloto_ok(saida_raiz: Path, seed: Optional[int]) -> None:
    data = {
        "versao_regras": VERSAO_REGRAS,
        "seed": seed,
        "piloto_ok": True,
    }
    (saida_raiz / ".piloto_ok.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def ler_piloto_ok(saida_raiz: Path) -> Optional[dict]:
    p = saida_raiz / ".piloto_ok.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def piloto_valido_para_lote(saida_raiz: Path, seed: Optional[int]) -> bool:
    info = ler_piloto_ok(saida_raiz)
    if not info or not info.get("piloto_ok"):
        return False
    if info.get("versao_regras") != VERSAO_REGRAS:
        return False
    # seed do lote deve ser compatível se informado no piloto
    if seed is not None and info.get("seed") is not None and info.get("seed") != seed:
        return False
    return True


def tentar_xlsx(pasta: Path) -> Optional[str]:
    """Exporta CSVs principais para xlsx se openpyxl disponível. Retorna aviso ou None."""
    try:
        import openpyxl  # type: ignore
    except ImportError:
        return "openpyxl nao instalado; --xlsx ignorado"
    wb = openpyxl.Workbook()
    # remove default
    default = wb.active
    first = True
    for csv_path in sorted(pasta.glob("*.csv")):
        if first:
            ws = default
            ws.title = csv_path.stem[:31]
            first = False
        else:
            ws = wb.create_sheet(title=csv_path.stem[:31])
        with csv_path.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            for row in reader:
                ws.append(row)
    dest = pasta / "coleta.xlsx"
    wb.save(dest)
    return None
