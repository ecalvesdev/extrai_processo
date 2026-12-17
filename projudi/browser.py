"""Chrome Selenium com pasta de download configurada."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.webdriver import WebDriver as Chrome

logger = logging.getLogger(__name__)

# Sem isto, o chromedriver abre um console preto quando o painel roda como .exe.
_SEM_JANELA = 0x08000000 if sys.platform == "win32" else 0
_TEMPO_CARGA_PAGINA = 90


def _chromedriver_local() -> Path | None:
    """Chromedriver em runtime/drivers ao lado do projeto ou do executável."""
    candidatos = [
        Path(sys.executable).resolve().parent / "runtime" / "drivers" / "chromedriver.exe",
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

    # O Selenium Manager envia estatísticas de uso por padrão; aqui não.
    os.environ.setdefault("SE_AVOID_STATS", "true")
    caminho = _chromedriver_local()
    driver = None
    try:
        if caminho is not None:
            logger.info("ChromeDriver local: %s", caminho)
            servico = ChromeService(
                executable_path=str(caminho), popen_kw={"creation_flags": _SEM_JANELA}
            )
        else:
            # Selenium Manager / chromedriver no PATH
            logger.info("ChromeDriver: Selenium Manager / PATH")
            servico = ChromeService(popen_kw={"creation_flags": _SEM_JANELA})
        driver = Chrome(options=options, service=servico)
        driver.set_page_load_timeout(_TEMPO_CARGA_PAGINA)
        driver.maximize_window()
        logger.info("Downloads do Chrome em: %s", destino)
        return driver
    except WebDriverException as exc:
        logger.error("Falha ao configurar o Chrome: %s", exc)
        if driver is not None:
            encerrar_driver(driver)
        raise RuntimeError(
            "Falha ao abrir o Chrome. É preciso ter o Google Chrome instalado neste computador. "
            f"Detalhe: {exc}"
        ) from exc


def definir_pasta_download(driver: Chrome, pasta: Path) -> bool:
    """Troca a pasta de download do Chrome já aberto. False se não suportado."""
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    try:
        driver.execute_cdp_cmd(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(pasta.resolve())},
        )
        return True
    except (WebDriverException, AttributeError) as exc:
        logger.warning("Não foi possível trocar a pasta de download: %s", exc)
        return False


def encerrar_driver(driver: Chrome | None) -> None:
    """Fecha o Chrome e o chromedriver sem propagar erro."""
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:  # noqa: BLE001
        logger.debug("Falha ao encerrar o Chrome", exc_info=True)
