"""Auditoria V1–V14 (+ V7b) → validacoes.csv (PASSOU/FALHOU/NAO_APLICAVEL).

Mapeamento prompt do usuário ↔ códigos internos:
- Prompt V3 (C08 não coincide com carimbo Usuário/Data) → aqui **V7b** (V3 interno = CNJ).
- Prompt proteção ADV / IGNORAR → **V7**; inventário/CNJ/pacote → V1–V6, V8–V14 inalterados.
Falha em V aplicável (incl. V7b) bloqueia promoção do pacote e lote.
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from coleta.carimbo import intervalo_coincide_carimbo
from coleta.constantes import (
    ACAO_IGNORAR,
    ACAO_PENDENCIA_VISUAL,
    FRASE_COBERTURA_OBRIGATORIA,
    STATUS_CANDIDATO,
    STATUS_NAO_LOCALIZADO,
)
from coleta.coletas import ColetasResultado
from coleta.inventario import InventarioResultado
from coleta.pacote_ia import PacoteIAResultado
from coleta.separacao import SeparacaoResultado
from coleta.triagem import TriagemPagina

RE_CNJ = re.compile(r"\b\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b")


@dataclass
class ItemValidacao:
    codigo: str
    resultado: str  # PASSOU | FALHOU | NAO_APLICAVEL
    detalhe: str = ""


@dataclass
class ValidacaoResultado:
    itens: list[ItemValidacao] = field(default_factory=list)
    aprovado: bool = True

    def registrar(self, codigo: str, resultado: str, detalhe: str = "") -> None:
        self.itens.append(ItemValidacao(codigo, resultado, detalhe))
        if resultado == "FALHOU":
            self.aprovado = False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def executar_validacoes(
    pasta: Path,
    inv: InventarioResultado,
    sep: SeparacaoResultado,
    triagem: list[TriagemPagina],
    coletas: ColetasResultado,
    pacote: PacoteIAResultado,
    escrita_atomica_ok: bool,
    pasta_publicada: Optional[Path] = None,
) -> ValidacaoResultado:
    """Valida artefatos na pasta de trabalho (ou publicada)."""
    pasta = Path(pasta)
    v = ValidacaoResultado()

    # V1 — inventário txt/página
    txts = list((pasta / "texto").glob("p*.txt")) if (pasta / "texto").is_dir() else []
    if len(txts) == inv.total_paginas and inv.total_paginas > 0:
        v.registrar("V1", "PASSOU", f"{len(txts)} arquivos texto")
    else:
        v.registrar(
            "V1",
            "FALHOU",
            f"esperados={inv.total_paginas} encontrados={len(txts)}",
        )

    # V2 — paginas.csv
    paginas_csv = pasta / "paginas.csv"
    if paginas_csv.is_file():
        linhas = paginas_csv.read_text(encoding="utf-8").strip().splitlines()
        # header + N
        if len(linhas) - 1 == inv.total_paginas:
            v.registrar("V2", "PASSOU", f"linhas={len(linhas)-1}")
        else:
            v.registrar(
                "V2",
                "FALHOU",
                f"linhas_dados={len(linhas)-1} total={inv.total_paginas}",
            )
    else:
        v.registrar("V2", "FALHOU", "paginas.csv ausente")

    # V3 — CNJ ou SEM_CNJ_<hash>
    ident = sep.cnj or ""
    if sep.multiplos_processos:
        v.registrar("V3", "PASSOU", "MULTIPLOS_PROCESSOS (sem pacote conjunto)")
    elif ident.startswith("SEM_CNJ_") or RE_CNJ.search(ident):
        v.registrar("V3", "PASSOU", ident)
    else:
        v.registrar("V3", "FALHOU", f"identificador invalido: {ident!r}")

    # V4 — exclusões técnicas registradas
    excl = pasta / "exclusoes_tecnicas.csv"
    if excl.is_file():
        v.registrar("V4", "PASSOU", "exclusoes_tecnicas.csv presente")
    else:
        v.registrar("V4", "FALHOU", "exclusoes_tecnicas.csv ausente")

    # V5 — documentos/movimentos
    docs = pasta / "documentos.csv"
    if docs.is_file():
        v.registrar("V5", "PASSOU", "documentos.csv presente")
    else:
        v.registrar("V5", "FALHOU", "documentos.csv ausente")

    # V6 — triagem 100%
    if len(triagem) == inv.total_paginas and inv.total_paginas > 0:
        pags = {t.pagina for t in triagem}
        if pags == set(range(1, inv.total_paginas + 1)):
            v.registrar("V6", "PASSOU", "100% paginas")
        else:
            v.registrar("V6", "FALHOU", "paginas faltando na triagem")
    else:
        v.registrar(
            "V6",
            "FALHOU",
            f"triagem={len(triagem)} total={inv.total_paginas}",
        )

    # V7 — proteção ADV (nenhuma página ADV em IGNORAR)
    violacoes = [t for t in triagem if t.protecao_adv and t.acao == ACAO_IGNORAR]
    if violacoes:
        v.registrar(
            "V7",
            "FALHOU",
            f"paginas ADV em IGNORAR: {[t.pagina for t in violacoes]}",
        )
    else:
        v.registrar("V7", "PASSOU", "nenhuma pagina ADV em IGNORAR")

    # V7b — prompt-V3: nenhum intervalo C08 (advogados) coincide com carimbo Usuário/Data
    por_pagina = {p.numero: p.texto_completo for p in sep.paginas}
    c08 = coletas.por_arquivo.get("advogados.csv", [])
    c08_bad: list[str] = []
    for row in c08:
        if row.get("status") != STATUS_CANDIDATO:
            continue
        try:
            pag = int(row.get("pagina") or 0)
            ini = int(row.get("offset_inicio") or 0)
            fim = int(row.get("offset_fim") or 0)
        except (TypeError, ValueError):
            continue
        if pag <= 0:
            continue
        txt = por_pagina.get(pag, "")
        if txt and intervalo_coincide_carimbo(ini, fim, txt):
            c08_bad.append(f"p{pag}:[{ini},{fim})")
    if c08_bad:
        v.registrar("V7b", "FALHOU", f"C08 overlap carimbo: {c08_bad[:5]}")
    else:
        v.registrar("V7b", "PASSOU", "C08 sem overlap com carimbo Usuario/Data")

    # V8 — PNG só PENDENCIA_VISUAL
    img_dir = pasta / "imagens"
    pngs = list(img_dir.glob("*.png")) if img_dir.is_dir() else []
    pend = {t.pagina for t in triagem if t.acao == ACAO_PENDENCIA_VISUAL}
    png_ok = True
    detalhes_png = []
    for png in pngs:
        # esperado: p000001.png
        m = re.match(r"p(\d+)\.png$", png.name, re.IGNORECASE)
        if not m:
            png_ok = False
            detalhes_png.append(png.name)
            continue
        num = int(m.group(1))
        if num not in pend:
            png_ok = False
            detalhes_png.append(f"{png.name} sem PENDENCIA_VISUAL")
    # toda pendencia deve ter png referenciado
    for t in triagem:
        if t.acao == ACAO_PENDENCIA_VISUAL and not t.png:
            png_ok = False
            detalhes_png.append(f"pag {t.pagina} sem png")
    if png_ok:
        v.registrar("V8", "PASSOU", f"pngs={len(pngs)}")
    else:
        v.registrar("V8", "FALHOU", "; ".join(detalhes_png)[:200])

    # V9 — offsets inclusivo/exclusivo
    offs_ok = True
    for rows in coletas.por_arquivo.values():
        for r in rows:
            if r.get("status") != STATUS_CANDIDATO:
                continue
            try:
                ini = int(r.get("offset_inicio", 0))
                fim = int(r.get("offset_fim", 0))
            except (TypeError, ValueError):
                offs_ok = False
                break
            if fim < ini:
                offs_ok = False
                break
        if not offs_ok:
            break
    v.registrar("V9", "PASSOU" if offs_ok else "FALHOU", "offsets")

    # V10 — status
    st_ok = True
    for rows in coletas.por_arquivo.values():
        for r in rows:
            st = r.get("status")
            if st is None:
                continue  # resumos sem status
            if st not in (STATUS_CANDIDATO, STATUS_NAO_LOCALIZADO):
                # cobertura_campos não tem status
                if "candidatos" in r or "arquivo" in r and "registros" in r:
                    continue
                if "mencoes" in r:
                    continue
                st_ok = False
                break
    v.registrar("V10", "PASSOU" if st_ok else "FALHOU", "status evidencias")

    # V11 — pacote_ia
    pia = pasta / "pacote_ia"
    man = pia / "manifesto.json"
    if not man.is_file():
        v.registrar("V11", "FALHOU", "manifesto ausente")
    elif pacote.bloqueado and sep.multiplos_processos:
        v.registrar("V11", "PASSOU", "bloqueado MULTIPLOS_PROCESSOS")
    else:
        # verificar que evidencias não incluem texto de páginas IGNORAR
        ignorar = {t.pagina for t in triagem if t.acao == ACAO_IGNORAR}
        vazou = False
        for jl in pia.glob("evidencias_*.jsonl"):
            for line in jl.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                if '"pagina":' in line:
                    m = re.search(r'"pagina":\s*(\d+)', line)
                    if m and int(m.group(1)) in ignorar:
                        vazou = True
                        break
            if vazou:
                break
        if vazou:
            v.registrar("V11", "FALHOU", "evidencia de pagina IGNORAR no pacote")
        else:
            v.registrar("V11", "PASSOU", "pacote_ia ok")

    # V12 — cobertura.md frase obrigatória
    cob = pasta / "cobertura.md"
    if cob.is_file() and FRASE_COBERTURA_OBRIGATORIA in cob.read_text(encoding="utf-8"):
        v.registrar("V12", "PASSOU", "frase obrigatoria presente")
    else:
        v.registrar("V12", "FALHOU", "frase obrigatoria ausente")

    # V13 — SHA-256 + pasta hash
    if inv.sha256 and len(inv.sha256) == 64:
        alvo = pasta_publicada or pasta
        # pasta deve conter o hash no path
        if inv.sha256 in str(alvo) or inv.sha256[:16] in str(alvo) or alvo.name == inv.sha256:
            v.registrar("V13", "PASSOU", inv.sha256[:16] + "...")
        else:
            # durante tmp ainda pode não ter — checar meta
            meta = pasta / "meta.json"
            if meta.is_file() and inv.sha256 in meta.read_text(encoding="utf-8"):
                v.registrar("V13", "PASSOU", "hash em meta.json")
            else:
                v.registrar("V13", "FALHOU", f"pasta sem hash: {alvo}")
    else:
        v.registrar("V13", "FALHOU", "sha256 invalido")

    # V14 — escrita atômica
    if escrita_atomica_ok:
        v.registrar("V14", "PASSOU", "publicacao atomica")
    else:
        v.registrar("V14", "FALHOU", "falha na escrita atomica")

    return v


def gravar_validacoes_csv(val: ValidacaoResultado, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["codigo", "resultado", "detalhe"])
        w.writeheader()
        for i in val.itens:
            w.writerow(
                {"codigo": i.codigo, "resultado": i.resultado, "detalhe": i.detalhe}
            )
