"""Seleção de serventia na página de perfis do Projudi (Usuario?PaginaAtual=9)."""

from __future__ import annotations

import logging
import re
import time
from typing import Callable

from selenium.common.exceptions import (
    ElementClickInterceptedException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from projudi.constantes import BASE_URL
from projudi.login import (
    garantir_contexto_serventias,
    ir_para_serventias,
    listar_legendas_serventia,
)
from projudi.util import normalizar_nome_serventia, normalizar_texto

logger = logging.getLogger(__name__)


class ServentiaNaoEncontrada(RuntimeError):
    """A legenda da serventia não existe na página de seleção."""


def _clicar_cargo(driver: WebDriver, link) -> None:
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
        link,
    )
    time.sleep(0.15)
    try:
        link.click()
    except ElementClickInterceptedException:
        logger.info("Clique no cargo interceptado; acionando o link pela página.")
        driver.execute_script("arguments[0].click();", link)
    except Exception:  # noqa: BLE001
        driver.execute_script("arguments[0].click();", link)


def _saiu_da_lista(url_antes: str, link) -> Callable[[WebDriver], bool]:
    """Condição de espera: a página mudou depois do clique no cargo.

    Só a invalidação do link não basta: com a lista em um iframe, a troca da
    página inteira não era percebida e a espera ia até o fim do prazo.
    """

    def condicao(driver: WebDriver) -> bool:
        try:
            if driver.current_url != url_antes:
                return True
            link.is_enabled()
            return False
        except WebDriverException:
            return True

    return condicao


def _encontrar_fieldset(driver: WebDriver, alvo: str):
    """Retorna (fieldset, legenda) por igualdade; senão por contenção do nome."""
    fieldsets = driver.find_elements(By.CSS_SELECTOR, "fieldset.fieldEdicaoEscuro, fieldset")
    exatos: list[tuple] = []
    parciais: list[tuple] = []
    for fieldset in fieldsets:
        legendas = fieldset.find_elements(By.CSS_SELECTOR, "legend.formEdicaoLegenda, legend")
        if not legendas:
            continue
        legenda = legendas[0].get_attribute("textContent") or ""
        nome = normalizar_nome_serventia(legenda)
        if not nome:
            continue
        if nome == alvo:
            exatos.append((fieldset, legenda))
        elif alvo in nome or nome in alvo:
            parciais.append((fieldset, legenda))
    if exatos:
        return exatos[0]
    if len(parciais) == 1:
        return parciais[0]
    if len(parciais) > 1:
        nomes = "; ".join((leg.strip()[:80] for _, leg in parciais[:8]))
        raise ServentiaNaoEncontrada(
            f"Várias serventias batem com '{alvo}'. Seja mais específico. Candidatas: {nomes}"
        )
    return None


def _escolher_link_cargo(fieldset, nome_serventia: str):
    """Prefere link com 'analista' no texto; senão o primeiro href PaginaAtual=7."""
    links = fieldset.find_elements(By.CSS_SELECTOR, "a[href*='PaginaAtual=7'], a[href]")
    if not links:
        return None, ""
    preferidos = []
    demais = []
    for link in links:
        texto = re.sub(r"\s+", " ", link.get_attribute("textContent") or "").strip()
        href = link.get_attribute("href") or ""
        if not href and not texto:
            continue
        if "analista" in normalizar_texto(texto):
            preferidos.append((link, texto))
        else:
            demais.append((link, texto))
    escolhidos = preferidos or demais
    if not escolhidos:
        return None, ""
    if len(escolhidos) > 1 and not preferidos:
        logger.warning(
            "'%s' tem %d cargos; usando o primeiro: %s",
            nome_serventia,
            len(escolhidos),
            escolhidos[0][1],
        )
    return escolhidos[0]


def selecionar_serventia(
    driver: WebDriver,
    nome_serventia: str,
    base_url: str = BASE_URL,
) -> str:
    """Clica no cargo do fieldset cuja legenda é a serventia informada.

    Garante Usuario?PaginaAtual=9 e o iframe correto antes de procurar.
    Retorna o texto do cargo clicado.
    """
    alvo = normalizar_nome_serventia(nome_serventia)
    if not alvo:
        raise ServentiaNaoEncontrada("Nome da serventia vazio.")

    if not garantir_contexto_serventias(driver):
        logger.info("Contexto de serventias ausente — navegando para PaginaAtual=9.")
        if not ir_para_serventias(driver, base_url=base_url):
            raise ServentiaNaoEncontrada(
                "Não foi possível abrir a lista de serventias (Usuario?PaginaAtual=9)."
            )

    espera = WebDriverWait(driver, 20, poll_frequency=0.15)
    espera.until(
        EC.presence_of_element_located(
            (By.CSS_SELECTOR, "fieldset legend.formEdicaoLegenda, fieldset legend")
        )
    )

    # Reafirma o frame (alguns reloads trocam o contexto).
    if not garantir_contexto_serventias(driver):
        raise ServentiaNaoEncontrada(
            "A URL está em PaginaAtual=9, mas a lista de fieldsets não apareceu "
            "(verifique iframe / recarregue e tente de novo)."
        )

    legendas = listar_legendas_serventia(driver)
    logger.info("Serventias visíveis: %d", len(legendas))
    if legendas:
        amostra = "; ".join(legendas[:5])
        logger.info("Amostra de legendas: %s", amostra)

    achado = _encontrar_fieldset(driver, alvo)
    if achado is None:
        amostra = "; ".join(legendas[:12]) if legendas else "(nenhuma legenda lida)"
        raise ServentiaNaoEncontrada(
            f"Serventia '{nome_serventia}' não encontrada. "
            f"Copie a legenda exatamente como no Projudi. Exemplos na tela: {amostra}"
        )

    fieldset, legenda = achado
    link, cargo = _escolher_link_cargo(fieldset, nome_serventia)
    if link is None:
        raise ServentiaNaoEncontrada(
            f"A serventia '{nome_serventia}' foi encontrada, mas sem cargo para selecionar."
        )

    logger.info("Selecionando '%s' -> %s", legenda.strip(), cargo or "(sem texto)")
    url_antes = driver.current_url
    _clicar_cargo(driver, link)
    try:
        espera.until(_saiu_da_lista(url_antes, link))
    except TimeoutException:
        # Alguns perfis trocam a página sem invalidar o nó imediatamente.
        time.sleep(1.0)
        if garantir_contexto_serventias(driver) and _encontrar_fieldset(driver, alvo) is not None:
            # Ainda na lista — tenta JS click de novo
            logger.warning("Página ainda na lista após clique; tentando click via JS.")
            link2, cargo2 = _escolher_link_cargo(
                _encontrar_fieldset(driver, alvo)[0], nome_serventia
            )
            if link2 is not None:
                driver.execute_script("arguments[0].click();", link2)
                cargo = cargo2 or cargo
                try:
                    espera.until(_saiu_da_lista(url_antes, link2))
                except TimeoutException as exc:
                    raise RuntimeError(
                        f"A página não mudou após selecionar '{nome_serventia}'."
                    ) from exc
        # senão: saiu da lista — sucesso
    return cargo or "cargo"
