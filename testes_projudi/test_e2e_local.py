"""Captura ponta a ponta com Chrome real contra um Projudi falso em 127.0.0.1.

Opcional (leva cerca de 1 minuto e exige o Chrome instalado):
    set EXTRAI_E2E=1
    python -I testes_projudi/run_tests.py
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import projudi.browser as browser
from projudi.orquestrador import SessaoNavegador, executar_captura
from testes_projudi.projudi_falso import (
    NUM_INEXISTENTE,
    NUM_LENTO,
    NUM_OK,
    NUM_OUTRO,
    NUM_PDF_TROCADO,
    NUM_SEM_ACESSO,
    SERVENTIA,
    ProjudiFalso,
)


@unittest.skipUnless(os.environ.get("EXTRAI_E2E") == "1", "defina EXTRAI_E2E=1 para rodar")
class TestCapturaLocal(unittest.TestCase):
    def setUp(self) -> None:
        opcoes = browser.ChromeOptions

        def sem_janela() -> Any:
            o = opcoes()
            o.add_argument("--headless=new")
            return o

        p = mock.patch.object(browser, "ChromeOptions", sem_janela)
        p.start()
        self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.bruta, self.saida = Path(tmp.name) / "brutos", Path(tmp.name) / "saida"
        self.srv = ProjudiFalso().__enter__()
        self.addCleanup(self.srv.__exit__)
        self.sessao = SessaoNavegador()
        self.addCleanup(self.sessao.encerrar)
        self.eventos: list[tuple[str, Any]] = []

    def _rodar(self, numeros: list[str], **kw: Any) -> dict[str, dict[str, Any]]:
        confirmar = threading.Event()

        def ao_evento(tipo: str, dado: Any) -> None:
            self.eventos.append((tipo, dado))
            if tipo == "aguardando_login":
                confirmar.set()

        kw.setdefault("serventia", SERVENTIA)
        r = executar_captura(
            numeros, pasta_bruta=self.bruta, pasta_saida=self.saida, confirmacao_login=confirmar,
            on_evento=ao_evento, base_url=self.srv.url, sessao=self.sessao, **kw,
        )
        return {i["numero"]: i for i in r}

    def _tipos(self) -> list[str]:
        return [t for t, _ in self.eventos]

    def test_lote_completo_e_sessao_reaproveitada(self) -> None:
        r = self._rodar(
            [NUM_OK, NUM_SEM_ACESSO, NUM_OUTRO, NUM_INEXISTENTE, NUM_PDF_TROCADO],
            pedir_acesso=True,
        )
        self.assertEqual(r[NUM_OK]["status"], "ok", r[NUM_OK]["erro"])
        self.assertTrue((self.bruta / f"{NUM_OK}.pdf").is_file())
        self.assertEqual(r[NUM_SEM_ACESSO]["status"], "sem_acesso")
        self.assertEqual(self.srv.pedidos_acesso, 1)
        # A busca devolveu outro processo: nada pode ser salvo com o número pedido
        self.assertEqual(r[NUM_OUTRO]["status"], "erro")
        self.assertFalse((self.bruta / f"{NUM_OUTRO}.pdf").exists())
        self.assertIn("não encontrado", r[NUM_INEXISTENTE]["erro"])
        # Capa certa, mas o PDF é de outro processo
        self.assertIn("é do processo", r[NUM_PDF_TROCADO]["erro"])
        self.assertFalse((self.bruta / f"{NUM_PDF_TROCADO}.pdf").exists())
        # Mantém o Volume 1, que já vinha marcado, com todos os arquivos
        for pedido in self.srv.downloads:
            self.assertEqual((pedido.get("todos"), pedido.get("myradio")), ("on", "1"))
        self.assertEqual([p.name for p in self.bruta.glob(".baixando_*")], [])
        self.assertEqual(len(self.sessao.driver.window_handles), 1)

        # Segundo lote: mesmo Chrome, sem novo login, outra pasta
        self.bruta = self.bruta.parent / "outra"
        self.eventos.clear()
        r = self._rodar([NUM_OK])
        self.assertEqual(r[NUM_OK]["status"], "ok", r[NUM_OK]["erro"])
        self.assertTrue((self.bruta / f"{NUM_OK}.pdf").is_file())
        self.assertNotIn("aguardando_login", self._tipos())
        self.assertEqual(self.srv.logins, 1)

    def test_sessao_expirada_pede_login_e_continua(self) -> None:
        self.srv.expirar_na_busca = 1
        r = self._rodar([NUM_OK])
        self.assertEqual(r[NUM_OK]["status"], "ok", r[NUM_OK]["erro"])
        self.assertEqual(self._tipos().count("aguardando_login"), 2)

    def test_serventia_errada_nao_perde_o_login(self) -> None:
        self._rodar([NUM_OK], serventia="Nao Existe")
        self.assertIn(("erro", ""), [(t, (d or {}).get("numero")) for t, d in self.eventos if t == "erro"])
        self.assertTrue(self.sessao.viva())
        self.eventos.clear()
        self.assertEqual(self._rodar([NUM_OK])[NUM_OK]["status"], "ok")
        self.assertNotIn("aguardando_login", self._tipos())

    def test_parar_no_meio_do_download(self) -> None:
        parar = threading.Event()

        def vigiar() -> None:
            while not self.srv.downloads:
                time.sleep(0.1)
            time.sleep(1.5)
            parar.set()

        threading.Thread(target=vigiar, daemon=True).start()
        r = self._rodar([NUM_LENTO, NUM_OK], cancelar=parar.is_set)
        self.assertEqual(r[NUM_LENTO]["status"], "cancelado")
        self.assertNotIn(NUM_OK, r)
        self.assertNotIn("erro", self._tipos())
        # O download atrasado não pode ser confundido com o próximo processo
        r = self._rodar([NUM_OK])
        self.assertEqual(r[NUM_OK]["status"], "ok", r[NUM_OK]["erro"])


if __name__ == "__main__":
    unittest.main()
