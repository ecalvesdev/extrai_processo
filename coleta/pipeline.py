"""Pipeline end-to-end: processar um PDF (4.1→4.4 + coletas + pacote + V1–V14)."""

from __future__ import annotations

import json
import logging
import random
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from coleta.constantes import ACAO_PENDENCIA_VISUAL, DPI_PADRAO, MAX_CARACTERES_PACOTE_PADRAO, VERSAO_REGRAS
from coleta.coletas import coletar_tudo, gravar_coletas_csv
from coleta.documentos import agrupar_documentos, gravar_cronologia_csv, gravar_documentos_csv
from coleta.inventario import inventariar_e_gravar
from coleta.pacote_ia import montar_pacote_ia
from coleta.pdf_io import abrir_pdf, render_png
from coleta.saida import (
    atualizar_resumo_geral,
    criar_pasta_tmp,
    gravar_cobertura_md,
    gravar_meta,
    publicar_atomicamente,
    tentar_xlsx,
)
from coleta.separacao import (
    gravar_exclusoes_csv,
    identificador_pasta,
    separar_paginas,
)
from coleta.triagem import gravar_triagem_csv, triar_paginas
from coleta.validacoes import executar_validacoes, gravar_validacoes_csv

logger = logging.getLogger(__name__)


@dataclass
class ResultadoPDF:
    sucesso: bool
    aprovado: bool
    pasta: Optional[Path]
    cnj: Optional[str]
    sha256: str
    mensagem: str
    multiplos: bool = False


