"""Busca e abertura de processo no Projudi (BuscaProcesso?PaginaAtual=4)."""

from __future__ import annotations

import logging
import time

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC

from projudi.constantes import (
    BASE_URL,
    TEMPO_BUSCA_CAPA_SEGUNDOS,
    TEMPO_PAGINA_SEGUNDOS,
    URL_BUSCA_PROCESSO,
)
from projudi.acesso import sem_acesso
from projudi.excecoes import ProcessoDivergente, SemAcesso
from projudi.util import achar_cnjs, clicar, espera, ir_para, mesmo_processo, preencher, tentar

logger = logging.getLogger(__name__)

_CHAVE_ABERTA = (By.ID, "span_proc_numero")
_CAMPO_NUMERO = (By.ID, "ProcessoNumero")
_CAMPO_NUMERO_ALT = (By.ID, "numeroProcesso")


def ir_para_busca(driver: WebDriver, base_url: str = BASE_URL) -> None:
    """Navega até a tela de busca de processo."""
    url = f"{base_url.rstrip('/')}/{URL_BUSCA_PROCESSO}"
    tentar(
        lambda: ir_para(driver, url, _CAMPO_NUMERO, TEMPO_PAGINA_SEGUNDOS)
    )
    logger.info("Tela de busca de processo aberta.")


def _localizar_campo_numero(driver: WebDriver):
    wait = espera(driver, TEMPO_PAGINA_SEGUNDOS)
    try:
        return wait.until(EC.element_to_be_clickable(_CAMPO_NUMERO))
    except TimeoutException:
        return wait.until(EC.element_to_be_clickable(_CAMPO_NUMERO_ALT))


def _limpar_filtros(driver: WebDriver) -> None:
    for nome in ("imaLimparProcessoStatus", "imaLimparServentia"):
        for by, sel in (
            (By.NAME, nome),
            (By.ID, nome),
        ):
            els = driver.find_elements(by, sel)
            if not els:
                continue
            try:
                if els[0].is_displayed():
                    clicar(driver, els[0])
                    logger.info("Filtro limpo: %s", nome)
            except Exception:  # noqa: BLE001
                logger.debug("Não foi possível limpar %s", nome)
            break


def capa_aberta(driver: WebDriver, timeout: float = TEMPO_BUSCA_CAPA_SEGUNDOS) -> bool:
    try:
        espera(driver, timeout).until(EC.visibility_of_element_located(_CHAVE_ABERTA))
    except TimeoutException:
        return False
    return True


def numero_da_capa(driver: WebDriver) -> str:
    """Número exibido na capa aberta ('' se não houver)."""
    spans = driver.find_elements(*_CHAVE_ABERTA)
    texto = (spans[0].text or "").strip() if spans else ""
    cnjs = achar_cnjs(texto)
    return cnjs[0] if cnjs else texto


def conferir_capa(driver: WebDriver, numero: str) -> None:
    """Garante que a capa aberta é a do processo pedido.

    Sem esta conferência, um resultado errado da busca seria baixado e salvo
    com o número solicitado.
    """
    na_tela = numero_da_capa(driver)
    igual = mesmo_processo(na_tela, numero)
    if igual is False:
        raise ProcessoDivergente(
            f"O Projudi abriu o processo {na_tela}, e não o {numero}. Nada foi baixado."
        )
    if igual is None:
        logger.warning("Não foi possível conferir o número da capa (%r).", na_tela)


def _aguardar_resultado(driver: WebDriver, timeout: float = TEMPO_BUSCA_CAPA_SEGUNDOS) -> bool:
    """True quando a capa abre. Levanta SemAcesso assim que a tela disser isso."""
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if capa_aberta(driver, timeout=0.5):
            return True
        if sem_acesso(driver):
            raise SemAcesso("Sem acesso ao processo.")
    return False


def _clicar_primeiro_resultado(driver: WebDriver) -> bool:
    """Se a busca listar resultados (duplicados), tenta abrir o primeiro link."""
    seletores = (
        "a[href*='Id_Processo=']",
        "a[href*='BuscaProcesso?Id']",
        "#Tabela tbody a[href*='Processo']",
        "table.Tabela tbody a[href*='Processo']",
    )
    for sel in seletores:
        links = driver.find_elements(By.CSS_SELECTOR, sel)
        for link in links:
            try:
                if not link.is_displayed():
                    continue
                href = link.get_attribute("href") or ""
                if "BuscaProcesso" not in href and "Id_Processo" not in href:
                    continue
                logger.info("Abrindo processo pelo link da lista de resultados.")
                clicar(driver, link)
                return _aguardar_resultado(driver)
            except SemAcesso:
                raise
            except Exception:  # noqa: BLE001
                continue
    return False


def buscar_e_abrir_processo(
    driver: WebDriver,
    numero: str,
    base_url: str = BASE_URL,
) -> None:
    """Busca o número e confirma a capa (#span_proc_numero).

    Raises:
        LookupError: processo não encontrado / capa não abriu.
        SemAcesso: o Projudi informou falta de permissão.
        ProcessoDivergente: a capa aberta é de outro processo.
        RuntimeError: falha de navegação.
    """
    numero = (numero or "").strip()
    if not numero:
        raise ValueError("Número de processo vazio.")

    ir_para_busca(driver, base_url)
    wait = espera(driver, TEMPO_PAGINA_SEGUNDOS)
    campo = _localizar_campo_numero(driver)
    preencher(driver, campo, numero)
    _limpar_filtros(driver)

    # Botão buscar
    botao = None
    for loc in ((By.ID, "btnBuscar"), (By.NAME, "btnBuscar"), (By.CSS_SELECTOR, "input#btnBuscar")):
        achados = driver.find_elements(*loc)
        if achados:
            botao = achados[0]
            break
    if botao is None:
        botao = wait.until(EC.element_to_be_clickable((By.ID, "btnBuscar")))
    clicar(driver, botao)

    time.sleep(0.15)  # breve estabilização pós-submit (não é sync principal)
    if _aguardar_resultado(driver):
        conferir_capa(driver, numero)
        logger.info("Capa do processo %s aberta.", numero)
        return

    if _clicar_primeiro_resultado(driver):
        conferir_capa(driver, numero)
        logger.info("Capa do processo %s aberta pela lista.", numero)
        return

    raise LookupError(
        f"Processo {numero} não encontrado: a capa não abriu no Projudi. "
        "Confira o número e se a serventia tem acesso a ele."
    )
