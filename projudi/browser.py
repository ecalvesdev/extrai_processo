"""Chrome Selenium com pasta de download configurada."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.webdriver import WebDriver as Chrome

logger = logging.getLogger(__name__)


def _chromedriver_local() -> Path | None:
    """Chromedriver em runtime/drivers ao lado do projeto ou do executável."""
    candidatos = [
        Path(__file__).resolve().parents[1] / "runtime" / "drivers" / "chromedriver.exe",
        Path.cwd() / "runtime" / "drivers" / "chromedriver.exe",
    ]
    for candidato in candidatos:
        if candidato.is_file():
            return candidato
    return None


def _chrome_instalado() -> Path | None:
    raizes = (
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
        os.environ.get("LOCALAPPDATA", ""),
    )
    for raiz in raizes:
        if not raiz:
            continue
        candidato = Path(raiz) / "Google" / "Chrome" / "Application" / "chrome.exe"
        if candidato.is_file():
            return candidato
    return None


def configurar_driver(pasta_download: Path) -> Chrome:
    """Inicializa o Chrome maximizado, baixando PDFs em pasta_download sem prompt."""
    pasta_download = Path(pasta_download)
    pasta_download.mkdir(parents=True, exist_ok=True)
    destino = str(pasta_download.resolve())

    options = ChromeOptions()
    # eager: DOM utilizável (login/botões); none quebrava a espera do Acesso Corporativo.
    options.page_load_strategy = "eager"
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-background-networking")
    options.add_experimental_option(
        "prefs",
        {
            "download.default_directory": destino,
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
            "plugins.always_open_pdf_externally": True,
        },
    )
    chrome = _chrome_instalado()
    if chrome is not None:
        options.binary_location = str(chrome)

    caminho = _chromedriver_local()
    try:
        if caminho is not None:
            logger.info("ChromeDriver local: %s", caminho)
            driver = Chrome(options=options, service=ChromeService(executable_path=str(caminho)))
        else:
            # Selenium Manager / chromedriver no PATH
            logger.info("ChromeDriver: Selenium Manager / PATH")
            driver = Chrome(options=options)
        driver.maximize_window()
        logger.info("Downloads do Chrome em: %s", destino)
        return driver
    except WebDriverException as exc:
        logger.error("Falha ao configurar o Chrome: %s", exc)
        raise RuntimeError(
            "Falha ao abrir o Chrome. É preciso ter o Google Chrome instalado neste computador. "
            f"Detalhe: {exc}"
        ) from exc
