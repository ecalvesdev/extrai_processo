"""Fluxo em lote: login → serventia → busca → (acesso?) → download → preprocessar."""

from __future__ import annotations

import logging
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from projudi.acesso import pedir_acesso as solicitar_acesso
from projudi.acesso import sem_acesso, texto_indica_sem_acesso
from projudi.browser import configurar_driver, definir_pasta_download, encerrar_driver
from projudi.busca import buscar_e_abrir_processo, capa_aberta, conferir_capa, ir_para_busca
from projudi.constantes import BASE_URL
from projudi.download_pdf import baixar_pdf_completo, limpar_downloads_interrompidos
from projudi.excecoes import CapturaCancelada, ProcessoDivergente, SemAcesso, SessaoExpirada
from projudi.login import ir_para_serventias, login_corporativo, na_tela_de_login
from projudi.serventia import selecionar_serventia
from projudi.util import mesmo_processo, navegador_vivo, parse_lista_processos

logger = logging.getLogger(__name__)

EventoCb = Callable[[str, Any], None]
CancelarCb = Callable[[], bool]
PausadoCb = Callable[[], bool]


def _emitir(on_evento: EventoCb | None, tipo: str, dado: Any = None) -> None:
    if on_evento is None:
        return
    try:
        on_evento(tipo, dado)
    except Exception:  # noqa: BLE001
        logger.debug("Falha no callback on_evento(%s)", tipo, exc_info=True)


def _log(on_evento: EventoCb | None, msg: str) -> None:
    logger.info("%s", msg)
    _emitir(on_evento, "log", msg)


def _respeitar_pausa(
    *,
    cancelar: CancelarCb | None,
    pausado: PausadoCb | None,
    on_evento: EventoCb | None,
) -> bool:
    """Bloqueia enquanto pausado. Retorna True se deve abortar (cancelado)."""
    avisou = False
    while pausado and pausado():
        if cancelar and cancelar():
            return True
        if not avisou:
            _log(on_evento, "Pausado — clique em Continuar para retomar.")
            _emitir(on_evento, "pausado", True)
            avisou = True
        time.sleep(0.35)
    if avisou:
        _log(on_evento, "Retomando…")
        _emitir(on_evento, "pausado", False)
    if cancelar and cancelar():
        return True
    return False


class SessaoNavegador:
    """Guarda o Chrome entre lotes, para não repetir login e autenticador."""

    def __init__(self) -> None:
        self.driver: Any = None

    def viva(self) -> bool:
        return self.driver is not None and navegador_vivo(self.driver)

    def encerrar(self) -> None:
        driver, self.driver = self.driver, None
        encerrar_driver(driver)


def _conferir_pdf(pdf: Path, numero: str) -> None:
    """Recusa o PDF que declara ser de outro processo."""
    import preprocessar

    encontrados = preprocessar.numeros_no_inicio_do_pdf(pdf)
    if not encontrados or any(mesmo_processo(n, numero) for n in encontrados):
        return
    separado = pdf.with_name(f"{pdf.stem}_DIVERGENTE.pdf")
    pdf.replace(separado)
    raise ProcessoDivergente(
        f"O PDF baixado é do processo {encontrados[0]}, e não do {numero}. "
        f"Foi separado como {separado.name}."
    )


def _primeira_linha(exc: BaseException) -> str:
    texto = str(exc).strip()
    return texto.splitlines()[0] if texto else type(exc).__name__


