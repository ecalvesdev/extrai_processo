"""Detecção de falta de acesso e pedido opcional de acesso no Projudi."""

from __future__ import annotations

import logging
import re

from selenium.common.exceptions import NoAlertPresentException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from projudi.constantes import TEXTOS_SEM_ACESSO
from projudi.util import clicar, normalizar_texto, texto_elemento

logger = logging.getLogger(__name__)

# Exportado para testes unitários (detecção pura por texto).
PADROES_SEM_ACESSO_NORMALIZADOS: tuple[str, ...] = tuple(
    normalizar_texto(t) for t in TEXTOS_SEM_ACESSO
)


def texto_indica_sem_acesso(texto: str) -> bool:
    """True se o texto (página/alerta) indica ausência de permissão."""
    norm = normalizar_texto(texto)
    if not norm:
        return False
    return any(p in norm for p in PADROES_SEM_ACESSO_NORMALIZADOS if p)


def _texto_pagina(driver: WebDriver) -> str:
    """Só o texto VISÍVEL: scripts e mensagens ocultas geravam falso «sem acesso»."""
    try:
        body = driver.find_elements(By.TAG_NAME, "body")
        return (body[0].text or "") if body else ""
    except Exception:  # noqa: BLE001
        return ""


def _texto_alertas_visiveis(driver: WebDriver) -> str:
    partes: list[str] = []
    for sel in (
        ".alerta",
        ".mensagem",
        ".msgErro",
        "#mensagem",
        ".ui-dialog",
        ".modal-body",
        ".ui-widget-content",
    ):
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, sel):
                if el.is_displayed():
                    partes.append(texto_elemento(el))
        except Exception:  # noqa: BLE001
            continue
    return "\n".join(partes)


def sem_acesso(driver: WebDriver) -> bool:
    """True quando a tela indica que o usuário não tem acesso ao processo."""
    # Capa aberta (#span_proc_numero): só trata como sem acesso se houver alerta visível.
    try:
        spans = driver.find_elements(By.ID, "span_proc_numero")
        if spans and spans[0].is_displayed() and (spans[0].text or "").strip():
            alerta = _texto_alertas_visiveis(driver)
            if texto_indica_sem_acesso(alerta):
                logger.info("Capa aberta, mas alerta indica sem acesso.")
                return True
            return False
    except Exception:  # noqa: BLE001
        pass

    texto = _texto_pagina(driver)
    achou = texto_indica_sem_acesso(texto)
    if achou:
        logger.info("Detectado indício de sem acesso ao processo.")
    return achou


def _aceitar_confirmacao(driver: WebDriver) -> None:
    """Aceita o «Confirma o pedido?» do navegador, se aparecer."""
    try:
        WebDriverWait(driver, 1.5, poll_frequency=0.1).until(EC.alert_is_present())
        alerta = driver.switch_to.alert
        logger.info("Confirmação do pedido de acesso: %s", (alerta.text or "")[:120])
        alerta.accept()
    except (TimeoutException, NoAlertPresentException):
        pass


def pedir_acesso(driver: WebDriver) -> bool:
    """Tenta clicar em controle de solicitar acesso. Retorna True se clicou.

    Não espera deferimento — apenas registra o pedido nesta etapa.
    """
    candidatos_texto = (
        "solicitar acesso",
        "pedir acesso",
        "requer acesso",
        "solicitar permissao",
        "solicitar permissão",
    )
    candidatos_norm = [normalizar_texto(t) for t in candidatos_texto]

    # inputs / buttons / links
    elementos = []
    for tag in ("a", "button", "input"):
        try:
            elementos.extend(driver.find_elements(By.TAG_NAME, tag))
        except Exception:  # noqa: BLE001
            continue

    for el in elementos:
        try:
            if not el.is_displayed():
                continue
            bruto = " ".join(
                filter(
                    None,
                    [
                        el.get_attribute("value") or "",
                        el.get_attribute("title") or "",
                        el.get_attribute("aria-label") or "",
                        texto_elemento(el),
                    ],
                )
            )
            norm = normalizar_texto(bruto)
            if any(c in norm for c in candidatos_norm):
                logger.info("Clicando em pedido de acesso: %s", re.sub(r"\s+", " ", bruto)[:80])
                clicar(driver, el)
                _aceitar_confirmacao(driver)
                return True
        except Exception:  # noqa: BLE001
            continue

    logger.warning("Controle de 'pedir acesso' não encontrado na página.")
    return False