def processar_pdf(
    caminho_pdf: Path,
    saida_raiz: Path,
    *,
    seed: Optional[int] = None,
    dpi: int = DPI_PADRAO,
    max_caracteres_pacote: int = MAX_CARACTERES_PACOTE_PADRAO,
    gerar_xlsx: bool = False,
    retomar: bool = False,
    modo: str = "lote",
) -> ResultadoPDF:
    """Processa um PDF completo com escrita provisória → validar → publicar."""
    caminho_pdf = Path(caminho_pdf).resolve()
    saida_raiz = Path(saida_raiz).resolve()
    saida_raiz.mkdir(parents=True, exist_ok=True)

    if seed is not None:
        random.seed(seed)

    if not caminho_pdf.is_file():
        return ResultadoPDF(
            False, False, None, None, "", f"Arquivo inexistente: {caminho_pdf}"
        )

    tmp = criar_pasta_tmp(saida_raiz)
    escrita_ok = False
    destino_final: Optional[Path] = None

    try:
        # 4.1 Inventário
        inv = inventariar_e_gravar(caminho_pdf, tmp)

        # Retomar: se já existe pasta publicada aprovada com mesmo hash, pular
        # (ainda assim reprocessamos se não retomar)
        # 4.2 Separação
        sep = separar_paginas(inv.paginas, inv.sha256)
        gravar_exclusoes_csv(sep.exclusoes, tmp / "exclusoes_tecnicas.csv")

        id_pasta = identificador_pasta(sep, inv.sha256)
        destino_final = saida_raiz / id_pasta / inv.sha256

        if retomar and destino_final.is_dir():
            meta_p = destino_final / "meta.json"
            if meta_p.is_file():
                try:
                    meta = json.loads(meta_p.read_text(encoding="utf-8"))
                    if meta.get("aprovado") and meta.get("versao_regras") == VERSAO_REGRAS:
                        shutil.rmtree(tmp, ignore_errors=True)
                        return ResultadoPDF(
                            True,
                            True,
                            destino_final,
                            sep.cnj,
                            inv.sha256,
                            "retomado (ja aprovado)",
                            multiplos=sep.multiplos_processos,
                        )
                except json.JSONDecodeError:
                    pass

        # 4.3 Documentos
        docs = agrupar_documentos(sep)
        gravar_documentos_csv(docs.documentos, tmp / "documentos.csv")
        gravar_cronologia_csv(
            docs.cronologia_sem_arquivo, tmp / "cronologia_sem_arquivo.csv"
        )

        # 4.4 Triagem
        triagem = triar_paginas(
            sep,
            inv.paginas,
            docs,
            estrutura_incerta=sep.estrutura_incerta_global,
        )

        # PNGs só PENDENCIA_VISUAL
        img_dir = tmp / "imagens"
        doc_pdf = None
        try:
            if any(t.acao == ACAO_PENDENCIA_VISUAL for t in triagem):
                doc_pdf = abrir_pdf(caminho_pdf)
                for t in triagem:
                    if t.acao != ACAO_PENDENCIA_VISUAL:
                        continue
                    nome = f"p{t.pagina:06d}.png"
                    dest = img_dir / nome
                    render_png(doc_pdf, t.pagina - 1, dest, dpi=dpi)
                    t.png = f"imagens/{nome}"
        finally:
            if doc_pdf is not None:
                doc_pdf.close()

        gravar_triagem_csv(triagem, tmp / "triagem.csv")

        # Coletas C01–C14
        coletas = coletar_tudo(sep, triagem)
        gravar_coletas_csv(coletas, tmp)

        # Pacote IA
        pacote = montar_pacote_ia(
            tmp / "pacote_ia",
            sep,
            docs,
            triagem,
            coletas,
            inv.sha256,
            max_chars=max_caracteres_pacote,
        )

        # Meta preliminar + cobertura (antes de validar V12/V13)
        gravar_meta(
            tmp,
            sha256=inv.sha256,
            cnj=sep.cnj,
            origem_cnj=sep.cnj_origem,
            pdf_nome=caminho_pdf.name,
            seed=seed,
            aprovado=False,
        )
        # cobertura provisória para V12 (validações leem a frase)
        from coleta.validacoes import ValidacaoResultado as _VR

        cob_tmp = _VR()
        gravar_cobertura_md(tmp, inv, sep, triagem, cob_tmp)

        # Validar na pasta tmp (V13 aceita hash em meta)
        val = executar_validacoes(
            tmp,
            inv,
            sep,
            triagem,
            coletas,
            pacote,
            escrita_atomica_ok=True,  # tentaremos publicar; ajustamos se falhar
            pasta_publicada=destino_final,
        )

        # Se validações falharam (exceto V14 ainda), não promover pacote
        falhas_pre = [i for i in val.itens if i.resultado == "FALHOU" and i.codigo != "V14"]
        aprovado = len(falhas_pre) == 0 and not pacote.bloqueado

        # Regravar cobertura com validações reais
        gravar_cobertura_md(tmp, inv, sep, triagem, val)
        gravar_validacoes_csv(val, tmp / "validacoes.csv")
        gravar_meta(
            tmp,
            sha256=inv.sha256,
            cnj=sep.cnj,
            origem_cnj=sep.cnj_origem,
            pdf_nome=caminho_pdf.name,
            seed=seed,
            aprovado=aprovado,
        )

        if gerar_xlsx:
            aviso = tentar_xlsx(tmp)
            if aviso:
                logger.warning(aviso)

        if not aprovado:
            # ainda publica artefatos para auditoria, mas marca reprovado
            # (spec: falha bloqueia promoção do pacote e lote — pasta fica com aprovado=False)
            pass

        escrita_ok = publicar_atomicamente(tmp, destino_final)
        if not escrita_ok:
            # revalidar V14
            val.registrar("V14", "FALHOU", "os.replace/move falhou")
            val.aprovado = False
            aprovado = False
            # tentar salvar validacoes no tmp se ainda existir
            if tmp.exists():
                gravar_validacoes_csv(val, tmp / "validacoes.csv")
                destino_final = tmp
        else:
            # garantir V14 PASSOU já estava; regravar validacoes no destino se preciso
            if destino_final and (destino_final / "validacoes.csv").is_file():
                # atualizar V14 se necessário — já PASSOU
                pass

        atualizar_resumo_geral(
            saida_raiz,
            {
                "cnj": sep.cnj or id_pasta,
                "sha256": inv.sha256,
                "pdf": caminho_pdf.name,
                "paginas": inv.total_paginas,
                "aprovado": "1" if aprovado else "0",
                "modo": modo,
                "pasta": str(destino_final) if destino_final else "",
                "cnj_origem": sep.cnj_origem,
                "versao_regras": VERSAO_REGRAS,
            },
        )

        msg = "ok" if aprovado else "validacao_falhou"
        if pacote.bloqueado:
            msg = f"pacote_bloqueado:{pacote.motivo_bloqueio}"
            aprovado = False

        return ResultadoPDF(
            sucesso=escrita_ok,
            aprovado=aprovado,
            pasta=destino_final,
            cnj=sep.cnj,
            sha256=inv.sha256,
            mensagem=msg,
            multiplos=sep.multiplos_processos,
        )

    except Exception as exc:  # noqa: BLE001
        logger.exception("Erro processando %s", caminho_pdf)
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        return ResultadoPDF(
            False, False, None, None, "", f"erro: {exc}"
        )
