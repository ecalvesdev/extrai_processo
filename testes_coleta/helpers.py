"""Helpers para PDFs sintéticos (sem dados de processo real)."""

from __future__ import annotations

from pathlib import Path

from coleta.pdf_io import criar_pdf_sintetico

# CNJ sintético fictício (não corresponde a processo real do workspace)
CNJ_A = "0000001-00.2099.8.09.0001"
CNJ_B = "0000002-00.2099.8.09.0002"


def rodape(
    cnj: str,
    mov: int,
    titulo: str,
    arquivo: str | None = None,
    pag: int = 1,
    total: int = 1,
) -> str:
    linhas = [
        f"Processo: {cnj}",
        f"Movimentacao {mov} : {titulo}",
    ]
    if arquivo:
        linhas.append(f"Arquivo 1: {arquivo} - Pag.{pag}/{total}")
    linhas.append("Documento Assinado e Publicado Digitalmente em 01/01/2099 10:00:00")
    linhas.append("Assinado por SISTEMA TESTE")
    return "\n".join(linhas)


def pdf_capa_processo_mov(destino: Path) -> Path:
    p1 = (
        f"TRIBUNAL DE JUSTICA\nNº do Processo: {CNJ_A}\n"
        f"Classe: ACAO TESTE\nValor da Causa: R$ 1.234,56\n"
    )
    p2 = (
        f"Peticao inicial com pedido.\nValor: R$ 2.000,00\nData: 15/03/2099\n"
        f"Percentual 10%\n\n{rodape(CNJ_A, 1, 'Juntada de Peticao', 'inicial.pdf', 1, 2)}"
    )
    p3 = (
        f"Continuacao do documento.\n\n"
        f"{rodape(CNJ_A, 1, 'Juntada de Peticao', 'inicial.pdf', 2, 2)}"
    )
    return criar_pdf_sintetico(destino, [p1, p2, p3])


def pdf_carimbo_buscas(destino: Path) -> Path:
    p1 = f"Nº do Processo: {CNJ_A}\nCapa sintetica\n"
    p2 = (
        "Usuario de buscas - exportacao\n"
        "Usuario: Operador Busca - Data: 01/01/2099\n"
        "Pagina tecnica de navegacao\n"
    )
    p3 = (
        f"Documento util.\n\n{rodape(CNJ_A, 2, 'Despacho', 'despacho.pdf')}"
    )
    return criar_pdf_sintetico(destino, [p1, p2, p3])


def pdf_sem_texto(destino: Path) -> Path:
    """Página 2 propositalmente vazia → PENDENCIA_VISUAL."""
    p1 = f"Nº do Processo: {CNJ_A}\nCapa\n"
    p2 = "   \n\n  "  # quase vazio
    p3 = f"Texto normal\n\n{rodape(CNJ_A, 1, 'Doc', 'a.pdf')}"
    return criar_pdf_sintetico(destino, [p1, p2, p3])


def pdf_quatro_advogados(destino: Path) -> Path:
    corpo = (
        "Procuracao / substabelecimento sinteticos\n"
        "Iuri Breno OAB 52.403\n"
        "Eduardo Rezende OAB 16.555\n"
        "Gustavo Ribeiro OAB 46.827\n"
        "Leonardo Gonzaga Rocha OAB 46.499\n"
        "Honorarios advocaticios R$ 500,00\n"
    )
    p1 = f"Nº do Processo: {CNJ_A}\nCapa\n"
    p2 = f"{corpo}\n{rodape(CNJ_A, 3, 'Procuracao', 'proc.pdf')}"
    return criar_pdf_sintetico(destino, [p1, p2])


def pdf_cronologia_sem_arquivo(destino: Path) -> Path:
    p1 = f"Nº do Processo: {CNJ_A}\nCapa\n"
    p2 = (
        "Ato sem arquivo anexado.\n\n"
        f"Processo: {CNJ_A}\n"
        "Movimentacao 5 : Conclusos\n"
        "Documento Assinado e Publicado Digitalmente em 02/02/2099 11:00:00\n"
        "Assinado por MAGISTRADO TESTE\n"
    )
    return criar_pdf_sintetico(destino, [p1, p2])