class _Captura:
    """Estado de um lote. Um método por etapa do fluxo."""

    def __init__(
        self,
        *,
        sessao: SessaoNavegador,
        serventia: str,
        pasta_bruta: Path,
        pasta_saida: Path,
        pedir_acesso: bool,
        cancelar: CancelarCb | None,
        pausado: PausadoCb | None,
        confirmacao_login: threading.Event,
        on_evento: EventoCb | None,
        preprocessar_fn: Callable[[Path, Path], dict[str, Any]],
        conferir_pdf: bool,
        base_url: str,
    ) -> None:
        self.sessao = sessao
        self.serventia = serventia
        self.pasta_bruta = pasta_bruta
        self.pasta_saida = pasta_saida
        self.pedir_acesso = pedir_acesso
        self.cancelar = cancelar
        self.pausado = pausado
        self.confirmacao_login = confirmacao_login
        self.on_evento = on_evento
        self.preprocessar_fn = preprocessar_fn
        self.conferir_pdf = conferir_pdf
        self.base_url = base_url

    def log(self, msg: str) -> None:
        _log(self.on_evento, msg)

    def emitir(self, tipo: str, dado: Any = None) -> None:
        _emitir(self.on_evento, tipo, dado)

    def ponto_de_parada(self) -> None:
        """Respeita a pausa; levanta CapturaCancelada se o usuário parou."""
        if _respeitar_pausa(
            cancelar=self.cancelar, pausado=self.pausado, on_evento=self.on_evento
        ):
            raise CapturaCancelada("Parado pelo usuário.")

    # ------------------------------------------------------------- preparação
    def entrar(self) -> None:
        """Deixa o Chrome logado, na serventia certa e na tela de busca."""
        if self.sessao.viva():
            self.log("Reaproveitando o Chrome já aberto...")
            definir_pasta_download(self.sessao.driver, self.pasta_bruta)
            logado = ir_para_serventias(self.sessao.driver, base_url=self.base_url)
        else:
            self.sessao.encerrar()
            self.log("Abrindo Chrome...")
            self.sessao.driver = configurar_driver(self.pasta_bruta)
            logado = False
        if logado:
            self.log("Login ainda válido: não é preciso entrar de novo.")
        else:
            self._login()
        self.emitir("login_ok")
        self._escolher_serventia()

    def _login(self) -> None:
        self.log("Aguardando você fazer o login e clicar em «Já fiz o login»…")
        login_corporativo(
            self.sessao.driver,
            base_url=self.base_url,
            confirmacao_login=self.confirmacao_login,
            cancelar=self.cancelar,
            on_log=self.log,
            on_aguardando=lambda: self.emitir("aguardando_login"),
        )

    def _escolher_serventia(self) -> None:
        self.log(f"Selecionando serventia: {self.serventia}")
        cargo = selecionar_serventia(
            self.sessao.driver, self.serventia, base_url=self.base_url
        )
        self.log(f"Serventia selecionada (cargo: {cargo}). Indo à busca...")
        ir_para_busca(self.sessao.driver, base_url=self.base_url)

    # ------------------------------------------------------------ um processo
    def processar(self, numero: str, item: dict[str, Any]) -> None:
        driver = self.sessao.driver
        if not navegador_vivo(driver):
            raise RuntimeError("O Chrome foi fechado.")
        try:
            buscar_e_abrir_processo(driver, numero, base_url=self.base_url)
            self.ponto_de_parada()
            if sem_acesso(driver):
                raise SemAcesso("Sem acesso ao processo.")
        except SemAcesso:
            self._tratar_sem_acesso(numero, item)
        except Exception:
            if navegador_vivo(driver) and na_tela_de_login(driver):
                raise SessaoExpirada("A sessão do Projudi expirou.") from None
            raise

        self.ponto_de_parada()
        pdf = baixar_pdf_completo(
            driver,
            self.pasta_bruta,
            numero,
            cancelar=self.cancelar,
            pausado=self.pausado,
            on_log=self.log,
        )
        item["pdf"] = str(pdf)
        self.emitir("pdf_baixado", {"numero": numero, "path": str(pdf)})
        self.log(f"PDF baixado: {pdf.name}")
        if self.conferir_pdf:
            _conferir_pdf(pdf, numero)
        self.log(f"Pré-processando {pdf.name}...")
        try:
            resumo = self.preprocessar_fn(pdf, self.pasta_saida)
        except Exception as exc:
            logger.error("Pré-processamento falhou:\n%s", traceback.format_exc())
            raise RuntimeError(
                f"PDF baixado ({pdf.name}), mas o resumo falhou: {_primeira_linha(exc)}"
            ) from exc
        item["resumo"] = resumo
        item["ok"] = True
        item["status"] = "ok"
        dado = {"numero": numero, "resumo": resumo, "pdf": str(pdf)}
        self.emitir("sucesso", dado)
        self.emitir("resumo", dado)
        self.log(f"Resumo OK: {resumo.get('processo', numero)}")

    def _tratar_sem_acesso(self, numero: str, item: dict[str, Any]) -> None:
        """Pede acesso se configurado. Retorna só se a capa ficou disponível."""
        if not self.pedir_acesso:
            raise SemAcesso("Sem acesso ao processo.")
        driver = self.sessao.driver
        item["acesso_pedido"] = solicitar_acesso(driver)
        if not item["acesso_pedido"]:
            raise SemAcesso("Sem acesso, e não achei na tela como pedir acesso.")
        self.log(f"{numero}: pedido de acesso enviado.")
        if capa_aberta(driver, timeout=3) and not sem_acesso(driver):
            conferir_capa(driver, numero)
            return
        raise SemAcesso("Sem acesso. O pedido foi enviado; tente de novo após o deferimento.")

    def voltar_para_busca(self) -> None:
        driver = self.sessao.driver
        if driver is None or not navegador_vivo(driver):
            return
        try:
            ir_para_busca(driver, base_url=self.base_url)
        except Exception as exc:  # noqa: BLE001
            self.log(f"Aviso: não voltou à busca ({_primeira_linha(exc)}).")

    # -------------------------------------------------------------------- lote
    def lote(self, numeros: list[str], resultados: list[dict[str, Any]]) -> None:
        total = len(numeros)
        for i, numero in enumerate(numeros, start=1):
            self.ponto_de_parada()
            self.emitir("inicio_processo", {"indice": i - 1, "total": total, "numero": numero})
            self.log(f"[{i}/{total}] Abrindo processo {numero}...")
            item: dict[str, Any] = {
                "numero": numero,
                "ok": False,
                "status": "erro",
                "pdf": None,
                "resumo": None,
                "erro": None,
                "acesso_pedido": False,
                "pulado_sem_acesso": False,
            }
            resultados.append(item)
            try:
                try:
                    self.processar(numero, item)
                except SessaoExpirada:
                    self.log("A sessão do Projudi expirou. Faça o login de novo para continuar.")
                    self._login()
                    self.emitir("login_ok")
                    self._escolher_serventia()
                    self.processar(numero, item)
            except CapturaCancelada as exc:
                item["status"] = "cancelado"
                item["erro"] = str(exc)
                raise
            except Exception as exc:  # noqa: BLE001
                self._registrar_falha(numero, item, exc)
                if not navegador_vivo(self.sessao.driver):
                    raise RuntimeError("O Chrome foi fechado; o lote foi interrompido.") from exc
            finally:
                # Também após cancelar: deixa a sessão pronta para o próximo lote.
                self.voltar_para_busca()

    def _registrar_falha(self, numero: str, item: dict[str, Any], exc: Exception) -> None:
        msg = _primeira_linha(exc)
        item["erro"] = msg
        if isinstance(exc, SemAcesso) or texto_indica_sem_acesso(msg):
            item["status"] = "sem_acesso"
            item["pulado_sem_acesso"] = True
            self.log(f"{numero}: {msg}")
            self.emitir("sem_acesso", {"numero": numero, "mensagem": msg})
            return
        logger.debug("%s falhou:\n%s", numero, traceback.format_exc())
        self.log(f"ERRO em {numero}: {msg}")
        self.emitir("erro", {"numero": numero, "mensagem": msg, "pdf": item["pdf"]})


