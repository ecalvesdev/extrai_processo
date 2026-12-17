"""Login no Projudi pelo Acesso Corporativo (manual).

O programa não digita usuário, senha nem o código do autenticador. Abre a
página, clica em Acesso Corporativo e espera o usuário sinalizar no painel
que o login terminou (sem timeout). Só então valida a tela de serventias.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from projudi.constantes import BASE_URL, URL_SERVENTIAS
from projudi.excecoes import CapturaCancelada
from projudi.util import normalizar_texto, transitorio

logger = logging.getLogger(__name__)

# O TJGO trocou o antigo input[value='Acesso Corporativo'] por <button>.
_CANDIDATOS_ACESSO_CORPORATIVO: tuple[tuple[str, str], ...] = (
    (By.CSS_SELECTOR, "#formLogOnCorporativo button[type='submit']"),
    (By.CSS_SELECTOR, "button.btn-login-alternativo"),
    (By.CSS_SELECTOR, "button[title='Acesso para servidores e magistrados']"),
    (By.XPATH, "//button[contains(normalize-space(.),'Acesso Corporativo')]"),
    (By.CSS_SELECTOR, "input[type='submit'][value='Acesso Corporativo']"),
    (By.XPATH, "//input[@type='submit' and contains(@value,'Corporativo')]"),
    (By.XPATH, "//*[self::button or self::input][contains(@value,'Corporativo') or contains(.,'Acesso Corporativo') or contains(@title,'servidores e magistrados')]"),
)

TEXTO_SERVENTIAS_DISPONIVEIS = "serventias disponiveis"

# Frames comuns do Projudi TJGO (corpo da página).
_SELETORES_FRAME_CORPO = (
    (By.ID, "Principal"),
    (By.NAME, "Principal"),
    (By.ID, "corpo"),
    (By.NAME, "corpo"),
    (By.ID, "mainFrame"),
    (By.NAME, "mainFrame"),
    (By.CSS_SELECTOR, "iframe#Principal"),
    (By.CSS_SELECTOR, "frame[name='Principal']"),
    (By.CSS_SELECTOR, "iframe[name='Principal']"),
)

CancelarCb = Callable[[], bool]
LogCb = Callable[[str], None]


def url_e_de_serventias(url: str | None) -> bool:
    """True quando a URL aponta para a seleção de serventias."""
    if not url:
        return False
    return URL_SERVENTIAS in url or "PaginaAtual=9" in url


def _default_content(driver: WebDriver) -> None:
    try:
        driver.switch_to.default_content()
    except WebDriverException:
        pass


def _legendas_serventia(driver: WebDriver) -> list:
    """Legendas dos fieldsets da lista de serventias no documento atual."""
    try:
        els = driver.find_elements(By.CSS_SELECTOR, "fieldset legend.formEdicaoLegenda")
        if els:
            return els
        return driver.find_elements(By.CSS_SELECTOR, "fieldset legend")
    except WebDriverException:
        return []


def contexto_tem_lista_serventias(driver: WebDriver) -> bool:
    """True só quando há fieldsets/legendas utilizáveis para seleção.

    URL sozinha NÃO basta: em frameset a URL do topo é PaginaAtual=9 e a
    lista fica dentro de um iframe.
    """
    legendas = _legendas_serventia(driver)
    if len(legendas) < 1:
        return False
    try:
        fonte = driver.page_source or ""
    except WebDriverException:
        fonte = ""
    if TEXTO_SERVENTIAS_DISPONIVEIS in normalizar_texto(fonte):
        return True
    try:
        links = driver.find_elements(By.CSS_SELECTOR, "fieldset a[href*='PaginaAtual=7']")
        if links:
            return True
    except WebDriverException:
        pass
    # Vários fieldsets com legenda já indicam a tela de perfis.
    return len(legendas) >= 2


def _tentar_frames_nomeados(driver: WebDriver) -> bool:
    """Entra em iframes conhecidos do Projudi se tiverem a lista."""
    for by, valor in _SELETORES_FRAME_CORPO:
        try:
            _default_content(driver)
            frames = driver.find_elements(by, valor)
            if not frames:
                continue
            driver.switch_to.frame(frames[0])
            if contexto_tem_lista_serventias(driver):
                logger.info("Lista de serventias no frame %s=%s", by, valor)
                return True
            # Um nível aninhado
            for sub in driver.find_elements(By.CSS_SELECTOR, "iframe, frame"):
                try:
                    driver.switch_to.frame(sub)
                    if contexto_tem_lista_serventias(driver):
                        logger.info("Lista de serventias em subframe de %s=%s", by, valor)
                        return True
                    driver.switch_to.parent_frame()
                except WebDriverException:
                    try:
                        driver.switch_to.parent_frame()
                    except WebDriverException:
                        _default_content(driver)
                        break
        except WebDriverException:
            continue
    _default_content(driver)
    return False


def _entrar_contexto_com_lista(driver: WebDriver, profundidade: int = 0, max_depth: int = 3) -> bool:
    """DFS nos frames até achar o documento com a lista de serventias."""
    if contexto_tem_lista_serventias(driver):
        return True
    if profundidade >= max_depth:
        return False
    try:
        frames = driver.find_elements(By.CSS_SELECTOR, "iframe, frame")
    except WebDriverException:
        return False
    for frame in frames:
        try:
            driver.switch_to.frame(frame)
        except WebDriverException:
            continue
        if _entrar_contexto_com_lista(driver, profundidade + 1, max_depth):
            return True
        try:
            driver.switch_to.parent_frame()
        except WebDriverException:
            _default_content(driver)
            return False
    return False


def garantir_contexto_serventias(driver: WebDriver) -> bool:
    """Deixa o driver no documento (topo ou iframe) onde a lista está."""
    try:
        _default_content(driver)
        if contexto_tem_lista_serventias(driver):
            return True
        if _tentar_frames_nomeados(driver):
            return True
        _default_content(driver)
        if _entrar_contexto_com_lista(driver):
            return True
        _default_content(driver)
        return False
    except WebDriverException as exc:
        if not transitorio(exc):
            raise
        logger.warning("Conexão oscilou ao localizar frame de serventias.")
        return False


def pagina_e_de_serventias(driver: WebDriver) -> bool:
    """True se URL ou DOM indicam a tela de serventias (com lista acessível)."""
    try:
        if garantir_contexto_serventias(driver):
            return True
        # URL no topo sem lista ainda carregada
        _default_content(driver)
        try:
            if url_e_de_serventias(driver.current_url):
                return False  # URL ok, mas lista ainda não — não confirma login
        except WebDriverException:
            pass
        return False
    except WebDriverException as exc:
        if not transitorio(exc):
            raise
        logger.warning("Conexão com o Chrome oscilou ao inspecionar serventias.")
        return False


def ir_para_serventias(driver: WebDriver, base_url: str = BASE_URL) -> bool:
    """Navega para Usuario?PaginaAtual=9 e entra no frame da lista."""
    _default_content(driver)
    url = f"{base_url.rstrip('/')}/{URL_SERVENTIAS}"
    logger.info("Abrindo %s", url)
    driver.get(url)
    try:
        WebDriverWait(driver, 20, poll_frequency=0.2).until(
            lambda d: garantir_contexto_serventias(d)
        )
        return True
    except Exception:  # noqa: BLE001
        return garantir_contexto_serventias(driver)


def listar_legendas_serventia(driver: WebDriver) -> list[str]:
    """Textos das legendas visíveis no contexto atual (para log/erro)."""
    saida: list[str] = []
    for el in _legendas_serventia(driver):
        try:
            texto = (el.get_attribute("textContent") or "").strip()
            texto = " ".join(texto.split())
            if texto:
                saida.append(texto)
        except WebDriverException:
            continue
    return saida


def na_tela_de_login(driver: WebDriver) -> bool:
    """True quando o Projudi está pedindo login (sessão nova ou expirada)."""
    try:
        _default_content(driver)
        return any(
            el.is_displayed()
            for by, sel in _CANDIDATOS_ACESSO_CORPORATIVO[:3]
            for el in driver.find_elements(by, sel)
        )
    except WebDriverException:
        return False


def _clicar_acesso_corporativo(
    driver: WebDriver, on_log: LogCb | None = None, cancelar: CancelarCb | None = None
) -> bool:
    """Tenta clicar no Acesso Corporativo. True se clicou; False se não achou."""

    def _log(msg: str) -> None:
        logger.info("%s", msg)
        if on_log:
            on_log(msg)

    WebDriverWait(driver, 40, poll_frequency=0.25).until(
        EC.presence_of_element_located((By.TAG_NAME, "body"))
    )
    # Página com strategy=none: dá um tempo extra ao formulário de login.
    fim = time.time() + 25
    while time.time() < fim:
        if cancelar and cancelar():
            raise CapturaCancelada("Parado pelo usuário.")
        for by, seletor in _CANDIDATOS_ACESSO_CORPORATIVO:
            try:
                els = driver.find_elements(by, seletor)
            except WebDriverException:
                continue
            for el in els:
                try:
                    if not el.is_displayed():
                        continue
                    driver.execute_script(
                        "arguments[0].scrollIntoView({block:'center'});", el
                    )
                    try:
                        el.click()
                    except Exception:  # noqa: BLE001
                        driver.execute_script("arguments[0].click();", el)
                    _log("Acesso Corporativo acionado.")
                    return True
                except Exception:  # noqa: BLE001
                    continue
        time.sleep(0.3)
    return False


def login_corporativo(
    driver: WebDriver,
    base_url: str = BASE_URL,
    *,
    confirmacao_login: threading.Event,
    cancelar: CancelarCb | None = None,
    on_log: LogCb | None = None,
    on_aguardando: Callable[[], None] | None = None,
) -> None:
    """Abre o Projudi, tenta Acesso Corporativo e espera o botão do painel.

    Sem timeout de login. Se o botão automático não aparecer, o usuário pode
    clicar manualmente no Chrome e depois em «Já fiz o login».
    """

    def _log(msg: str) -> None:
        logger.info("%s", msg)
        if on_log:
            on_log(msg)

    confirmacao_login.clear()

    _log("Abrindo o Projudi...")
    driver.get(f"{base_url.rstrip('/')}/")

    _log("Procurando «Acesso Corporativo» (botão atual do TJGO)...")
    if not _clicar_acesso_corporativo(driver, on_log=on_log, cancelar=cancelar):
        _log(
            "Não achei/cliquei automaticamente em «Acesso Corporativo». "
            "No Chrome, clique em «Acesso Corporativo» (ou «Acesso para "
            "servidores e magistrados») e faça o login. Depois use "
            "«Já fiz o login» no painel."
        )
    else:
        _log(
            "Faça o login no navegador (usuário, senha e autenticador). "
            "Quando a tela «Serventias Disponíveis» aparecer, clique em "
            "«Já fiz o login» no painel."
        )

    while True:
        # Avisa a cada volta: se a confirmação anterior falhou, o painel volta a pedir.
        if on_aguardando:
            on_aguardando()
        while not confirmacao_login.wait(timeout=0.25):
            if cancelar and cancelar():
                raise CapturaCancelada("Parado pelo usuário.")

        if cancelar and cancelar():
            raise CapturaCancelada("Parado pelo usuário.")

        confirmacao_login.clear()
        _log("Confirmação recebida — verificando página de serventias...")

        # Garante URL canônica e entra no frame da lista.
        if not garantir_contexto_serventias(driver):
            _log("Lista não encontrada no documento atual — abrindo Usuario?PaginaAtual=9…")
            if not ir_para_serventias(driver, base_url=base_url):
                _log(
                    "Ainda não reconheci a lista de serventias (fieldset). "
                    "Confirme a tela «Serventias Disponíveis» e clique de novo "
                    "em «Já fiz o login»."
                )
                continue

        n = len(listar_legendas_serventia(driver))
        _log(f"Login concluído: lista de serventias reconhecida ({n} perfil(is)).")
        return