def pdf_estrutura_incerta(destino: Path) -> Path:
    """Páginas sem âncora Processo+Movimentacao → ESTRUTURA_INCERTA."""
    p1 = f"Nº do Processo: {CNJ_A}\nCapa sintetica sem rodape tipico\n"
    p2 = "Texto solto sem marcadores Projudi de rodape.\nMais conteudo juridico sintetico.\n"
    p3 = "Outra pagina sem Processo/Movimentacao.\n"
    return criar_pdf_sintetico(destino, [p1, p2, p3])


def pdf_multiplos_processos(destino: Path) -> Path:
    p1 = f"Nº do Processo: {CNJ_A}\nCapa A\n"
    p2 = f"Doc A\n\n{rodape(CNJ_A, 1, 'Mov A', 'a.pdf')}"
    p3 = f"Doc B outro processo\n\n{rodape(CNJ_B, 1, 'Mov B', 'b.pdf')}"
    return criar_pdf_sintetico(destino, [p1, p2, p3])


def pdf_sem_cnj(destino: Path) -> Path:
    p1 = "Documento sem numero CNJ estrutural\nApenas texto generico de teste.\n"
    p2 = (
        "Mais texto.\n\n"
        "Processo: ABC-SEM-PADRAO\n"
        "Movimentacao 1 : Juntada\n"
        "Arquivo 1: x.pdf - Pag.1/1\n"
        "Assinado por TESTE\n"
    )
    return criar_pdf_sintetico(destino, [p1, p2])


def pdf_carimbo_exportador_sem_adv_corpo(destino: Path) -> Path:
    """Carimbo com nome do ADV01 só no Usuário/Data — não deve proteger nem C08."""
    p1 = f"Nº do Processo: {CNJ_A}\nCapa sintetica\n"
    p2 = (
        "Documento tecnico de exportacao sem mencao advocaticia no corpo.\n"
        "Conteudo generico para exclusao.\n\n"
        f"Processo: {CNJ_A}\n"
        "Movimentacao 9 : Exportacao\n"
        "Arquivo 1: export.pdf - Pag.1/1\n"
        "Usuario: IURI BRENO DOS SANTOS - Data: 01/01/2020\n"
    )
    return criar_pdf_sintetico(destino, [p1, p2])


def pdf_carimbo_mais_adv_no_corpo(destino: Path) -> Path:
    """Carimbo no rodapé + menção legítima no corpo → deve proteger ADV."""
    p1 = f"Nº do Processo: {CNJ_A}\nCapa sintetica\n"
    p2 = (
        "Substabelecimento com poderes.\n"
        "Advogado: Iuri Breno OAB 52.403\n"
        "Pedido de intimacao.\n\n"
        f"Processo: {CNJ_A}\n"
        "Movimentacao 10 : Substabelecimento\n"
        "Arquivo 1: subst.pdf - Pag.1/1\n"
        "Usuario: IURI BRENO DOS SANTOS - Data: 01/01/2020\n"
    )
    return criar_pdf_sintetico(destino, [p1, p2])


def pdf_carimbo_quebrado_linha(destino: Path) -> Path:
    """Carimbo Usuário quebrado em linhas — ainda não deve contar como ADV."""
    p1 = f"Nº do Processo: {CNJ_A}\nCapa\n"
    p2 = (
        "Pagina so com carimbo quebrado.\n\n"
        f"Processo: {CNJ_A}\n"
        "Movimentacao 11 : X\n"
        "Usuario: IURI BRENO\n"
        "DOS SANTOS - Data: 02/02/2020 15:00\n"
    )
    return criar_pdf_sintetico(destino, [p1, p2])