def _normalizar_numeros(numeros: list[str]) -> list[str]:
    """Remove vazios e repetidos; aceita texto multilinha passado por engano."""
    return parse_lista_processos("\n".join(n or "" for n in numeros))


def executar_captura(
    numeros: list[str],
    *,
    serventia: str,
    pasta_bruta: Path,
    pasta_saida: Path,
    pedir_acesso: bool = False,
    cancelar: CancelarCb | None = None,
    pausado: PausadoCb | None = None,
    confirmacao_login: threading.Event | None = None,
    on_evento: EventoCb | None = None,
    preprocessar_fn: Callable[[Path, Path], dict[str, Any]] | None = None,
    base_url: str = BASE_URL,
    sessao: SessaoNavegador | None = None,
) -> list[dict[str, Any]]:
    """Captura PDFs no Projudi e roda o pré-processador em cada um.

    Eventos: log, aguardando_login, login_ok, inicio_processo, pdf_baixado,
    pausado, sucesso, resumo, sem_acesso, erro, fim. Um «erro» com numero vazio
    significa que o lote inteiro parou.

    Login sem timeout: o painel sinaliza via `confirmacao_login.set()`.

    Com `sessao`, o Chrome fica aberto para o próximo lote e quem chamou deve
    encerrá-lo. Sem `sessao`, o Chrome só é fechado se o lote falhar.
    """
    sessao_externa = sessao is not None
    sessao = sessao or SessaoNavegador()
    if preprocessar_fn is None:
        import preprocessar

        preprocessar_fn = preprocessar.processar_pdf
        conferir_pdf = True
    else:
        conferir_pdf = False

    numeros = _normalizar_numeros(numeros)
    resultados: list[dict[str, Any]] = []

    if not numeros:
        _log(on_evento, "Nenhum número de processo informado.")
        _emitir(on_evento, "fim", resultados)
        return resultados
    if not (serventia or "").strip():
        _emitir(on_evento, "erro", {"numero": "", "mensagem": "Serventia não informada."})
        _emitir(on_evento, "fim", resultados)
        return resultados

    try:
        pasta_bruta = Path(pasta_bruta)
        pasta_saida = Path(pasta_saida)
        pasta_bruta.mkdir(parents=True, exist_ok=True)
        pasta_saida.mkdir(parents=True, exist_ok=True)
        limpar_downloads_interrompidos(pasta_bruta)
        captura = _Captura(
            sessao=sessao,
            serventia=serventia.strip(),
            pasta_bruta=pasta_bruta,
            pasta_saida=pasta_saida,
            pedir_acesso=pedir_acesso,
            cancelar=cancelar,
            pausado=pausado,
            confirmacao_login=confirmacao_login or threading.Event(),
            on_evento=on_evento,
            preprocessar_fn=preprocessar_fn,
            conferir_pdf=conferir_pdf,
            base_url=base_url,
        )
        captura.entrar()
        captura.lote(numeros, resultados)
        limpar_downloads_interrompidos(pasta_bruta)
        _log(on_evento, "Lote encerrado. O Chrome continua aberto.")
    except CapturaCancelada:
        _log(on_evento, "Parado pelo usuário.")
    except Exception as exc:  # noqa: BLE001
        msg = _primeira_linha(exc)
        logger.error("Falha na captura:\n%s", traceback.format_exc())
        _log(on_evento, f"Falha na captura: {msg}")
        _emitir(on_evento, "erro", {"numero": "", "mensagem": msg})
        if not sessao_externa:
            sessao.encerrar()
            _log(on_evento, "Chrome fechado após a falha.")
    finally:
        _emitir(on_evento, "fim", resultados)

    return resultados
