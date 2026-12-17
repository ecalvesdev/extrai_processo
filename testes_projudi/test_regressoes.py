"""Regressões da auditoria: cada teste reproduz uma falha que já existiu."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import painel_nucleo as nucleo
import preprocessar as pp
from coleta.pdf_io import criar_pdf_sintetico
from projudi.download_pdf import (
    _pdfs_na_pasta,
    _temporarios_na_pasta,
    esperar_pdf_baixado,
    renomear_pdf_estavel,
)
from projudi.excecoes import CapturaCancelada
from projudi.util import (
    achar_processos,
    cnj_valido,
    mesmo_processo,
    parse_lista_processos,
    sanitizar_numero_arquivo,
)
from testes_coleta.helpers import rodape

A = "0000001-88.2099.8.09.0001"
B = "0000002-73.2099.8.09.0001"


class ComPasta(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)


class TestNumeros(unittest.TestCase):
    def test_varios_na_mesma_linha(self) -> None:
        self.assertEqual(parse_lista_processos(f"{A}, {B}"), [A, B])

    def test_texto_em_volta_e_sem_pontuacao(self) -> None:
        self.assertEqual(parse_lista_processos(f"1. {A} - Fulano\n00000027320998090001"), [A, B])

    def test_repetido_com_outra_pontuacao(self) -> None:
        self.assertEqual(parse_lista_processos(f"{A}\n00000018820998090001"), [A])

    def test_numero_curto_e_mantido(self) -> None:
        self.assertEqual(parse_lista_processos("5123456-78"), ["5123456-78"])

    def test_forma_curta(self) -> None:
        self.assertEqual(
            parse_lista_processos("5123456.78 5123457-10 - Fulano"), ["5123456.78", "5123457-10"]
        )
        self.assertEqual(nucleo.avaliar_numeros(["5123456.78", "512345.67", A]), ([], []))
        self.assertEqual(nucleo.avaliar_numeros(["5123"]), (["5123"], []))
        self.assertTrue(mesmo_processo("123456.78", "0123456-78.2020.8.09.0051"))

    def test_importar_ignora_outras_colunas(self) -> None:
        csv_texto = f"1;{A};R$ 1.234.567,89;15/03/2098\n2;5123456.78;62999998888;12.345.678/0001-90"
        self.assertEqual(achar_processos(csv_texto), [A, "5123456.78"])

    def test_digito_verificador(self) -> None:
        self.assertTrue(cnj_valido(A))
        self.assertFalse(cnj_valido(A.replace("-88", "-89")))
        self.assertFalse(cnj_valido("123"))

    def test_mesmo_processo(self) -> None:
        self.assertTrue(mesmo_processo("5123456-78", "5123456.78.2020.8.09.0051"))
        self.assertFalse(mesmo_processo(A, B))
        self.assertIsNone(mesmo_processo("", A))

    def test_nome_de_arquivo_nunca_sobe_de_pasta(self) -> None:
        self.assertEqual(sanitizar_numero_arquivo(".."), "processo")


class TestDownload(ComPasta):
    def test_sobra_de_download_antigo_nao_trava(self) -> None:
        (self.pasta / "velho.crdownload").write_bytes(b"x")
        antes, temp = _pdfs_na_pasta(self.pasta), _temporarios_na_pasta(self.pasta)
        (self.pasta / "novo.pdf").write_bytes(b"%PDF-1.4 x")
        achado = esperar_pdf_baixado(
            self.pasta, snapshot=antes, timeout=5, temporarios_antigos=temp
        )
        self.assertEqual(achado.name, "novo.pdf")

    def test_recusa_html_com_nome_de_pdf(self) -> None:
        (self.pasta / "erro.pdf").write_bytes(b"<html>Erro</html>")
        with self.assertRaisesRegex(RuntimeError, "não é PDF"):
            esperar_pdf_baixado(self.pasta, snapshot={}, timeout=5)

    def test_cancelar_nao_e_erro_generico(self) -> None:
        with self.assertRaises(CapturaCancelada):
            esperar_pdf_baixado(self.pasta, snapshot={}, timeout=5, cancelar=lambda: True)

    def test_chrome_fechado_nao_espera_o_prazo_todo(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Chrome foi fechado"):
            esperar_pdf_baixado(self.pasta, snapshot={}, timeout=30, navegador_ok=lambda: False)

    def test_pdf_anterior_aberto_nao_perde_o_novo(self) -> None:
        novo = self.pasta / "Report1.pdf"
        novo.write_bytes(b"%PDF-novo")
        with mock.patch.object(Path, "replace", side_effect=PermissionError("em uso")):
            destino = renomear_pdf_estavel(novo, A, self.pasta)
        self.assertEqual(destino.read_bytes(), b"%PDF-novo")
        self.assertTrue(destino.name.startswith(A))


class TestTriagem(unittest.TestCase):
    def _acao(self, titulo: str, arquivo: str) -> str:
        r = pp.RodapeInfo(processo=A, mov_num=3, mov_titulo=titulo, arquivo_num=1, arquivo_nome=arquivo)
        doc = pp._doc_de_paginas(
            [pp.Pagina(n=1, texto_bruto="", corpo="", rodape=r, so_imagem=True)]
        )
        pp.classificar_documento(doc)
        return doc.acao

    def test_rg_dentro_de_palavra_nao_descarta(self) -> None:
        for titulo, arquivo in (
            ("Pedido de Urgência", "urgencia.pdf"),
            ("Embargos de Declaração", "embargos.pdf"),
            ("Juntada", "cargo.pdf"),
        ):
            self.assertEqual(self._acao(titulo, arquivo), pp.ACAO_REVISAO, titulo)

    def test_decretou_nao_e_decreto(self) -> None:
        self.assertNotEqual(self._acao("Decisão que decretou a penhora", "x.pdf"), pp.ACAO_IGNORAR)

    def test_categorias_da_spec_continuam_ignoradas(self) -> None:
        for arquivo in ("RG_autor.pdf", "rg.pdf", "cnh.pdf", "Decreto123.pdf", "port.12.pdf", "portaria.pdf"):
            self.assertEqual(self._acao("Juntada", arquivo), pp.ACAO_IGNORAR, arquivo)


class TestPreprocessador(ComPasta):
    def test_numero_da_capa_ignora_pontuacao(self) -> None:
        self.assertIsNone(pp._numero_da_capa("Processo ... .. teste"))
        self.assertEqual(pp._numero_da_capa(f"Processo - x\nNº do Processo: {A}"), A)

    def test_pdf_com_senha_e_corrompido_explicam(self) -> None:
        ruim = self.pasta / "ruim.pdf"
        ruim.write_bytes(b"lixo")
        with self.assertRaisesRegex(ValueError, "corrompido"):
            pp.processar_pdf(ruim, self.pasta)
        d = pp.pymupdf.open()
        d.new_page()
        senha = self.pasta / "senha.pdf"
        d.save(str(senha), encryption=pp.pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
        d.close()
        with self.assertRaisesRegex(ValueError, "senha"):
            pp.processar_pdf(senha, self.pasta)

    def test_reprocessar_remove_png_antigo(self) -> None:
        pdf = criar_pdf_sintetico(
            self.pasta / "a.pdf",
            [f"Texto da peticao com conteudo suficiente para leitura normal.\n\n{rodape(A, 1, 'Juntada de Peticao', 'i.pdf')}"],
        )
        imagens = self.pasta / "s" / A / "imagens"
        imagens.mkdir(parents=True)
        (imagens / "p0009.png").write_bytes(b"x")
        pp.processar_pdf(pdf, self.pasta / "s")
        self.assertFalse((imagens / "p0009.png").exists())

    def test_dado_na_segunda_pagina_nao_derruba_o_processo(self) -> None:
        """Boleto e intimação de várias páginas abortavam o processo inteiro."""
        def rod(mov: int, titulo: str, arq: str, pag: int) -> str:
            return rodape(A, mov, titulo, arq, pag, 2)

        enchimento = "Texto corrido suficiente para a pagina nao ser considerada imagem.\n"
        pdf = criar_pdf_sintetico(
            self.pasta / "a.pdf",
            [
                f"Boleto bancario\n{enchimento}\n{rod(1, 'Juntada', 'boleto.pdf', 1)}",
                f"Vencimento: 15/03/2098\nValor R$ 321,00\n{enchimento}\n{rod(1, 'Juntada', 'boleto.pdf', 2)}",
                f"{enchimento}\n{rod(2, 'Intimacao Expedida', 'intimacao.pdf', 1)}",
                f"Destinatario: IURI BRENO\n{enchimento}\n{rod(2, 'Intimacao Expedida', 'intimacao.pdf', 2)}",
            ],
        )
        r = pp.processar_pdf(pdf, self.pasta / "s")
        achados = json.loads((Path(r["pasta"]) / "achados.json").read_text(encoding="utf-8"))
        por_tipo = {a["tipo"]: (a["pagina_fisica"], a["valor_bruto"]) for a in achados}
        self.assertEqual(por_tipo["boleto_vencimento"], (2, "15/03/2098"))
        self.assertEqual(por_tipo["boleto_valor"], (2, "R$ 321,00"))
        self.assertEqual(por_tipo["intimacao_advogado"], (4, "IURI BRENO"))

    def test_resumo_geral_acumula_sem_duplicar(self) -> None:
        pp.escrever_resumos([{"pdf": "a", "processo": A}], self.pasta, acumular=True)
        pp.escrever_resumos([{"pdf": "b", "processo": B}], self.pasta, acumular=True)
        pp.escrever_resumos([{"pdf": "a", "processo": A, "paginas": 9}], self.pasta, acumular=True)
        with (self.pasta / "resumo_geral.csv").open(encoding="utf-8", newline="") as f:
            linhas = list(csv.DictReader(f))
        self.assertEqual([(r["pdf"], r["paginas"]) for r in linhas], [("b", ""), ("a", "9")])


class TestNucleoPainel(ComPasta):
    def test_config_corrompida_ou_com_tipo_errado(self) -> None:
        with mock.patch.dict(os.environ, {"APPDATA": str(self.pasta)}):
            arq = nucleo.pasta_config() / "config.json"
            arq.parent.mkdir()
            for conteudo in ("[1]", "{quebrado", "\x00"):
                arq.write_text(conteudo, encoding="utf-8")
                self.assertEqual(nucleo.carregar_config(), {})
            arq.write_text(json.dumps({"pasta_saida": 5, "serventia": "X"}), encoding="utf-8")
            self.assertEqual(nucleo.carregar_config(), {"serventia": "X"})
            self.assertTrue(nucleo.salvar_config({"serventia": "Y"}))
            self.assertEqual(nucleo.carregar_config(), {"serventia": "Y"})

    def test_relatorio_registra_falhas_e_neutraliza_formula(self) -> None:
        destino = nucleo.gravar_relatorio_lote(
            [
                {"rotulo": A, "situacao": nucleo.ERRO, "detalhe": "=cmd()"},
                {"rotulo": B, "situacao": nucleo.PENDENTE, "detalhe": ""},
            ],
            self.pasta,
        )
        texto = destino.read_text(encoding="utf-8-sig")
        self.assertIn("Falha", texto)
        self.assertIn("'=cmd()", texto)
        self.assertIn("Não processado", texto)

    def test_local_continua_apos_falha(self) -> None:
        (self.pasta / "1.pdf").write_bytes(b"lixo")
        bom = criar_pdf_sintetico(
            self.pasta / "2.pdf",
            [f"Peticao com texto suficiente para nao ser considerada imagem.\n\n{rodape(A, 1, 'Juntada de Peticao', 'i.pdf')}"],
        )
        eventos: list[str] = []
        nucleo.processar_locais(
            [self.pasta / "1.pdf", bom], self.pasta / "s", cancelar=lambda: False,
            pausado=lambda: False, on_evento=lambda t, _d: eventos.append(t),
        )
        self.assertEqual([e for e in eventos if e != "log"],
                         ["inicio_processo", "erro", "inicio_processo", "sucesso", "fim"])
        self.assertIsNotNone(nucleo.resultado_existente(self.pasta / "s", A))


if __name__ == "__main__":
    unittest.main()
