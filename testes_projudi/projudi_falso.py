"""Projudi falso, só em 127.0.0.1, para testar a captura ponta a ponta.

Imita a estrutura que a automação usa (ids, iframe da lista de serventias,
popup de GerarPDF). Todos os números e textos são fictícios.
"""

from __future__ import annotations

import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from coleta.pdf_io import criar_pdf_sintetico
from testes_coleta.helpers import rodape

SERVENTIA = "Serventia Ficticia de Testes"
NUM_OK = "0000001-88.2099.8.09.0001"
NUM_SEM_ACESSO = "0000002-73.2099.8.09.0001"
NUM_OUTRO = "0000003-58.2099.8.09.0001"  # a busca devolve a capa de NUM_OK
NUM_INEXISTENTE = "0000004-43.2099.8.09.0001"
NUM_PDF_TROCADO = "0000005-28.2099.8.09.0001"  # capa certa, PDF de NUM_OK
NUM_LENTO = "0000006-13.2099.8.09.0001"  # download nunca termina


_LOGIN = (
    "<form id=formLogOnCorporativo action=/entrar>"
    "<button type=submit>Acesso Corporativo</button></form>"
)


def _html(corpo: str) -> bytes:
    return f"<!doctype html><meta charset=utf-8><body>{corpo}</body>".encode("utf-8")


def _pdf(numero: str) -> bytes:
    with tempfile.TemporaryDirectory() as pasta:
        destino = criar_pdf_sintetico(
            Path(pasta) / "a.pdf",
            [
                f"1. Dados Processo\nNº do Processo: {numero}\nFase Processual: Teste\n",
                "Peticao inicial de teste com pedido e valor R$ 2.000,00 em 15/03/2099.\n"
                f"Texto corrido suficiente para nao ser so imagem.\n\n"
                f"{rodape(numero, 1, 'Juntada de Peticao', 'inicial.pdf')}",
            ],
        )
        return destino.read_bytes()


class _Handler(BaseHTTPRequestHandler):
    server: "ProjudiFalso"

    def log_message(self, *_args: object) -> None:
        pass

    def _enviar(self, corpo: bytes, tipo: str = "text/html; charset=utf-8", **extra: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        for k, v in extra.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.server.acessos.append(self.path)
        if url.path == "/":
            self._enviar(_html(_LOGIN))
        elif url.path == "/entrar":
            self.server.logins += 1
            self._enviar(_html("<h1>Autenticado</h1>"))
        elif url.path == "/Usuario" and q.get("PaginaAtual") == "9":
            self._enviar(_html("<iframe id=Principal src=/lista width=900 height=400></iframe>"))
        elif url.path == "/lista":
            self._enviar(
                _html(
                    "<h2>Serventias Disponíveis</h2>"
                    + "".join(
                        f"<fieldset><legend class=formEdicaoLegenda>{n} - GO</legend>"
                        f"<a target=_top href='/Usuario?PaginaAtual=7&i={i}'>Analista</a></fieldset>"
                        for i, n in enumerate((SERVENTIA, "Outra Serventia"))
                    )
                )
            )
        elif url.path == "/Usuario":
            self._enviar(_html("<h1>Inicio</h1>"))
        elif url.path == "/BuscaProcesso" and q.get("PaginaAtual") == "4":
            self._enviar(
                _html(
                    "<form action=/BuscaProcesso><input type=hidden name=PaginaAtual value=2>"
                    "<input id=ProcessoNumero name=ProcessoNumero>"
                    "<script>var msg='Usuário sem acesso ao menu';</script>"
                    "<input type=submit id=btnBuscar value=Buscar></form>"
                )
            )
        elif url.path == "/BuscaProcesso" and self.server.expirar_na_busca > 0:
            self.server.expirar_na_busca -= 1
            self._enviar(_html(_LOGIN))
        elif url.path == "/BuscaProcesso":
            self._busca(q.get("ProcessoNumero", ""))
        elif url.path == "/pedido":
            self.server.pedidos_acesso += 1
            self._enviar(_html("<div class=mensagem>Pedido registrado</div>"))
        elif url.path == "/PdfServico/GerarPDF":
            n = q.get("n", "")
            self._enviar(
                _html(
                    "<form action=/baixar id=formListaArquivos>"
                    f"<input type=hidden name=n value='{n}'>"
                    "<input type=checkbox id=todos name=todos>"
                    "<input type=radio name=myradio value=1 checked>"
                    "<input type=radio name=myradio value=2>"
                    "<button id=operacao name=operacao value=GerarPDF>Gerar Processo em PDF</button>"
                    "</form>"
                )
            )
        elif url.path == "/baixar":
            self.server.downloads.append(q)
            n = q.get("n", "")
            if n == NUM_LENTO:
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", "9999999")
                self.send_header("Content-Disposition", "attachment; filename=Report1.pdf")
                self.end_headers()
                try:
                    while not self.server.encerrar.is_set():
                        self.wfile.write(b"%PDF-1.4 " * 200)
                        time.sleep(0.2)
                except OSError:
                    pass
                return
            corpo = _pdf(NUM_OK if n == NUM_PDF_TROCADO else n)
            self._enviar(
                corpo, "application/pdf", Content_Disposition="attachment; filename=Report1.pdf"
            )
        else:
            self.send_error(404)

    def _busca(self, numero: str) -> None:
        if numero == NUM_SEM_ACESSO:
            self._enviar(
                _html(
                    "<div class=mensagem>Você não possui acesso a este processo.</div>"
                    "<a href=/pedido>Solicitar acesso</a>"
                )
            )
            return
        if numero == NUM_INEXISTENTE:
            self._enviar(_html("<p>Nenhum registro encontrado.</p>"))
            return
        capa = NUM_OK if numero == NUM_OUTRO else numero
        self._enviar(
            _html(
                f"<span id=span_proc_numero>{capa}</span> "
                f"<a href='#' onclick=\"window.open('/PdfServico/GerarPDF?n={capa}')\">"
                "Baixar processo</a>"
            )
        )


class ProjudiFalso(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.acessos: list[str] = []
        self.downloads: list[dict[str, str]] = []
        self.logins = 0
        self.expirar_na_busca = 0  # quantas buscas devolvem a tela de login
        self.pedidos_acesso = 0
        self.encerrar = threading.Event()

    def handle_error(self, *_args: object) -> None:
        """O Chrome derruba conexões ao fechar; não interessa ao teste."""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self) -> "ProjudiFalso":
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.encerrar.set()
        self.shutdown()
        self.server_close()
