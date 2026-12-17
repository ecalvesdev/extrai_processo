"""Helpers compartilhados de Selenium e normalização de texto."""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from typing import Callable, TypeVar

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from projudi.constantes import TEMPO_PAGINA_SEGUNDOS

logger = logging.getLogger(__name__)

T = TypeVar("T")

_ERROS_TRANSITORIOS = (
    "Failed to decode response from marionette",
    "Tried to run command without establishing a connection",
    "Browsing context has been discarded",
    "chrome not reachable",
    "disconnected",
)


def normalizar_texto(texto: str) -> str:
    """Forma comparável: sem acento, sem caixa e com espaços únicos."""
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", sem_acento).strip().casefold()


def normalizar_nome_serventia(nome: str) -> str:
    """Como normalizar_texto, também sem o sufixo ' - GO' final da legenda."""
    return re.sub(r"\s*-\s*go$", "", normalizar_texto(nome)).strip()


def sanitizar_numero_arquivo(numero: str) -> str:
    """Número seguro para nome de arquivo (remove caracteres inválidos no Windows)."""
    limpo = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (numero or "").strip())
    limpo = re.sub(r"\s+", "_", limpo).strip(".")[:120]
    return limpo or "processo"


# CNJ completo, com ou sem pontuação (o Projudi às vezes usa ponto no lugar do hífen).
_RE_CNJ = re.compile(
    r"(?<!\d)(\d{7})[-.]?(\d{2})\.?(\d{4})\.?(\d)\.?(\d{2})\.?(\d{4})(?!\d)"
)


# Forma curta usada no dia a dia: sequencial + dígito (zero à esquerda opcional).
_RE_CURTO = re.compile(r"(?<![\d.,/-])\d{6,7}[-.]\d{2}(?![\d/-]|[.,]\d)")


def achar_cnjs(texto: str) -> list[str]:
    """Todos os números CNJ completos do texto, já no formato padrão."""
    return [
        f"{a}-{b}.{c}.{d}.{e}.{f}" for a, b, c, d, e, f in _RE_CNJ.findall(texto or "")
    ]


def parse_lista_processos(texto: str) -> list[str]:
    """Extrai números de processo de um texto colado.

    Aceita um por linha, vários na mesma linha, com nomes ou numeração em volta
    e com ou sem pontuação. Ignora linhas vazias, comentários (#) e repetidos.
    """
    vistos: set[str] = set()
    saida: list[str] = []
    for linha in (texto or "").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        # Sem número completo: forma curta; senão mantém o que foi digitado.
        achados = (
            achar_cnjs(linha)
            or _RE_CURTO.findall(linha)
            or [p.strip() for p in re.split(r"[,;\t]", linha)]
        )
        for n in achados:
            chave = digitos_numero(n)
            if not chave or chave in vistos:
                continue
            vistos.add(chave)
            saida.append(n)
    return saida


def achar_processos(texto: str) -> list[str]:
    """Números de processo (completos ou curtos) em arquivo com outras colunas."""
    achados: list[str] = []
    for linha in (texto or "").splitlines():
        achados += achar_cnjs(linha) or _RE_CURTO.findall(linha)
    return parse_lista_processos("\n".join(achados))


def digitos_numero(numero: str) -> str:
    return re.sub(r"\D", "", numero or "")


def cnj_valido(numero: str) -> bool:
    """Confere o tamanho e os dígitos verificadores (módulo 97, Res. CNJ 65/2008)."""
    d = digitos_numero(numero)
    if len(d) != 20:
        return False
    return int(d[:7] + d[9:] + d[7:9]) % 97 == 1


def mesmo_processo(a: str, b: str) -> bool | None:
    """Compara números pelos dígitos; aceita a forma curta (sequencial + dígito).

    None quando não dá para concluir (um dos dois é curto demais).
    """
    da, db = digitos_numero(a).lstrip("0"), digitos_numero(b).lstrip("0")
    if len(digitos_numero(a)) < 7 or len(digitos_numero(b)) < 7 or not da or not db:
        return None
    menor, maior = sorted((da, db), key=len)
    return maior.startswith(menor)


def espera(driver: WebDriver, timeout: float = TEMPO_PAGINA_SEGUNDOS) -> WebDriverWait:
    return WebDriverWait(driver, timeout, poll_frequency=0.1)


def transitorio(exc: WebDriverException) -> bool:
    mensagem = str(exc)
    return any(trecho in mensagem for trecho in _ERROS_TRANSITORIOS)


def tentar(acao: Callable[[], T], tentativas: int = 3) -> T:
    """Repete só oscilação transitória do Chrome."""
    ultimo: WebDriverException | None = None
    for tentativa in range(tentativas):
        try:
            return acao()
        except WebDriverException as exc:
            ultimo = exc
            if tentativa == tentativas - 1 or not transitorio(exc):
                raise
            logger.warning("Conexão com o Chrome oscilou; tentando de novo.")
            time.sleep(0.2)
    assert ultimo is not None
    raise ultimo


def navegador_vivo(driver: WebDriver) -> bool:
    try:
        _ = driver.title
        return True
    except WebDriverException:
        return False


def ir_para(
    driver: WebDriver,
    url: str,
    localizador: tuple[str, str],
    timeout: float = TEMPO_PAGINA_SEGUNDOS,
) -> None:
    """Abre a URL e segue assim que o elemento âncora da página nova existe."""
    ancora = driver.find_elements(By.TAG_NAME, "html")
    driver.get(url)
    if ancora:
        try:
            WebDriverWait(driver, 5, poll_frequency=0.1).until(EC.staleness_of(ancora[0]))
        except TimeoutException:
            pass
    espera(driver, timeout).until(EC.presence_of_element_located(localizador))


def preencher(driver: WebDriver, campo: WebElement, valor: str) -> None:
    """Grava o valor de uma vez (sem digitar caractere a caractere)."""
    driver.execute_script(
        """
        const campo = arguments[0];
        campo.focus();
        campo.value = arguments[1];
        campo.dispatchEvent(new Event('input', { bubbles: true }));
        campo.dispatchEvent(new Event('keyup', { bubbles: true }));
        campo.dispatchEvent(new Event('change', { bubbles: true }));
        """,
        campo,
        valor,
    )


def clicar(driver: WebDriver, elemento: WebElement) -> None:
    """Rola até o centro e clica via JS (não é bloqueado por sobreposições)."""
    driver.execute_script(
        """
        arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});
        arguments[0].click();
        """,
        elemento,
    )


def texto_elemento(elemento: WebElement) -> str:
    return re.sub(r"\s+", " ", elemento.get_attribute("textContent") or "").strip()
