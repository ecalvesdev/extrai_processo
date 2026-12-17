"""Gera e baixa o PDF completo do processo aberto no Projudi.

O clique em «Baixar processo» abre uma *nova janela*
(https://projudi-pdf.tjgo.jus.br/PdfServico/GerarPDF?...).
Nessa janela: marcar #todos → clicar #operacao GerarPDF → aguardar download.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable

from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait

from projudi.browser import definir_pasta_download
from projudi.constantes import TEMPO_DOWNLOAD_PDF_SEGUNDOS, TEXTOS_GERAR_PDF
from projudi.excecoes import CapturaCancelada
from projudi.util import (
    clicar,
    navegador_vivo,
    normalizar_texto,
    sanitizar_numero_arquivo,
    texto_elemento,
)

logger = logging.getLogger(__name__)

_EXT_TEMP = (".crdownload", ".tmp", ".part", ".download")
PREFIXO_TEMP = ".baixando_"
_URL_PDF_HINTS = ("projudi-pdf.tjgo.jus.br", "PdfServico", "GerarPDF")

_CHK_TODOS = (By.ID, "todos")
_BTN_GERAR_PDF = (
    By.CSS_SELECTOR,
    "button#operacao[value='GerarPDF'], button[name='operacao'][value='GerarPDF']",
)

CancelarCb = Callable[[], bool]
PausadoCb = Callable[[], bool]


def _rotulos_pdf_norm() -> tuple[str, ...]:
    return tuple(normalizar_texto(t) for t in TEXTOS_GERAR_PDF)


def _texto_controle(el: WebElement) -> str:
    return " ".join(
        filter(
            None,
            [
                el.get_attribute("value") or "",
                el.get_attribute("title") or "",
                el.get_attribute("aria-label") or "",
                el.get_attribute("alt") or "",
                texto_elemento(el),
            ],
        )
    )


def _bate_pdf(texto: str) -> bool:
    norm = normalizar_texto(texto)
    if not norm:
        return False
    return any(p in norm for p in _rotulos_pdf_norm())


def _tela_gerar_pdf_pronta(driver: WebDriver) -> bool:
    """True quando #todos e/ou botão GerarPDF estão na página/janela."""
    try:
        if driver.find_elements(*_CHK_TODOS):
            return True
        if driver.find_elements(*_BTN_GERAR_PDF):
            return True
        if driver.find_elements(By.ID, "divGerarPdf"):
            return True
        if driver.find_elements(By.ID, "formListaArquivos"):
            return True
    except WebDriverException:
        return False
    return False


def _url_parece_gerar_pdf(url: str) -> bool:
    u = (url or "").lower()
    return any(h.lower() in u for h in _URL_PDF_HINTS)


def _encontrar_atalho_baixar(driver: WebDriver) -> WebElement:
    """Localiza o link/botão que abre a janela de Gerar PDF."""
    candidatos: list[tuple[int, WebElement]] = []
    tags = ("a", "button", "input", "span", "img")
    for tag in tags:
        try:
            els = driver.find_elements(By.TAG_NAME, tag)
        except Exception:  # noqa: BLE001
            continue
        for el in els:
            try:
                if not el.is_displayed():
                    continue
                bruto = _texto_controle(el)
                href = (el.get_attribute("href") or "") + (el.get_attribute("onclick") or "")
                score = 0
                if _bate_pdf(bruto):
                    score += 2
                n = normalizar_texto(bruto)
                if "baixar" in n and "processo" in n:
                    score += 5
                if "gerar" in n and "pdf" in n:
                    score += 3
                if "processo" in n and "pdf" in n:
                    score += 2
                if any(h in href for h in ("GerarPDF", "GerarPdf", "PdfServico", "projudi-pdf")):
                    score += 6
                if score > 0:
                    candidatos.append((score, el))
            except Exception:  # noqa: BLE001
                continue

    try:
        for el in driver.find_elements(
            By.CSS_SELECTOR,
            "a[href*='GerarPDF'], a[href*='GerarPdf'], a[href*='PdfServico'], "
            "a[href*='projudi-pdf'], a[onclick*='GerarPDF'], a[onclick*='PdfServico'], "
            "a[onclick*='projudi-pdf'], button[onclick*='GerarPDF']",
        ):
            if el.is_displayed():
                candidatos.append((8, el))
    except Exception:  # noqa: BLE001
        pass

    if not candidatos:
        raise RuntimeError(
            "Não achei o atalho «Baixar processo» / Gerar PDF na capa do processo."
        )
    candidatos.sort(key=lambda x: x[0], reverse=True)
    return candidatos[0][1]


