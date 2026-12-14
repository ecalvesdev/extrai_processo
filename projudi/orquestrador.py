"""Fluxo em lote: login → serventia → busca → (acesso?) → download → preprocessar."""

from __future__ import annotations

import logging
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from projudi.acesso import pedir_acesso as solicitar_acesso
from projudi.acesso import sem_acesso
from projudi.browser import configurar_driver
from projudi.busca import buscar_e_abrir_processo, capa_aberta, ir_para_busca
from projudi.constantes import BASE_URL
from projudi.download_pdf import baixar_pdf_completo
from projudi.login import login_corporativo
from projudi.serventia import selecionar_serventia
from projudi.util import navegador_vivo, parse_lista_processos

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
) -> list[dict[str, Any]]:
    """Captura PDFs no Projudi e, se possível, roda o pré-processador.

    Eventos: log, aguardando_login, login_ok, inicio_processo, pdf_baixado,
    pausado, resumo, erro, fim.
    Login sem timeout: o painel sinaliza via `confirmacao_login.set()`.
    Não fecha o browser no sucesso. Em falha total do login, faz quit.
    """
    if confirmacao_login is None:
        confirmacao_login = threading.Event()
    if preprocessar_fn is None:
        import preprocessar

        preprocessar_fn = preprocessar.processar_pdf

    # Aceita também texto multilinha passado por engano
    if len(numeros) == 1 and "\n" in numeros[0]:
        numeros = parse_lista_processos(numeros[0])
    else:
        limpos: list[str] = []
        vistos: set[str] = set()
        for n in numeros:
            n = (n or "").strip()
            if not n:
                continue
            chave = "".join(c for c in n if c.isdigit())
            if not chave or chave in vistos:
                continue
            vistos.add(chave)
            limpos.append(n)
        numeros = limpos

    resultados: list[dict[str, Any]] = []
    pasta_bruta = Path(pasta_bruta)
    pasta_saida = Path(pasta_saida)
    pasta_bruta.mkdir(parents=True, exist_ok=True)
    pasta_saida.mkdir(parents=True, exist_ok=True)

    if not numeros:
        _log(on_evento, "Nenhum número de processo informado.")
        _emitir(on_evento, "fim", resultados)
        return resultados

    if not (serventia or "").strip():
        msg = "Serventia não informada."
        _emitir(on_evento, "erro", {"numero": "", "mensagem": msg})
        _emitir(on_evento, "fim", resultados)
        return resultados

    driver = None
    falha_login = False
    try:
        _log(on_evento, "Abrindo Chrome...")
        driver = configurar_driver(pasta_bruta)
        _emitir(on_evento, "aguardando_login", None)
        _log(on_evento, "Aguardando você fazer o login e clicar em «Já fiz o login»…")
        login_corporativo(
            driver,
            base_url=base_url,
            confirmacao_login=confirmacao_login,
            cancelar=cancelar,
            on_log=lambda m: _log(on_evento, m),
        )
        _emitir(on_evento, "login_ok", None)
        _log(on_evento, f"Selecionando serventia: {serventia}")
        try:
            cargo = selecionar_serventia(driver, serventia, base_url=base_url)
        except Exception as exc:  # noqa: BLE001
            _log(on_evento, f"Falha ao selecionar serventia: {exc}")
            raise
        _log(on_evento, f"Serventia selecionada (cargo: {cargo}). Indo à busca...")
        ir_para_busca(driver, base_url=base_url)

        total = len(numeros)
        for i, numero in enumerate(numeros, start=1):
            if _respeitar_pausa(cancelar=cancelar, pausado=pausado, on_evento=on_evento):
                _log(on_evento, "Parado pelo usuário.")
                break
            if cancelar and cancelar():
                _log(on_evento, "Parado pelo usuário.")
                break

            _emitir(on_evento, "inicio_processo", {"indice": i - 1, "total": total, "numero": numero})
            _log(on_evento, f"[{i}/{total}] Abrindo processo {numero}...")
            item: dict[str, Any] = {
                "numero": numero,
                "ok": False,
                "pdf": None,
                "resumo": None,
                "erro": None,
                "acesso_pedido": False,
                "pulado_sem_acesso": False,
            }
            try:
                if not navegador_vivo(driver):
                    raise RuntimeError("Navegador indisponível.")

                buscar_e_abrir_processo(driver, numero, base_url=base_url)

                if _respeitar_pausa(cancelar=cancelar, pausado=pausado, on_evento=on_evento):
                    item["erro"] = "Parado pelo usuário."
                    resultados.append(item)
                    break

                pode_baixar = True
                if sem_acesso(driver):
                    pode_baixar = False
                    if pedir_acesso:
                        ok_pedido = solicitar_acesso(driver)
                        item["acesso_pedido"] = ok_pedido
                        _log(
                            on_evento,
                            f"[{i}/{total}] {numero}: pedido de acesso "
                            f"{'enviado' if ok_pedido else 'não encontrado'}.",
                        )
                        if ok_pedido and capa_aberta(driver, timeout=3):
                            pode_baixar = True
                        else:
                            item["erro"] = (
                                "Sem acesso (pedido enviado; deferimento não aguardado)."
                                if ok_pedido
                                else "Sem acesso e não foi possível pedir acesso."
                            )
                    else:
                        item["erro"] = "Sem acesso ao processo."

                    if not pode_baixar:
                        item["pulado_sem_acesso"] = True
                        _log(on_evento, f"[{i}/{total}] {numero}: sem acesso — pulado.")
                        _emitir(
                            on_evento,
                            "sem_acesso",
                            {"numero": numero, "mensagem": item["erro"]},
                        )

                if pode_baixar:
                    if _respeitar_pausa(cancelar=cancelar, pausado=pausado, on_evento=on_evento):
                        item["erro"] = "Parado pelo usuário."
                        resultados.append(item)
                        break
                    pdf = baixar_pdf_completo(
                        driver,
                        pasta_bruta,
                        numero,
                        cancelar=cancelar,
                        pausado=pausado,
                    )
                    item["pdf"] = str(pdf)
                    _emitir(on_evento, "pdf_baixado", {"numero": numero, "path": str(pdf)})
                    _log(on_evento, f"[{i}/{total}] PDF baixado: {pdf.name}")
                    _log(on_evento, f"[{i}/{total}] Pré-processando {pdf.name}...")
                    resumo = preprocessar_fn(pdf, pasta_saida)
                    item["resumo"] = resumo
                    item["ok"] = True
                    _emitir(
                        on_evento,
                        "sucesso",
                        {"numero": numero, "resumo": resumo, "pdf": str(pdf)},
                    )
                    _emitir(
                        on_evento,
                        "resumo",
                        {"numero": numero, "resumo": resumo, "pdf": pdf},
                    )
                    _log(
                        on_evento,
                        f"[{i}/{total}] Resumo OK: {resumo.get('processo', numero)}",
                    )

            except Exception as exc:  # noqa: BLE001
                msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
                item["erro"] = msg
                logger.error("[%d/%d] %s falhou: %s", i, total, numero, msg)
                logger.debug(traceback.format_exc())
                if "sem acesso" in msg.casefold() or "nao possui acesso" in msg.casefold():
                    item["pulado_sem_acesso"] = True
                    _emitir(on_evento, "sem_acesso", {"numero": numero, "mensagem": msg})
                else:
                    _emitir(on_evento, "erro", {"numero": numero, "mensagem": msg})
                _log(on_evento, f"[{i}/{total}] ERRO em {numero}: {msg}")
                if not navegador_vivo(driver):
                    _log(on_evento, "Navegador morto — interrompendo lote.")
                    resultados.append(item)
                    break
            finally:
                if driver is not None and navegador_vivo(driver):
                    try:
                        ir_para_busca(driver, base_url=base_url)
                        _log(on_evento, "Voltou à tela de busca de processo.")
                    except Exception as exc_busca:  # noqa: BLE001
                        _log(on_evento, f"Aviso: não voltou à busca ({exc_busca}).")
            resultados.append(item)

    except Exception as exc:  # noqa: BLE001
        falha_login = True
        msg = str(exc).strip() or type(exc).__name__
        _log(on_evento, f"Falha na captura: {msg}")
        _emitir(on_evento, "erro", {"numero": "", "mensagem": msg})
        logger.error("Falha total na captura:\n%s", traceback.format_exc())
    finally:
        if falha_login and driver is not None:
            try:
                driver.quit()
            except Exception:  # noqa: BLE001
                pass
            _log(on_evento, "Chrome fechado após falha de login/inicialização.")
        elif driver is not None:
            _log(on_evento, "Chrome permanece aberto (sucesso / fim do lote).")
        _emitir(on_evento, "fim", resultados)

    return resultados
