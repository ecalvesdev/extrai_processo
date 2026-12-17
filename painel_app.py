"""Extrai Processo — painel desktop (um único .exe, sem instalar nada).

Interface gráfica local (customtkinter) sobre o pré-processador Projudi e a
captura RPA (login manual) de PDFs no Projudi/TJGO.
Gera: <numero>_Para_Leitura.pdf, relatórios CSV, linha do tempo, cobertura etc.
na pasta escolhida pelo usuário (a escolha fica salva entre execuções).
"""

from __future__ import annotations

import ctypes
import io
import logging
import os
import queue
import re
import sys
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

import customtkinter as ctk

import preprocessar
from painel_nucleo import (
    ERRO,
    OK,
    PENDENTE,
    PULADO,
    RODANDO,
    ROTULOS,
    SEM_ACESSO,
    avaliar_numeros,
    carregar_config,
    configurar_log,
    gravar_relatorio_lote,
    lembrar_serventia,
    pdf_leitura_da_pasta,
    processar_locais,
    resultado_existente,
    salvar_config,
)
from projudi.orquestrador import SessaoNavegador, executar_captura
from projudi.util import achar_processos, digitos_numero, parse_lista_processos

logger = logging.getLogger(__name__)

APP_NOME = "Extrai Processo"
APP_VERSAO = "4.0"

MODO_PROJUDI = "Baixar do Projudi"
MODO_LOCAL = "PDFs do computador"
MAX_LINHAS_LOG = 5000

# Paleta
COR_AZUL = "#1F3A5F"
COR_AZUL_CLARO = "#2E5C99"
COR_FUNDO = "#F3F5F9"
COR_CARD = "#FFFFFF"
COR_CAMPO = "#F8FAFC"
COR_BORDA = "#DDE3EC"
COR_TEXTO = "#1B2433"
COR_SUAVE = "#586377"
COR_OK = "#1A7A43"
COR_ALERTA = "#9A5B00"
COR_ERRO = "#B3321F"
FONTE = "Segoe UI"

# Uma cor por situação, usada nos contadores e nas linhas da tabela
CORES = {
    PENDENTE: COR_SUAVE,
    RODANDO: COR_AZUL_CLARO,
    OK: COR_OK,
    PULADO: COR_OK,
    SEM_ACESSO: COR_ALERTA,
    ERRO: COR_ERRO,
}
FILTROS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("todos", "Total", ()),
    (OK, "Concluídos", (OK, PULADO)),
    (SEM_ACESSO, "Sem acesso", (SEM_ACESSO,)),
    (ERRO, "Falhas", (ERRO,)),
)


def _pasta_saida_padrao() -> Path:
    return Path.home() / "Documents" / "Extrai Processo" / "Resultados"


def _pasta_bruta_padrao() -> Path:
    return Path.home() / "Documents" / "Extrai Processo" / "PDFs Brutos"


class _FilaLog(io.TextIOBase):
    """Recebe print() do processamento e repassa linhas à interface."""

    def __init__(self, fila: "queue.Queue[tuple[str, Any]]") -> None:
        super().__init__()
        self._fila = fila
        self._buf = ""

    def write(self, s: str) -> int:  # type: ignore[override]
        if not s:
            return 0
        self._buf += s
        while "\n" in self._buf:
            linha, self._buf = self._buf.split("\n", 1)
            self._fila.put(("log", linha.rstrip("\r")))
        return len(s)

    def flush(self) -> None:
        if self._buf:
            self._fila.put(("log", self._buf.rstrip("\r")))
            self._buf = ""