def _aguardar_janela_pdf(
    driver: WebDriver,
    handles_antes: set[str],
    handle_origem: str,
    *,
    timeout: float = 25.0,
) -> str | None:
    """Espera nova janela (projudi-pdf) ou a tela aparecer na atual. Retorna handle PDF."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            atuais = set(driver.window_handles)
        except WebDriverException:
            time.sleep(0.3)
            continue

        novos = atuais - handles_antes
        for h in novos:
            try:
                driver.switch_to.window(h)
                time.sleep(0.3)
                url = driver.current_url or ""
                if _url_parece_gerar_pdf(url) or _tela_gerar_pdf_pronta(driver):
                    logger.info("Janela PDF detectada: %s", url[:120])
                    return h
            except WebDriverException:
                continue

        # Fallback: mesma janela navegou para GerarPDF
        try:
            driver.switch_to.window(handle_origem)
            if _tela_gerar_pdf_pronta(driver) or _url_parece_gerar_pdf(driver.current_url or ""):
                return handle_origem
        except WebDriverException:
            pass
        time.sleep(0.25)

    return None


def _fechar_janelas_novas(driver: WebDriver, antes: set[str], handle_origem: str) -> None:
    """Fecha as popups abertas pelo download e volta à janela do processo."""
    try:
        handles = driver.window_handles
    except WebDriverException:
        return

    for h in handles:
        if h in antes or h == handle_origem:
            continue
        try:
            driver.switch_to.window(h)
            driver.close()
        except WebDriverException:
            pass

    try:
        restantes = driver.window_handles
        alvo = handle_origem if handle_origem in restantes else (restantes[0] if restantes else None)
        if alvo:
            driver.switch_to.window(alvo)
    except WebDriverException:
        pass


def _abrir_janela_gerar_pdf(driver: WebDriver) -> tuple[str, str]:
    """Clica no atalho e foca a janela de Gerar PDF.

    Returns:
        (handle_origem, handle_pdf)
    """
    if _tela_gerar_pdf_pronta(driver) or _url_parece_gerar_pdf(driver.current_url or ""):
        h = driver.current_window_handle
        return h, h

    handle_origem = driver.current_window_handle
    handles_antes = set(driver.window_handles)

    atalho = _encontrar_atalho_baixar(driver)
    logger.info("Abrindo janela de geração de PDF (Baixar processo)...")
    clicar(driver, atalho)

    handle_pdf = _aguardar_janela_pdf(driver, handles_antes, handle_origem)
    if handle_pdf is None:
        raise RuntimeError(
            "A janela projudi-pdf / GerarPDF não abriu após clicar em Baixar processo."
        )

    driver.switch_to.window(handle_pdf)
    try:
        WebDriverWait(driver, 20, poll_frequency=0.2).until(_tela_gerar_pdf_pronta)
    except TimeoutException as exc:
        raise RuntimeError(
            "Janela PDF abriu, mas #todos / GerarPDF não apareceram a tempo."
        ) from exc

    return handle_origem, handle_pdf


def _marcar_volume(driver: WebDriver) -> int:
    """Garante um volume escolhido, respeitando o que já veio marcado.

    Retorna quantos volumes a tela oferece.
    """
    radios = []
    for radio in driver.find_elements(
        By.CSS_SELECTOR, "input.SelecionarRadio, input[name='myradio']"
    ):
        try:
            if radio.is_displayed():
                radios.append(radio)
        except WebDriverException:
            continue
    if radios and not any(r.is_selected() for r in radios):
        clicar(driver, radios[0])
    return len(radios)


def _marcar_todos(driver: WebDriver) -> int:
    """Marca o checkbox #todos (Todos os Arquivos). Retorna o nº de volumes."""
    wait = WebDriverWait(driver, 15, poll_frequency=0.15)
    try:
        box = wait.until(EC.presence_of_element_located(_CHK_TODOS))
    except TimeoutException as exc:
        raise RuntimeError("Checkbox #todos não encontrado na janela de gerar PDF.") from exc

    try:
        if not box.is_selected():
            clicar(driver, box)
            time.sleep(0.25)
            if not box.is_selected():
                # Marcar e avisar a página; um novo click() desmarcaria de volta.
                driver.execute_script(
                    "arguments[0].checked = true;"
                    "arguments[0].dispatchEvent(new Event('change', {bubbles: true}));",
                    box,
                )
                time.sleep(0.2)
        volumes = _marcar_volume(driver)
        if not box.is_selected():
            raise RuntimeError("a opção «Todos os Arquivos» não ficou marcada")
        logger.info("Checkbox #todos marcado (%d volume(s)).", volumes)
        return volumes
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Falha ao marcar #todos: {exc}") from exc


