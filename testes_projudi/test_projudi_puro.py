"""Testes de funções puras (sem Selenium / sem browser)."""

from __future__ import annotations

import unittest

from projudi.acesso import texto_indica_sem_acesso
from projudi.login import TEXTO_SERVENTIAS_DISPONIVEIS, url_e_de_serventias
from projudi.util import (
    normalizar_nome_serventia,
    normalizar_texto,
    parse_lista_processos,
    sanitizar_numero_arquivo,
)


class TestNormalizacao(unittest.TestCase):
    def test_normalizar_texto_acentos_e_caixa(self) -> None:
        self.assertEqual(normalizar_texto("  Goiânia  "), "goiania")
        self.assertEqual(normalizar_texto("AÇÃO"), "acao")

    def test_normalizar_serventia_remove_go(self) -> None:
        self.assertEqual(
            normalizar_nome_serventia("1ª Vara Cível de Goiânia - GO"),
            normalizar_nome_serventia("1a Vara Civel de Goiania"),
        )
        self.assertEqual(
            normalizar_nome_serventia("Núcleo - GO"),
            normalizar_nome_serventia("Nucleo"),
        )

    def test_sanitizar_numero_arquivo(self) -> None:
        self.assertEqual(
            sanitizar_numero_arquivo('5123456-78.2020.8.09.0051'),
            "5123456-78.2020.8.09.0051",
        )
        self.assertIn("_", sanitizar_numero_arquivo('a/b\\c:d'))


class TestParseLista(unittest.TestCase):
    def test_um_por_linha_ignora_vazios_e_comentarios(self) -> None:
        texto = """
        5123456-78.2020.8.09.0051
        # comentario
        5123457-78.2020.8.09.0051

        5123456-78.2020.8.09.0051
        """
        lista = parse_lista_processos(texto)
        self.assertEqual(len(lista), 2)
        self.assertEqual(lista[0], "5123456-78.2020.8.09.0051")

    def test_vazio(self) -> None:
        self.assertEqual(parse_lista_processos(""), [])
        self.assertEqual(parse_lista_processos("   \n  #x\n"), [])


class TestSemAcessoTexto(unittest.TestCase):
    def test_detecta_variacoes(self) -> None:
        self.assertTrue(texto_indica_sem_acesso("Você não possui acesso a este processo."))
        self.assertTrue(texto_indica_sem_acesso("ACESSO NEGADO"))
        self.assertTrue(texto_indica_sem_acesso("Clique para Solicitar Acesso"))
        self.assertTrue(texto_indica_sem_acesso("Usuário sem acesso ao autos"))

    def test_nao_falso_positivo(self) -> None:
        self.assertFalse(texto_indica_sem_acesso(""))
        self.assertFalse(texto_indica_sem_acesso("Processo ativo na serventia"))
        self.assertFalse(texto_indica_sem_acesso("Movimentação: juntada de petição"))


class TestMarcadoresServentias(unittest.TestCase):
    def test_url_serventias(self) -> None:
        self.assertTrue(url_e_de_serventias("https://projudi.tjgo.jus.br/Usuario?PaginaAtual=9"))
        self.assertTrue(url_e_de_serventias("https://x/Usuario?PaginaAtual=9&x=1"))
        self.assertFalse(url_e_de_serventias("https://projudi.tjgo.jus.br/BuscaProcesso?PaginaAtual=4"))
        self.assertFalse(url_e_de_serventias(None))

    def test_texto_titulo_normalizado(self) -> None:
        self.assertIn(
            TEXTO_SERVENTIAS_DISPONIVEIS,
            normalizar_texto("» Serventias Disponíveis"),
        )


if __name__ == "__main__":
    unittest.main()