def _fmt_duracao(segundos: float) -> str:
    s = int(max(0, round(segundos)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _abrir(caminho: str | Path) -> None:
    try:
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    except OSError as exc:
        messagebox.showerror(APP_NOME, f"Não foi possível abrir:\n{caminho}\n\n{exc}")


def _impedir_suspensao(ativo: bool) -> None:
    """Evita que o Windows suspenda o computador no meio de um lote."""
    if sys.platform == "win32":
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if ativo else 0x80000000)


def _aviso_do_resumo(r: dict[str, Any]) -> str:
    """O que precisa de conferência humana no resultado ('' se nada)."""
    avisos = []
    if r.get("validacao") == "ALERTA":
        avisos.append("há valores em páginas que ficaram de fora")
    elif r.get("validacao") not in ("OK", None, ""):
        avisos.append("algum valor ou data do original não foi achado no PDF para leitura")
    if r.get("ordem_ok") == "NAO":
        avisos.append("ordem das páginas")
    if r.get("frases_ok") == "NAO":
        avisos.append("texto das movimentações")
    return f"Conferir: {'; '.join(avisos)}." if avisos else ""


# ---------------------------------------------------------------------------
# Aplicação
# ---------------------------------------------------------------------------
class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("light")
        self.title(f"{APP_NOME} {APP_VERSAO}")
        self.minsize(1000, 620)
        self._dimensionar()
        self.configure(fg_color=COR_FUNDO)

        self.caminho_log = configurar_log()
        self.cfg = carregar_config()
        self.pasta_saida = Path(self.cfg.get("pasta_saida") or _pasta_saida_padrao())
        self.pasta_bruta = Path(self.cfg.get("pasta_bruta") or _pasta_bruta_padrao())

        self.fila: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self.sessao = SessaoNavegador()
        self.confirmacao_login = threading.Event()
        self.rodando = False
        self.cancelar = False
        self.pausado = False
        self.fechando = False
        self.falha_geral = ""
        self.frac_atual = 0.0
        self.t0_lote: float | None = None
        self.t0_fila: float | None = None  # após o login: base da estimativa
        self.relatorio: Path | None = None

        self.modo = MODO_PROJUDI
        self.itens: dict[str, list[dict[str, Any]]] = {MODO_PROJUDI: [], MODO_LOCAL: []}
        self.pdfs_locais: list[Path] = []
        self.filtro = "todos"
        self._sinc_agendada: str | None = None

        self._montar()
        self._mostrar_acoes()
        self._atualizar_tabela()
        self.protocol("WM_DELETE_WINDOW", self._fechar)
        self.after(100, self._drenar_fila)

    def _dimensionar(self) -> None:
        """Cabe na tela mesmo em notebook pequeno ou com escala do Windows."""
        escala = self._get_window_scaling()
        w = min(1240, int(self.winfo_screenwidth() / escala) - 40)
        h = min(780, int(self.winfo_screenheight() / escala) - 90)
        self.geometry(f"{max(w, 1000)}x{max(h, 620)}")

    # ------------------------------------------------------------ componentes
    def _fonte(self, tam: int = 12, forte: bool = False) -> ctk.CTkFont:
        return ctk.CTkFont(family=FONTE, size=tam, weight="bold" if forte else "normal")

    def _rotulo(
        self, pai: Any, texto: str, *, tam: int = 12, forte: bool = False, cor: str = COR_TEXTO,
        **kw: Any,
    ) -> ctk.CTkLabel:
        kw.setdefault("anchor", "w")
        kw.setdefault("height", tam + 8)
        return ctk.CTkLabel(pai, text=texto, text_color=cor, font=self._fonte(tam, forte), **kw)

    def _botao(
        self, pai: Any, texto: str, cmd: Callable[[], None], *, primario: bool = False, **kw: Any
    ) -> ctk.CTkButton:
        estilo: dict[str, Any] = {
            "height": 40 if primario else 30,
            "corner_radius": 8,
            "font": self._fonte(13 if primario else 12, True),
            "fg_color": COR_AZUL if primario else "#E8EDF5",
            "hover_color": COR_AZUL_CLARO if primario else "#D8E1EE",
            "text_color": "white" if primario else COR_AZUL,
            "text_color_disabled": "#C9D3E2" if primario else "#8A95A7",
        }
        return ctk.CTkButton(pai, text=texto, command=cmd, **{**estilo, **kw})

    def _linha_pasta(
        self, pai: Any, titulo: str, pasta: Path, alterar: Callable[[], None],
        abrir: Callable[[], None],
    ) -> tuple[ctk.CTkFrame, ctk.CTkEntry]:
        bloco = ctk.CTkFrame(pai, fg_color="transparent")
        bloco.grid_columnconfigure(0, weight=1)
        self._rotulo(bloco, titulo, cor=COR_SUAVE).grid(row=0, column=0, columnspan=3, sticky="w")
        ent = ctk.CTkEntry(
            bloco, height=30, corner_radius=8, border_width=1, border_color=COR_BORDA,
            fg_color=COR_CAMPO, text_color=COR_TEXTO, font=self._fonte(12),
        )
        ent.grid(row=1, column=0, sticky="ew", padx=(0, 6))
        self._mostrar_caminho(ent, pasta)
        bt = self._botao(bloco, "Alterar", alterar, width=66)
        bt.grid(row=1, column=1, padx=(0, 6))
        self._travaveis.append(bt)
        self._botao(bloco, "Abrir", abrir, width=56).grid(row=1, column=2)
        return bloco, ent

    @staticmethod
    def _mostrar_caminho(ent: ctk.CTkEntry, pasta: Path) -> None:
        ent.configure(state="normal")
        ent.delete(0, "end")
        ent.insert(0, str(pasta))
        ent.configure(state="readonly")
        ent.xview_moveto(1)  # o fim do caminho é a parte que identifica a pasta

    def _caixa(self, pai: Any, texto: str, chave: str) -> ctk.CTkCheckBox:
        var = ctk.BooleanVar(value=bool(self.cfg.get(chave, False)))

        def mudou() -> None:
            self.cfg[chave] = bool(var.get())
            salvar_config(self.cfg)

        caixa = ctk.CTkCheckBox(
            pai, text=texto, variable=var, command=mudou, text_color=COR_TEXTO,
            font=self._fonte(12), fg_color=COR_AZUL, hover_color=COR_AZUL_CLARO,
            border_color="#8A95A7", border_width=2, checkbox_width=18, checkbox_height=18,
            corner_radius=4, height=24,
        )
        self._travaveis.append(caixa)
        return caixa

    # -------------------------------------------------------------- montagem
    def _montar(self) -> None:
        self._travaveis: list[Any] = []  # controles bloqueados durante o lote
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        topo = ctk.CTkFrame(self, fg_color=COR_AZUL, corner_radius=0, height=52)
        topo.grid(row=0, column=0, columnspan=2, sticky="ew")
        topo.pack_propagate(False)
        self._rotulo(topo, APP_NOME, tam=18, forte=True, cor="white").pack(side="left", padx=20)
        self.btn_encerrar = self._botao(
            topo, "Encerrar Chrome", self._encerrar_sessao, width=120, height=28,
            fg_color="#2B4A75", hover_color=COR_AZUL_CLARO, text_color="white",
        )
        self.lbl_sessao = self._rotulo(topo, "", cor="#D5DFED")
        self.lbl_sessao.pack(side="right", padx=20)

        self._montar_entrada()
        self._montar_resultados()
        self._indicar_sessao(False)

    def _montar_entrada(self) -> None:
        esq = ctk.CTkFrame(
            self, width=410, fg_color=COR_CARD, corner_radius=12, border_width=1,
            border_color=COR_BORDA,
        )
        esq.grid(row=1, column=0, sticky="nsew", padx=(16, 8), pady=16)
        esq.grid_propagate(False)
        esq.grid_columnconfigure(0, weight=1)
        esq.grid_rowconfigure(1, weight=1)

        self.seg_modo = ctk.CTkSegmentedButton(
            esq, values=[MODO_PROJUDI, MODO_LOCAL], command=self._trocar_modo, height=34,
            font=self._fonte(12, True), fg_color="#E8EDF5", unselected_color="#E8EDF5",
            unselected_hover_color="#D8E1EE", selected_color=COR_AZUL,
            selected_hover_color=COR_AZUL_CLARO, text_color=COR_AZUL,
        )
        self.seg_modo.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        self._travaveis.append(self.seg_modo)

        self.forms = {
            MODO_PROJUDI: self._form_projudi(esq),
            MODO_LOCAL: self._form_local(esq),
        }

        comum = ctk.CTkFrame(esq, fg_color="transparent")
        comum.grid(row=2, column=0, sticky="ew", padx=16)
        comum.grid_columnconfigure(0, weight=1)
        self.bloco_bruta, self.ent_bruta = self._linha_pasta(
            comum, "Pasta dos PDFs baixados", self.pasta_bruta,
            lambda: self._escolher_pasta("bruta"), lambda: self._abrir_pasta(self.pasta_bruta),
        )
        self.bloco_bruta.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        bloco_saida, self.ent_saida = self._linha_pasta(
            comum, "Pasta dos resultados", self.pasta_saida,
            lambda: self._escolher_pasta("saida"), lambda: self._abrir_pasta(self.pasta_saida),
        )
        bloco_saida.grid(row=1, column=0, sticky="ew", pady=(0, 10))

        self.acoes = ctk.CTkFrame(esq, fg_color="transparent")
        self.acoes.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 16))
        self.acoes.grid_columnconfigure((0, 1), weight=1)
        self.btn_iniciar = self._botao(self.acoes, "", self._iniciar, primario=True)
        self.btn_pausar = self._botao(self.acoes, "Pausar", self._alternar_pausa, height=40)
        self.btn_parar = self._botao(
            self.acoes, "Parar", self._pedir_cancelar, height=40, text_color=COR_ERRO,
            fg_color="#FBEBE8", hover_color="#F5D8D2",
        )
        self.aviso_login = ctk.CTkFrame(
            self.acoes, fg_color="#EAF6EE", corner_radius=8, border_width=1, border_color="#B5DCC2"
        )
        self._rotulo(
            self.aviso_login,
            "Entre no Projudi pela janela do Chrome (usuário, senha e autenticador). "
            "Quando aparecer «Serventias Disponíveis», confirme aqui.",
            wraplength=340, justify="left",
        ).pack(fill="x", padx=12, pady=(10, 8))
        self.btn_login_ok = self._botao(
            self.aviso_login, "Já fiz o login", self._confirmar_login, primario=True,
            fg_color=COR_OK, hover_color="#14613A",
        )
        self.btn_login_ok.pack(fill="x", padx=12, pady=(0, 12))

        self.seg_modo.set(self.modo)
        self.forms[self.modo].grid(row=1, column=0, sticky="nsew", padx=16)

    def _form_projudi(self, pai: Any) -> ctk.CTkFrame:
        f = ctk.CTkFrame(pai, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        f.grid_rowconfigure(3, weight=1)
        self._rotulo(f, "Serventia, como aparece no Projudi", cor=COR_SUAVE).grid(
            row=0, column=0, sticky="w"
        )
        self.cmb_serventia = ctk.CTkComboBox(
            f, values=self.cfg.get("serventias_recentes") or [""], height=32, corner_radius=8,
            border_width=1, border_color=COR_BORDA, button_color="#E8EDF5",
            button_hover_color="#D8E1EE", fg_color=COR_CAMPO, text_color=COR_TEXTO,
            font=self._fonte(12), dropdown_font=self._fonte(12),
        )
        self.cmb_serventia.set(self.cfg.get("serventia", ""))
        self.cmb_serventia.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._travaveis.append(self.cmb_serventia)

        linha = ctk.CTkFrame(f, fg_color="transparent")
        linha.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self._rotulo(linha, "Números dos processos", cor=COR_SUAVE).pack(side="left")
        for texto, cmd, w in (
            ("Limpar", self._limpar_numeros, 60),
            ("Importar…", self._importar_numeros, 80),
        ):
            b = self._botao(linha, texto, cmd, width=w, height=26)
            b.pack(side="right", padx=(6, 0))
            self._travaveis.append(b)

        self.txt_numeros = ctk.CTkTextbox(
            f, height=90, corner_radius=8, border_width=1, border_color=COR_BORDA,
            fg_color=COR_CAMPO, text_color=COR_TEXTO, font=ctk.CTkFont(family="Consolas", size=13),
        )
        self.txt_numeros.grid(row=3, column=0, sticky="nsew")
        # <<Modified>> cobre digitação, colar pelo mouse, desfazer e importação
        self.txt_numeros.bind("<<Modified>>", self._numeros_mudaram)
        self._travaveis.append(self.txt_numeros)
        self.lbl_numeros = self._rotulo(f, "", cor=COR_SUAVE, wraplength=370, justify="left")
        self.lbl_numeros.grid(row=4, column=0, sticky="w", pady=(2, 4))

        self._caixa(f, "Pedir acesso quando eu não tiver permissão", "pedir_acesso").grid(
            row=5, column=0, sticky="w"
        )
        self._caixa(f, "Pular processos que já têm resultado", "pular_concluidos").grid(
            row=6, column=0, sticky="w", pady=(2, 8)
        )
        return f

    def _form_local(self, pai: Any) -> ctk.CTkFrame:
        f = ctk.CTkFrame(pai, fg_color="transparent")
        f.grid_columnconfigure(0, weight=1)
        self._rotulo(
            f,
            "Gera o PDF para leitura a partir de autos que você já baixou. "
            "Os arquivos originais não são alterados.",
            cor=COR_SUAVE, wraplength=370, justify="left",
        ).grid(row=0, column=0, sticky="w", pady=(0, 10))
        for i, (texto, cmd) in enumerate(
            (
                ("Escolher PDFs…", self._escolher_pdfs),
                ("Escolher uma pasta…", self._escolher_pasta_pdfs),
                ("Limpar lista", self._limpar_pdfs),
            ),
            start=1,
        ):
            b = self._botao(f, texto, cmd, height=34)
            b.grid(row=i, column=0, sticky="ew", pady=(0, 6))
            self._travaveis.append(b)
        self.lbl_locais = self._rotulo(f, "Nenhum PDF escolhido.", cor=COR_SUAVE)
        self.lbl_locais.grid(row=4, column=0, sticky="w", pady=(4, 0))
        return f

    def _montar_resultados(self) -> None:
        dir_ = ctk.CTkFrame(self, fg_color="transparent")
        dir_.grid(row=1, column=1, sticky="nsew", padx=(8, 16), pady=16)
        dir_.grid_columnconfigure(0, weight=1)
        dir_.grid_rowconfigure(2, weight=1)

        # Andamento
        prog = ctk.CTkFrame(dir_, fg_color="transparent")
        prog.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        prog.grid_columnconfigure(0, weight=1)
        self.lbl_status = self._rotulo(prog, "Pronto para começar.", tam=14, forte=True)
        self.lbl_status.grid(row=0, column=0, sticky="ew")
        self.lbl_tempo = self._rotulo(prog, "", cor=COR_SUAVE, anchor="e")
        self.lbl_tempo.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.barra = ctk.CTkProgressBar(
            prog, height=8, corner_radius=4, progress_color=COR_AZUL_CLARO, fg_color="#DCE3ED"
        )
        self.barra.set(0)
        self.barra.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        # Contadores, que também filtram a tabela
        cont = ctk.CTkFrame(dir_, fg_color="transparent")
        cont.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.btn_filtro: dict[str, ctk.CTkButton] = {}
        for i, (chave, _rot, _sit) in enumerate(FILTROS):
            cont.grid_columnconfigure(i, weight=1, uniform="f")
            b = self._botao(
                cont, "", lambda c=chave: self._filtrar(c), height=38, border_width=1,
                fg_color=COR_CARD, hover_color="#EEF2F8", text_color=CORES.get(chave, COR_TEXTO),
            )
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            self.btn_filtro[chave] = b

        self.abas = ctk.CTkTabview(
            dir_, fg_color=COR_CARD, corner_radius=12, border_width=1, border_color=COR_BORDA,
            anchor="w", segmented_button_fg_color="#E8EDF5",
            segmented_button_selected_color=COR_AZUL,
            segmented_button_selected_hover_color=COR_AZUL_CLARO,
            segmented_button_unselected_color="#E8EDF5",
            segmented_button_unselected_hover_color="#D8E1EE", text_color=COR_AZUL,
            command=self._pintar_segmentos,
        )
        self.abas.grid(row=2, column=0, sticky="nsew")
        self._montar_tabela(self.abas.add("Processos"))
        self._montar_log(self.abas.add("Registro"))
        # Ações do lote inteiro, na linha das abas
        do_lote = ctk.CTkFrame(dir_, fg_color=COR_FUNDO)
        do_lote.grid(row=2, column=0, sticky="ne", padx=14, pady=(10, 0))
        self.btn_relatorio = self._botao(
            do_lote, "Relatório do lote", lambda: self.relatorio and _abrir(self.relatorio),
            width=120, height=26,
        )
        self.btn_relatorio.pack(side="right")
        self.btn_refazer = self._botao(
            do_lote, "Refazer falhas", self._refazer_falhas, width=110, height=26
        )
        self.btn_refazer.pack(side="right", padx=(6, 6))
        self._pintar_segmentos()

    def _montar_tabela(self, aba: Any) -> None:
        aba.grid_columnconfigure(0, weight=1)
        aba.grid_rowconfigure(0, weight=1)
        escala = self._get_window_scaling()
        px = lambda v: int(v * escala)  # noqa: E731
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(
            "Fila.Treeview", background=COR_CARD, fieldbackground=COR_CARD, foreground=COR_TEXTO,
            rowheight=px(30), borderwidth=0, font=(FONTE, -px(13)),
        )
        st.configure(
            "Fila.Treeview.Heading", background="#EEF2F8", foreground=COR_SUAVE, relief="flat",
            font=(FONTE, -px(12), "bold"), padding=(px(6), px(5)),
        )
        st.map("Fila.Treeview.Heading", background=[("active", "#E3E9F2")])
        st.map(
            "Fila.Treeview", background=[("selected", "#D6E4F7")],
            foreground=[("selected", COR_TEXTO)],
        )
        st.layout("Fila.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        quadro = ctk.CTkFrame(aba, fg_color="transparent")
        quadro.grid(row=0, column=0, sticky="nsew")
        quadro.grid_columnconfigure(0, weight=1)
        quadro.grid_rowconfigure(0, weight=1)
        self.tabela = ttk.Treeview(
            quadro, columns=("processo", "situacao", "paginas", "detalhe"), show="headings",
            style="Fila.Treeview", selectmode="browse",
        )
        for col, titulo, larg, minimo, estica in (
            ("processo", "Processo", 195, 150, False),
            ("situacao", "Situação", 138, 110, False),
            ("paginas", "Páginas", 88, 70, False),
            ("detalhe", "Detalhe", 240, 120, True),
        ):
            self.tabela.heading(col, text=titulo, anchor="w")
            self.tabela.column(col, width=px(larg), minwidth=px(minimo), stretch=estica, anchor="w")
        for sit, cor in CORES.items():
            self.tabela.tag_configure(sit, foreground=cor)
        self.tabela.tag_configure("conferir", foreground=COR_ALERTA)
        self.tabela.grid(row=0, column=0, sticky="nsew")
        rolagem = ctk.CTkScrollbar(
            quadro, command=self.tabela.yview, button_color="#C5CEDB",
            button_hover_color="#9FACBE",
        )
        rolagem.grid(row=0, column=1, sticky="ns")
        self.tabela.configure(yscrollcommand=rolagem.set)
        self.tabela.bind("<<TreeviewSelect>>", lambda _e: self._mostrar_detalhe())
        self.tabela.bind("<Double-1>", self._duplo_clique)
        self.tabela.bind("<Return>", lambda _e: self._abrir_do_item("leitura"))
        self.lbl_vazio = self._rotulo(
            quadro, "", cor=COR_SUAVE, tam=13, justify="center", anchor="center",
            fg_color=COR_CARD,
        )

        det = ctk.CTkFrame(aba, fg_color=COR_CAMPO, corner_radius=8)
        det.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        det.grid_columnconfigure(0, weight=1)
        self.lbl_det = self._rotulo(det, "", wraplength=620, justify="left", height=40)
        self.lbl_det.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        self.lbl_det.bind(
            "<Configure>",
            lambda e: self.lbl_det.configure(
                wraplength=max(200, int(det.winfo_width() / escala) - 30)
            ),
        )
        bts = ctk.CTkFrame(det, fg_color="transparent")
        bts.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
        self.btn_item: dict[str, ctk.CTkButton] = {}
        for chave, texto, w in (
            ("leitura", "Abrir PDF para leitura", 160),
            ("pasta", "Abrir pasta", 90),
            ("bruto", "PDF original", 96),
            ("copiar", "Copiar número", 110),
        ):
            b = self._botao(bts, texto, lambda c=chave: self._abrir_do_item(c), width=w)
            b.pack(side="left", padx=(0, 6))
            self.btn_item[chave] = b

    def _montar_log(self, aba: Any) -> None:
        aba.grid_columnconfigure(0, weight=1)
        aba.grid_rowconfigure(0, weight=1)
        self.txt_log = ctk.CTkTextbox(
            aba, fg_color="#0F1724", text_color="#D6E2F5", corner_radius=8, wrap="none",
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        self.txt_log.configure(state="disabled")
        pe = ctk.CTkFrame(aba, fg_color="transparent")
        pe.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._botao(pe, "Copiar registro", self._copiar_log, width=120).pack(side="left")
        if self.caminho_log:
            self._botao(
                pe, "Abrir log técnico", lambda: _abrir(self.caminho_log), width=130  # type: ignore[arg-type]
            ).pack(side="left", padx=(6, 0))

    def _pintar_segmentos(self) -> None:
        """Texto branco só no segmento ativo (o CTk usa uma cor para todos)."""
        for seg in (self.seg_modo, self.abas._segmented_button):
            for valor, botao in seg._buttons_dict.items():
                botao.configure(text_color="white" if valor == seg.get() else COR_AZUL)

    # ------------------------------------------------------------ estado da UI
    def _mostrar_acoes(self, aguardando_login: bool = False) -> None:
        """Mostra só os botões que fazem sentido agora."""
        for w in (self.btn_iniciar, self.btn_pausar, self.btn_parar, self.aviso_login):
            w.grid_remove()
        if not self.rodando:
            self.btn_iniciar.grid(row=0, column=0, columnspan=2, sticky="ew")
            self._atualizar_botao_iniciar()
            return
        if aguardando_login:
            self.aviso_login.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
            self.btn_login_ok.configure(state="normal")
            self.btn_parar.grid(row=1, column=0, columnspan=2, sticky="ew", padx=0)
            return
        self.btn_pausar.grid(row=1, column=0, sticky="ew", padx=(0, 4))
        self.btn_parar.grid(row=1, column=1, sticky="ew", padx=(4, 0))

    def _atualizar_botao_iniciar(self) -> None:
        if self.modo == MODO_LOCAL:
            n = len(self.pdfs_locais)
            texto = f"Processar {_plural(n, 'PDF', 'PDFs')}" if n else "Processar PDFs"
        else:
            n = len(self._numeros())
            texto = f"Baixar {_plural(n, 'processo', 'processos')}" if n else "Baixar processos"
        self.btn_iniciar.configure(text=texto)

    def _travar(self, travar: bool) -> None:
        for w in self._travaveis:
            w.configure(state="disabled" if travar else "normal")
        self.txt_numeros.configure(text_color=COR_SUAVE if travar else COR_TEXTO)

    def _indicar_sessao(self, aberta: bool, texto: str = "") -> None:
        self.sessao_aberta = aberta
        self.lbl_sessao.configure(
            text=texto or ("Chrome aberto e conectado" if aberta else "Chrome fechado")
        )
        if aberta and not self.rodando:
            self.btn_encerrar.pack(side="right", padx=(0, 16))
        else:
            self.btn_encerrar.pack_forget()

    def _status(self, texto: str, cor: str = COR_TEXTO) -> None:
        self.lbl_status.configure(text=texto, text_color=cor)

    def _trocar_modo(self, modo: str) -> None:
        if self.rodando or modo == self.modo:
            self.seg_modo.set(self.modo)
            return
        self.forms[self.modo].grid_remove()
        self.modo = modo
        self.forms[modo].grid(row=1, column=0, sticky="nsew", padx=16)
        if modo == MODO_PROJUDI:
            self.bloco_bruta.grid()
        else:
            self.bloco_bruta.grid_remove()
        self._pintar_segmentos()
        self._atualizar_botao_iniciar()
        self._filtrar("todos")

    # ------------------------------------------------------------------ tabela
    def _item(self, chave: str) -> dict[str, Any] | None:
        return next((i for i in self.itens[self.modo] if i["chave"] == chave), None)

    @staticmethod
    def _novo_item(chave: str, rotulo: str, detalhe: str = "") -> dict[str, Any]:
        return {
            "chave": chave, "rotulo": rotulo, "situacao": PENDENTE, "detalhe": detalhe,
            "resumo": None, "pdf": "",
        }

    def _valores(self, it: dict[str, Any]) -> tuple[str, str, str, str]:
        r = it["resumo"] or {}
        sit = ROTULOS[it["situacao"]]
        if it["situacao"] == OK and _aviso_do_resumo(r):
            sit = "Concluído, conferir"
        pags = f"{r['paginas']} → {r['paginas_reduzido']}" if r.get("paginas") else ""
        return it["rotulo"], sit, pags, " ".join(str(it["detalhe"]).split())

    def _tags(self, it: dict[str, Any]) -> tuple[str, ...]:
        conferir = it["situacao"] == OK and _aviso_do_resumo(it["resumo"] or {})
        return ("conferir",) if conferir else (it["situacao"],)

    def _atualizar_tabela(self) -> None:
        sits = next(s for c, _r, s in FILTROS if c == self.filtro)
        sel = self.tabela.selection()
        self.tabela.delete(*self.tabela.get_children())
        for it in self.itens[self.modo]:
            if not sits or it["situacao"] in sits:
                self.tabela.insert(
                    "", "end", iid=it["chave"], values=self._valores(it), tags=self._tags(it)
                )
        if sel and self.tabela.exists(sel[0]):
            self.tabela.selection_set(sel[0])
        if self.tabela.get_children():
            self.lbl_vazio.place_forget()
        else:
            if self.filtro != "todos":
                msg = "Nenhum item nesta situação."
            elif self.modo == MODO_LOCAL:
                msg = "Escolha os PDFs à esquerda.\nEles aparecem aqui antes de processar."
            else:
                msg = "Cole os números à esquerda.\nCada processo aparece aqui com a sua situação."
            self.lbl_vazio.configure(text=msg)
            self.lbl_vazio.place(relx=0.5, rely=0.45, anchor="center")
        self._atualizar_contadores()
        self._mostrar_detalhe()

    def _atualizar_item(self, it: dict[str, Any], *, focar: bool = False) -> None:
        if self.filtro != "todos":
            self._atualizar_tabela()
            return
        if self.tabela.exists(it["chave"]):
            self.tabela.item(it["chave"], values=self._valores(it), tags=self._tags(it))
            if focar:
                self.tabela.see(it["chave"])
        self._atualizar_contadores()
        if self.tabela.selection() == (it["chave"],):
            self._mostrar_detalhe()

    def _atualizar_contadores(self) -> None:
        itens = self.itens[self.modo]
        for chave, rotulo, sits in FILTROS:
            n = len(itens) if not sits else sum(i["situacao"] in sits for i in itens)
            ativo = chave == self.filtro
            self.btn_filtro[chave].configure(
                text=f"{rotulo}  {n}", border_color=COR_AZUL if ativo else COR_BORDA,
                fg_color="#EAF0F9" if ativo else COR_CARD,
            )
        refazer = any(i["situacao"] in (ERRO, SEM_ACESSO) for i in itens)
        self.btn_refazer.configure(state="normal" if refazer and not self.rodando else "disabled")
        self.btn_relatorio.configure(state="normal" if self.relatorio else "disabled")

    def _filtrar(self, chave: str) -> None:
        self.filtro = chave
        self._atualizar_tabela()

    def _selecionado(self) -> dict[str, Any] | None:
        sel = self.tabela.selection()
        return self._item(sel[0]) if sel else None

    def _mostrar_detalhe(self) -> None:
        it = self._selecionado()
        if it is None:
            self.lbl_det.configure(
                text="Selecione um processo para ver detalhes e abrir os arquivos.",
                text_color=COR_SUAVE,
            )
            for b in self.btn_item.values():
                b.configure(state="disabled")
            return
        r = it["resumo"] or {}
        linhas = [it["detalhe"] or ROTULOS[it["situacao"]]]
        if r.get("pag_ler") is not None:
            linhas.append(
                f"Páginas: {r['pag_ler']} para ler, {r['pag_reduzida']} de boletos e guias, "
                f"{r['pag_revisao_visual']} para revisão visual, {r['pag_ignorar']} deixadas de fora."
            )
        self.lbl_det.configure(text="\n".join(linhas), text_color=COR_TEXTO)
        for chave, b in self.btn_item.items():
            b.configure(state="normal" if self._alvo(it, chave) else "disabled")

    def _alvo(self, it: dict[str, Any], qual: str) -> Any:
        if qual == "copiar":
            return (it["resumo"] or {}).get("processo") or it["rotulo"]
        if qual == "bruto":
            return it["pdf"] if it["pdf"] and Path(it["pdf"]).is_file() else None
        pasta = (it["resumo"] or {}).get("pasta")
        if not pasta or not Path(pasta).is_dir():
            return None
        return pasta if qual == "pasta" else pdf_leitura_da_pasta(Path(pasta))

    def _abrir_do_item(self, qual: str) -> None:
        it = self._selecionado()
        alvo = self._alvo(it, qual) if it else None
        if not alvo:
            return
        if qual == "copiar":
            self.clipboard_clear()
            self.clipboard_append(str(alvo))
        else:
            _abrir(alvo)

    def _duplo_clique(self, evento: Any) -> None:
        if self.tabela.identify_row(evento.y):
            self._abrir_do_item("leitura")

    # ---------------------------------------------------------------- entradas
    def _numeros(self) -> list[str]:
        return parse_lista_processos(self.txt_numeros.get("1.0", "end"))

    def _numeros_mudaram(self, _evento: Any = None) -> None:
        if not self.txt_numeros.edit_modified():
            return
        self.txt_numeros.edit_modified(False)
        if self._sinc_agendada:
            self.after_cancel(self._sinc_agendada)
        self._sinc_agendada = self.after(250, self._sincronizar_numeros)

    def _sincronizar_numeros(self) -> None:
        """Reflete o texto na tabela, preservando o que já foi concluído."""
        self._sinc_agendada = None
        if self.rodando:
            return
        numeros = self._numeros()
        incompletos, invalidos = avaliar_numeros(numeros)
        atuais = {i["chave"]: i for i in self.itens[MODO_PROJUDI]}
        novos = []
        for n in numeros:
            it = atuais.pop(digitos_numero(n), None) or self._novo_item(digitos_numero(n), n)
            if it["situacao"] == PENDENTE:
                it["detalhe"] = (
                    "O dígito verificador não confere. Verifique se há erro de digitação."
                    if n in invalidos
                    else "Número incompleto; o Projudi pode não achar."
                    if n in incompletos
                    else ""
                )
            novos.append(it)
        self.itens[MODO_PROJUDI] = novos + [
            i for i in atuais.values() if i["situacao"] != PENDENTE
        ]
        partes = [_plural(len(numeros), "número", "números")] if numeros else []
        if invalidos:
            partes.append(f"{len(invalidos)} com dígito verificador errado")
        if incompletos:
            partes.append(_plural(len(incompletos), "incompleto", "incompletos"))
        self.lbl_numeros.configure(
            text=", ".join(partes) if partes else "Um por linha, ou cole direto de uma planilha.",
            text_color=COR_ALERTA if invalidos or incompletos else COR_SUAVE,
        )
        if self.modo == MODO_PROJUDI:
            self._atualizar_tabela()
            self._atualizar_botao_iniciar()

    def _definir_numeros(self, texto: str) -> None:
        self.txt_numeros.delete("1.0", "end")
        self.txt_numeros.insert("1.0", texto)
        self._sincronizar_numeros()

    def _limpar_numeros(self) -> None:
        self.itens[MODO_PROJUDI] = []
        self._definir_numeros("")

    def _importar_numeros(self) -> None:
        caminho = filedialog.askopenfilename(
            title="Lista de processos",
            filetypes=[("Texto ou CSV", "*.txt *.csv"), ("Todos os arquivos", "*.*")],
        )
        if not caminho:
            return
        try:
            dados = Path(caminho).read_bytes()[:5_000_000]
        except OSError as exc:
            messagebox.showerror(APP_NOME, f"Não foi possível ler o arquivo:\n{exc}")
            return
        try:
            texto = dados.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = dados.decode("cp1252", errors="replace")
        achados = achar_processos(texto)
        if not achados:
            messagebox.showinfo(APP_NOME, "Não achei números de processo no arquivo.")
            return
        self._definir_numeros("\n".join(dict.fromkeys(self._numeros() + achados)))

    def _escolher_pdfs(self) -> None:
        nomes = filedialog.askopenfilenames(title="Escolha os PDFs", filetypes=[("PDF", "*.pdf")])
        self._adicionar_pdfs([Path(n) for n in nomes])

    def _escolher_pasta_pdfs(self) -> None:
        pasta = filedialog.askdirectory(title="Pasta com os PDFs dos autos")
        if not pasta:
            return
        try:
            achados = sorted(p for p in Path(pasta).iterdir() if p.suffix.lower() == ".pdf")
        except OSError as exc:
            messagebox.showerror(APP_NOME, f"Não foi possível ler a pasta:\n{exc}")
            return
        if not achados:
            messagebox.showinfo(APP_NOME, "Não há PDFs nesta pasta.")
            return
        self._adicionar_pdfs(achados)

    def _adicionar_pdfs(self, pdfs: list[Path]) -> None:
        if not pdfs:
            return
        self.pdfs_locais = list(dict.fromkeys(self.pdfs_locais + pdfs))
        self._sincronizar_locais()

    def _limpar_pdfs(self) -> None:
        self.pdfs_locais = []
        self.itens[MODO_LOCAL] = []
        self._sincronizar_locais()

    def _sincronizar_locais(self) -> None:
        atuais = {i["chave"]: i for i in self.itens[MODO_LOCAL]}
        self.itens[MODO_LOCAL] = [
            atuais.get(str(p)) or {**self._novo_item(str(p), p.name), "pdf": str(p)}
            for p in self.pdfs_locais
        ]
        n = len(self.pdfs_locais)
        self.lbl_locais.configure(
            text=_plural(n, "PDF escolhido.", "PDFs escolhidos.") if n else "Nenhum PDF escolhido."
        )
        self._atualizar_tabela()
        self._atualizar_botao_iniciar()

    # ------------------------------------------------------------------ pastas
    def _escolher_pasta(self, qual: str) -> None:
        atual = self.pasta_bruta if qual == "bruta" else self.pasta_saida
        escolhida = filedialog.askdirectory(
            title="Pasta dos PDFs baixados" if qual == "bruta" else "Pasta dos resultados",
            initialdir=str(atual if atual.exists() else Path.home()),
        )
        if not escolhida:
            return
        pasta = Path(escolhida)
        if qual == "bruta":
            self.pasta_bruta = pasta
        else:
            self.pasta_saida = pasta
        self._mostrar_caminho(self.ent_bruta if qual == "bruta" else self.ent_saida, pasta)
        self.cfg[f"pasta_{qual}"] = str(pasta)
        salvar_config(self.cfg)

    @staticmethod
    def _abrir_pasta(pasta: Path) -> None:
        try:
            pasta.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_NOME, f"Não foi possível criar a pasta:\n{exc}")
            return
        _abrir(pasta)

    @staticmethod
    def _garantir_escrita(pasta: Path) -> bool:
        try:
            pasta.mkdir(parents=True, exist_ok=True)
            teste = pasta / ".teste_escrita"
            teste.write_text("ok", encoding="utf-8")
            teste.unlink()
            return True
        except OSError as exc:
            messagebox.showerror(
                APP_NOME, f"Não consigo gravar nesta pasta:\n{pasta}\n\n{exc}\n\nEscolha outra."
            )
            return False

    # ---------------------------------------------------------------- execução
    def _iniciar(self) -> None:
        if self.rodando:
            return
        if self.modo == MODO_LOCAL:
            self._iniciar_local()
        else:
            self._iniciar_projudi()

    def _iniciar_local(self) -> None:
        if not self.pdfs_locais:
            messagebox.showinfo(APP_NOME, "Escolha ao menos um PDF.")
            return
        if not self._garantir_escrita(self.pasta_saida):
            return
        pdfs = list(self.pdfs_locais)
        self.itens[MODO_LOCAL] = []
        self._sincronizar_locais()
        self._comecar("Preparando…")
        self._em_segundo_plano(
            lambda ev: processar_locais(
                pdfs, self.pasta_saida, cancelar=lambda: self.cancelar,
                pausado=lambda: self.pausado, on_evento=ev,
            )
        )

    def _iniciar_projudi(self) -> None:
        serventia = self.cmb_serventia.get().strip()
        if not serventia:
            messagebox.showinfo(APP_NOME, "Informe a serventia, como aparece no Projudi.")
            return
        numeros = self._numeros()
        if not numeros:
            messagebox.showinfo(APP_NOME, "Informe ao menos um número de processo.")
            return
        _incompletos, invalidos = avaliar_numeros(numeros)
        if invalidos and not messagebox.askyesno(
            APP_NOME,
            "O dígito verificador destes números não confere, o que indica erro de digitação:\n\n"
            + "\n".join(invalidos[:10])
            + ("\n…" if len(invalidos) > 10 else "")
            + "\n\nContinuar mesmo assim?",
        ):
            return
        if not self._garantir_escrita(self.pasta_bruta) or not self._garantir_escrita(
            self.pasta_saida
        ):
            return
        self.cfg["serventia"] = serventia
        lembrar_serventia(self.cfg, serventia)
        salvar_config(self.cfg)
        self.cmb_serventia.configure(values=self.cfg["serventias_recentes"])

        itens = [self._novo_item(digitos_numero(n), n) for n in numeros]
        if self.cfg.get("pular_concluidos"):
            for it in itens:
                existente = resultado_existente(self.pasta_saida, it["rotulo"])
                if existente:
                    it.update(
                        situacao=PULADO, detalhe="Já tinha resultado; não foi baixado de novo.",
                        resumo={"pasta": str(existente.parent)},
                    )
        self.itens[MODO_PROJUDI] = itens
        self.filtro = "todos"
        self._atualizar_tabela()
        pendentes = [i["rotulo"] for i in itens if i["situacao"] == PENDENTE]
        if not pendentes:
            self._status("Todos os processos da lista já têm resultado.", COR_OK)
            return

        self._comecar("Abrindo o Projudi…")
        pasta_bruta, pasta_saida = self.pasta_bruta, self.pasta_saida
        pedir_acesso = bool(self.cfg.get("pedir_acesso"))
        self._em_segundo_plano(
            lambda ev: executar_captura(
                pendentes, serventia=serventia, pasta_bruta=pasta_bruta, pasta_saida=pasta_saida,
                pedir_acesso=pedir_acesso, cancelar=lambda: self.cancelar,
                pausado=lambda: self.pausado, confirmacao_login=self.confirmacao_login,
                on_evento=ev, sessao=self.sessao,
            )
        )

    def _comecar(self, status: str) -> None:
        self.rodando = True
        self.cancelar = False
        self.pausado = False
        self.confirmacao_login.clear()
        self.falha_geral = ""
        self.relatorio = None
        self.frac_atual = 0.0
        self.t0_lote = time.monotonic()
        self.t0_fila = time.monotonic() if self.modo == MODO_LOCAL else None
        self.barra.set(0)
        self._travar(True)
        self.btn_pausar.configure(text="Pausar", state="normal")
        self.btn_parar.configure(text="Parar", state="normal")
        self._mostrar_acoes()
        self._indicar_sessao(self.sessao_aberta)
        self._status(status)
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self._atualizar_contadores()
        self._tick_tempo(self.t0_lote)

    def _em_segundo_plano(self, tarefa: Callable[[Callable[[str, Any], None]], Any]) -> None:
        def ao_evento(tipo: str, dado: Any) -> None:
            self.fila.put((tipo, dado))

        def trabalho() -> None:
            escritor = _FilaLog(self.fila)
            _impedir_suspensao(True)
            try:
                with redirect_stdout(escritor), redirect_stderr(escritor):
                    tarefa(ao_evento)
            except Exception as exc:  # noqa: BLE001
                logger.error("Erro inesperado no lote:\n%s", traceback.format_exc())
                self.fila.put(("erro", {"numero": "", "mensagem": str(exc)}))
            finally:
                _impedir_suspensao(False)
                escritor.flush()
                self.fila.put(("terminou", self.sessao.viva()))

        threading.Thread(target=trabalho, daemon=True, name="lote").start()

    def _confirmar_login(self) -> None:
        """Sinaliza à thread da captura que o login manual terminou."""
        if not self.rodando:
            return
        self.btn_login_ok.configure(state="disabled")
        self._status("Conferindo a lista de serventias…")
        self._log("Login confirmado no painel.")
        self.confirmacao_login.set()

    def _alternar_pausa(self) -> None:
        if not self.rodando or self.cancelar:
            return
        self.pausado = not self.pausado
        self.btn_pausar.configure(text="Continuar" if self.pausado else "Pausar")
        self._status(
            "Pausando ao fim da etapa atual…" if self.pausado else "Retomando…",
            COR_ALERTA if self.pausado else COR_TEXTO,
        )

    def _pedir_cancelar(self) -> None:
        self.cancelar = True
        self.pausado = False  # libera a espera da pausa para o Parar agir
        self._status("Parando no próximo ponto seguro…", COR_ALERTA)
        self.btn_parar.configure(text="Parando…", state="disabled")
        self.btn_pausar.configure(state="disabled")

    def _refazer_falhas(self) -> None:
        if self.rodando:
            return
        alvo = [i for i in self.itens[self.modo] if i["situacao"] in (ERRO, SEM_ACESSO)]
        if not alvo:
            return
        self.filtro = "todos"
        if self.modo == MODO_LOCAL:
            self.pdfs_locais = [Path(i["chave"]) for i in alvo]
        else:
            self.itens[MODO_PROJUDI] = []
            self._definir_numeros("\n".join(i["rotulo"] for i in alvo))
        self._iniciar()

    # ------------------------------------------------------- eventos do lote
    def _drenar_fila(self) -> None:
        # Limite por ciclo: um PDF grande gera muitas linhas e travaria a janela.
        for _ in range(200):
            try:
                tipo, dado = self.fila.get_nowait()
            except queue.Empty:
                break
            try:
                self._tratar_evento(tipo, dado)
            except Exception:  # noqa: BLE001 — um evento ruim não pode congelar o painel
                logger.error("Falha ao tratar %r:\n%s", tipo, traceback.format_exc())
        if not self.fechando:
            self.after(100, self._drenar_fila)

    def _tratar_evento(self, tipo: str, dado: Any) -> None:
        if tipo == "log":
            self._log(str(dado))
            self._progresso_da_linha(str(dado))
            return
        if tipo == "aguardando_login":
            self._mostrar_acoes(aguardando_login=True)
            self._indicar_sessao(False, "Aguardando login")
            self._status("Faça o login no Chrome para continuar.", COR_ALERTA)
            self.bell()
            return
        if tipo == "login_ok":
            self._mostrar_acoes()
            self._indicar_sessao(True)
            self._status("Login feito. Abrindo a serventia…")
            return
        if tipo == "pausado":
            self._status(
                "Pausado. Clique em Continuar para retomar." if dado else "Retomando…",
                COR_ALERTA if dado else COR_TEXTO,
            )
            return
        if tipo == "terminou":
            self._finalizar(bool(dado))
            return

        d = dado if isinstance(dado, dict) else {}
        bruto = str(d.get("numero") or "")
        it = self._item(bruto if self.modo == MODO_LOCAL else digitos_numero(bruto))
        if tipo == "erro" and not bruto:
            self.falha_geral = str(d.get("mensagem") or "erro desconhecido")
            self._log(f"FALHA: {self.falha_geral}")
            return
        if it is None:
            return
        if tipo == "inicio_processo":
            self.t0_fila = self.t0_fila or time.monotonic()
            self.frac_atual = 0.0
            it.update(situacao=RODANDO, detalhe="")
            self._status(
                f"{int(d.get('indice', 0)) + 1} de {int(d.get('total', 0))}: {it['rotulo']}"
            )
            self._atualizar_item(it, focar=True)
        elif tipo == "pdf_baixado":
            it.update(pdf=str(d.get("path") or ""), detalhe="PDF baixado; montando a leitura…")
            self._atualizar_item(it)
        elif tipo == "sucesso":
            resumo = d.get("resumo") or {}
            it.update(
                situacao=OK, resumo=resumo, pdf=str(d.get("pdf") or it["pdf"]),
                detalhe=_aviso_do_resumo(resumo),
            )
            self._atualizar_item(it)
        elif tipo in ("sem_acesso", "erro"):
            it.update(
                situacao=SEM_ACESSO if tipo == "sem_acesso" else ERRO,
                detalhe=str(d.get("mensagem") or "Erro sem descrição; veja o Registro."),
            )
            if d.get("pdf"):
                it["pdf"] = str(d["pdf"])
            self._atualizar_item(it)
        self._atualizar_barra()

    def _log(self, linha: str) -> None:
        no_fim = self.txt_log.yview()[1] >= 0.999
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", linha + "\n")
        sobra = int(self.txt_log.index("end-1c").split(".")[0]) - MAX_LINHAS_LOG
        if sobra > 0:
            self.txt_log.delete("1.0", f"{sobra + 1}.0")
        self.txt_log.configure(state="disabled")
        if no_fim:  # não puxa a rolagem de quem está lendo linhas antigas
            self.txt_log.see("end")

    def _copiar_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.txt_log.get("1.0", "end-1c"))

    def _progresso_da_linha(self, linha: str) -> None:
        m = re.search(r"(Extração|Triagem|OCR/PNG):\s*(\d+)/(\d+)", linha)
        if m:
            a, b = int(m.group(2)), max(1, int(m.group(3)))
            base, peso = {"Extração": (0.0, 0.4), "Triagem": (0.4, 0.35), "OCR/PNG": (0.75, 0.1)}[
                m.group(1)
            ]
            self.frac_atual = max(self.frac_atual, min(0.95, base + peso * a / b))
            self._atualizar_barra()
        elif "[PRESERVACAO]" in linha or "PDF para leitura" in linha:
            self.frac_atual = max(self.frac_atual, 0.95)
            self._atualizar_barra()

    def _contagem(self) -> tuple[int, int]:
        """(encerrados neste lote, total do lote), sem contar os pulados."""
        lote = [i for i in self.itens[self.modo] if i["situacao"] != PULADO]
        return sum(i["situacao"] not in (PENDENTE, RODANDO) for i in lote), len(lote)

    def _atualizar_barra(self) -> None:
        feitos, total = self._contagem()
        if total:
            rodando = any(i["situacao"] == RODANDO for i in self.itens[self.modo])
            self.barra.set(min(1.0, (feitos + (self.frac_atual if rodando else 0)) / total))

    def _tick_tempo(self, t0: float) -> None:
        if not self.rodando or self.t0_lote != t0:
            return
        agora = time.monotonic()
        texto = _fmt_duracao(agora - t0)
        feitos, total = self._contagem()
        if self.t0_fila and 0 < feitos < total and not self.pausado:
            media = (agora - self.t0_fila) / feitos
            texto += f"  (faltam cerca de {_fmt_duracao(media * (total - feitos))})"
        self.lbl_tempo.configure(text=texto)
        self.after(1000, self._tick_tempo, t0)

    def _finalizar(self, sessao_viva: bool) -> None:
        if not self.rodando:
            return
        self.rodando = False
        self.pausado = False
        duracao = _fmt_duracao(time.monotonic() - (self.t0_lote or time.monotonic()))
        itens = self.itens[self.modo]
        for it in itens:
            if it["situacao"] == RODANDO:
                it.update(situacao=PENDENTE, detalhe="Interrompido antes de terminar.")

        avisos = self._gravar_arquivos_do_lote(itens)
        self._travar(False)
        self._mostrar_acoes()
        self._indicar_sessao(sessao_viva)
        self._atualizar_tabela()
        self._atualizar_barra()
        self.lbl_tempo.configure(text=f"Duração: {duracao}")

        conta = {s: sum(i["situacao"] == s for i in itens) for s in ROTULOS}
        partes = [_plural(conta[OK], "concluído", "concluídos")]
        if conta[SEM_ACESSO]:
            partes.append(f"{conta[SEM_ACESSO]} sem acesso")
        if conta[ERRO]:
            partes.append(_plural(conta[ERRO], "falha", "falhas"))
        if conta[PENDENTE]:
            partes.append(_plural(conta[PENDENTE], "não processado", "não processados"))
        resumo = ", ".join(partes) + "."
        if self.falha_geral:
            self._status(f"Interrompido: {self.falha_geral}", COR_ERRO)
        elif self.cancelar:
            self._status(f"Parado. {resumo}", COR_ALERTA)
        else:
            tudo_ok = not (conta[SEM_ACESSO] or conta[ERRO] or conta[PENDENTE])
            self._status(f"Terminado: {resumo}", COR_OK if tudo_ok else COR_ALERTA)
        self._log(f"{resumo} Duração: {duracao}.")
        self.bell()
        if self.falha_geral or avisos:
            messagebox.showwarning(
                APP_NOME,
                "\n\n".join(
                    ([f"O lote foi interrompido:\n{self.falha_geral}"] if self.falha_geral else [])
                    + avisos
                ),
            )

    def _gravar_arquivos_do_lote(self, itens: list[dict[str, Any]]) -> list[str]:
        """Grava resumos e relatório. Devolve avisos para o usuário."""
        avisos: list[str] = []
        resumos = [i["resumo"] for i in itens if i["situacao"] == OK]
        try:
            if resumos:
                preprocessar.escrever_resumos(resumos, self.pasta_saida, acumular=True)
        except PermissionError:
            avisos.append(
                "O resumo_geral.csv não foi atualizado porque está aberto em outro programa. "
                "Os dados deste lote estão no relatório do lote."
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Falha ao gravar resumos:\n%s", traceback.format_exc())
            avisos.append(f"Não foi possível gravar o resumo_geral.csv: {exc}")
        # Se nada chegou a ser tentado (login cancelado), não há o que relatar.
        if any(i["situacao"] in (OK, ERRO, SEM_ACESSO) for i in itens):
            try:
                self.relatorio = gravar_relatorio_lote(itens, self.pasta_saida)
            except OSError as exc:
                avisos.append(f"Não foi possível gravar o relatório do lote: {exc}")
        return avisos

    # ---------------------------------------------------------- encerramento
    def _encerrar_sessao(self) -> None:
        if self.rodando:
            return
        self._indicar_sessao(False)
        threading.Thread(target=self.sessao.encerrar, daemon=True).start()

    def _fechar(self) -> None:
        if self.rodando and not messagebox.askyesno(
            APP_NOME,
            "Há um lote em andamento. Fechar agora interrompe o processo atual "
            "e fecha o Chrome.\n\nFechar mesmo assim?",
        ):
            return
        self.cancelar = True
        self.pausado = False
        self.fechando = True
        self.withdraw()
        self.update_idletasks()
        # Não deixa um Chrome logado no Projudi aberto sem controle.
        self.sessao.encerrar()
        self.destroy()


def _autoteste(pdf: str, saida: str) -> int:
    """Teste sem janela do executável: processa 1 PDF e grava autoteste.txt."""
    pasta = Path(saida)
    pasta.mkdir(parents=True, exist_ok=True)
    try:
        r = preprocessar.processar_pdf(Path(pdf), pasta)
        linhas = [f"{k}={r.get(k)}" for k in ("processo", "paginas", "paginas_reduzido", "n_marcadores", "validacao", "ordem_ok", "frases_ok", "fonte_usada", "aviso_fonte")]
        (pasta / "autoteste.txt").write_text("\n".join(linhas), encoding="utf-8")
        return 0
    except Exception:  # noqa: BLE001
        (pasta / "autoteste.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return 1


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--autoteste":
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = _autoteste(sys.argv[2], sys.argv[3])
        raise SystemExit(code)
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