def _clicar_gerar_processo_pdf(driver: WebDriver) -> None:
    """Clica em «Gerar Processo em PDF» (#operacao value=GerarPDF)."""
    wait = WebDriverWait(driver, 15, poll_frequency=0.15)
    try:
        botao = wait.until(EC.element_to_be_clickable(_BTN_GERAR_PDF))
    except TimeoutException:
        botao = None
        for el in driver.find_elements(By.CSS_SELECTOR, "button#operacao, button[name='operacao']"):
            val = el.get_attribute("value") or ""
            txt = normalizar_texto(texto_elemento(el))
            if val == "GerarPDF" or "gerar processo em pdf" in txt:
                botao = el
                break
        if botao is None:
            raise RuntimeError(
                "Botão «Gerar Processo em PDF» (#operacao value=GerarPDF) não encontrado."
            )

    # Garante que o botão esteja visível (divGerarPdf)
    try:
        driver.execute_script(
            "var d=document.getElementById('divGerarPdf'); if(d){d.style.display='block';}"
        )
    except WebDriverException:
        pass

    logger.info("Clicando em Gerar Processo em PDF...")
    try:
        clicar(driver, botao)
    except Exception:  # noqa: BLE001
        driver.execute_script("arguments[0].click();", botao)


def _pdfs_na_pasta(pasta: Path) -> dict[Path, float]:
    saida: dict[Path, float] = {}
    try:
        for p in pasta.iterdir():
            if not p.is_file() or p.suffix.lower() != ".pdf":
                continue
            if any(str(p).endswith(ext) for ext in _EXT_TEMP):
                continue
            try:
                saida[p] = p.stat().st_mtime
            except OSError:
                continue
    except OSError:
        pass
    return saida


def _temporarios_na_pasta(pasta: Path) -> set[Path]:
    try:
        return {p for p in pasta.iterdir() if p.name.lower().endswith(_EXT_TEMP)}
    except OSError:
        return set()


def _parece_pdf(caminho: Path) -> bool:
    with caminho.open("rb") as f:
        return b"%PDF-" in f.read(1024)


def _checar_controle(
    cancelar: CancelarCb | None,
    pausado: PausadoCb | None,
) -> None:
    """Levanta RuntimeError se cancelado; bloqueia enquanto pausado."""
    while True:
        if cancelar and cancelar():
            raise CapturaCancelada("Parado pelo usuário.")
        if pausado and pausado():
            time.sleep(0.35)
            continue
        return


def esperar_pdf_baixado(
    pasta: Path,
    *,
    snapshot: dict[Path, float],
    timeout: float = TEMPO_DOWNLOAD_PDF_SEGUNDOS,
    cancelar: CancelarCb | None = None,
    pausado: PausadoCb | None = None,
    temporarios_antigos: set[Path] | None = None,
    navegador_ok: Callable[[], bool] | None = None,
) -> Path:
    """Espera um PDF novo (ou modificado) aparecer em pasta.

    `temporarios_antigos`: sobras de downloads interrompidos que não contam
    como download em andamento. O tempo em pausa não consome o prazo.
    """
    pasta = Path(pasta)
    antigos = temporarios_antigos or set()
    proxima_checagem = time.monotonic() + 5
    deadline = time.monotonic() + timeout
    ultimo_log = 0.0
    while time.monotonic() < deadline:
        antes_pausa = time.monotonic()
        _checar_controle(cancelar, pausado)
        deadline += time.monotonic() - antes_pausa
        if navegador_ok is not None and time.monotonic() >= proxima_checagem:
            if not navegador_ok():
                raise RuntimeError("O Chrome foi fechado durante o download.")
            proxima_checagem = time.monotonic() + 5
        if _temporarios_na_pasta(pasta) - antigos:
            agora = time.monotonic()
            if agora - ultimo_log > 15:
                logger.info("Download em andamento (.crdownload/.tmp)...")
                ultimo_log = agora
            time.sleep(0.5)
            continue

        atuais = _pdfs_na_pasta(pasta)
        novos = [
            p
            for p, mtime in atuais.items()
            if p not in snapshot or mtime > snapshot.get(p, 0) + 0.5
        ]
        if novos:
            novos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            escolhido = novos[0]
            try:
                tam1 = escolhido.stat().st_size
                time.sleep(0.5)
                tam2 = escolhido.stat().st_size
                if tam1 == tam2 and tam1 > 0:
                    if not _parece_pdf(escolhido):
                        raise RuntimeError(
                            "O Projudi entregou um arquivo que não é PDF. Tente novamente."
                        )
                    logger.info("PDF baixado: %s (%d bytes)", escolhido.name, tam1)
                    return escolhido
            except OSError:
                pass
        time.sleep(0.5)

    raise TimeoutError(f"Nenhum PDF novo apareceu em '{pasta}' após {int(timeout)}s.")


def renomear_pdf_estavel(origem: Path, numero: str, pasta: Path) -> Path:
    """Renomeia para {numero}.pdf na pasta bruta (sobrescreve se existir)."""
    destino = Path(pasta) / f"{sanitizar_numero_arquivo(numero)}.pdf"
    origem = Path(origem)
    if origem.resolve() == destino.resolve():
        return destino
    try:
        origem.replace(destino)  # substitui de uma vez; nunca apaga o antigo antes
    except OSError as exc:
        # Em geral o PDF anterior está aberto em um leitor: guarda com outro nome.
        logger.warning("Não foi possível sobrescrever %s: %s", destino.name, exc)
        destino = destino.with_name(f"{destino.stem}_{time.strftime('%Y%m%d-%H%M%S')}.pdf")
        shutil.move(str(origem), str(destino))
    logger.info("PDF salvo como %s", destino.name)
    return destino


def _remover_pasta(pasta: Path, tentativas: int = 8) -> None:
    """Apaga a pasta; o Chrome pode segurá-la por instantes após o download."""
    for _ in range(tentativas):
        shutil.rmtree(pasta, ignore_errors=True)
        if not pasta.exists():
            return
        time.sleep(0.25)
    logger.info("Pasta temporária ainda em uso; será removida depois: %s", pasta.name)


def limpar_downloads_interrompidos(pasta: Path) -> None:
    """Remove pastas temporárias criadas por este programa em execuções anteriores."""
    try:
        for p in Path(pasta).glob(f"{PREFIXO_TEMP}*"):
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def baixar_pdf_completo(
    driver: WebDriver,
    pasta_download: Path,
    numero: str,
    *,
    timeout: float = TEMPO_DOWNLOAD_PDF_SEGUNDOS,
    cancelar: CancelarCb | None = None,
    pausado: PausadoCb | None = None,
    on_log: Callable[[str], None] | None = None,
) -> Path:
    """Capa → nova janela GerarPDF → #todos → GerarPDF → salva {numero}.pdf.

    Cada download cai em uma pasta temporária própria. Assim um download
    atrasado de outro processo nunca é confundido com o atual.
    """
    pasta_download = Path(pasta_download)
    pasta_download.mkdir(parents=True, exist_ok=True)
    _checar_controle(cancelar, pausado)

    spans = driver.find_elements(By.ID, "span_proc_numero")
    tem_capa = bool(spans and (spans[0].text or "").strip())
    ja_na_tela_pdf = _tela_gerar_pdf_pronta(driver) or _url_parece_gerar_pdf(
        driver.current_url or ""
    )
    if not tem_capa and not ja_na_tela_pdf:
        raise RuntimeError(
            f"Processo '{numero}' sem capa aberta (#span_proc_numero) "
            "e sem janela de gerar PDF."
        )

    exclusiva = Path(tempfile.mkdtemp(prefix=PREFIXO_TEMP, dir=pasta_download))
    pasta_espera = exclusiva if definir_pasta_download(driver, exclusiva) else pasta_download
    snapshot = _pdfs_na_pasta(pasta_espera)
    temporarios = _temporarios_na_pasta(pasta_espera)
    handle_origem = driver.current_window_handle
    janelas_antes = set(driver.window_handles)
    try:
        handle_origem, _ = _abrir_janela_gerar_pdf(driver)
        _checar_controle(cancelar, pausado)
        volumes = _marcar_todos(driver)
        if volumes > 1 and on_log:
            on_log(
                f"ATENÇÃO: {numero} tem {volumes} volumes no Projudi. Só o volume "
                "marcado na tela é baixado; confira se o PDF está completo."
            )
        _checar_controle(cancelar, pausado)
        _clicar_gerar_processo_pdf(driver)
        baixado = esperar_pdf_baixado(
            pasta_espera,
            snapshot=snapshot,
            timeout=timeout,
            cancelar=cancelar,
            pausado=pausado,
            temporarios_antigos=temporarios,
            navegador_ok=lambda: navegador_vivo(driver),
        )
        return renomear_pdf_estavel(baixado, numero, pasta_download)
    finally:
        _fechar_janelas_novas(driver, janelas_antes, handle_origem)
        # Volta à pasta normal: downloads manuais no mesmo Chrome continuam valendo.
        definir_pasta_download(driver, pasta_download)
        _remover_pasta(exclusiva)
