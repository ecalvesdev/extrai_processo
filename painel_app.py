"""Extrai Processo — painel desktop (um único .exe, sem instalar nada).

Interface gráfica local (customtkinter) sobre o pré-processador Projudi e
captura RPA (login manual) de PDFs no Projudi/TJGO.
Gera: <numero>_Para_Leitura.pdf, relatórios CSV, linha do tempo, cobertura etc.
na pasta escolhida pelo usuário (a escolha fica salva entre execuções).
"""

from __future__ import annotations

import io
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

import preprocessar
from projudi.orquestrador import executar_captura
from projudi.util import parse_lista_processos

APP_NOME = "Extrai Processo"
APP_VERSAO = "3.5"

# Paleta
COR_AZUL = "#1F3A5F"
COR_AZUL_CLARO = "#2E5C99"
COR_FUNDO = "#F3F5F9"
COR_CARD = "#FFFFFF"
COR_BORDA = "#DDE3EC"
COR_TEXTO = "#1B2433"
COR_SUAVE = "#6B778A"
COR_OK = "#1E8E4E"
COR_ALERTA = "#C77D00"
COR_ERRO = "#C0392B"


# ---------------------------------------------------------------------------
# Configuração persistente
# ---------------------------------------------------------------------------
def _pasta_config() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "ExtraiProcesso"


def _pasta_saida_padrao() -> Path:
    return Path.home() / "Documents" / "Extrai Processo" / "Resultados"


def _pasta_bruta_padrao() -> Path:
    return Path.home() / "Documents" / "Extrai Processo" / "PDFs Brutos"


def carregar_config() -> dict[str, Any]:
    f = _pasta_config() / "config.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def salvar_config(cfg: dict[str, Any]) -> None:
    try:
        pasta = _pasta_config()
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / "config.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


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
        return f"{h}h {m:02d}m {sec:02d}s"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def _abrir(caminho: str | Path) -> None:
    try:
        os.startfile(str(caminho))  # type: ignore[attr-defined]
    except OSError as exc:
        messagebox.showerror(APP_NOME, f"Não foi possível abrir:\n{caminho}\n\n{exc}")


# ---------------------------------------------------------------------------
# Aplicação
# ---------------------------------------------------------------------------
class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("light")
        self.title(f"{APP_NOME} {APP_VERSAO}")
        self.geometry("1120x780")
        self.minsize(980, 700)
        self.configure(fg_color=COR_FUNDO)

        self.cfg = carregar_config()
        self.pasta_saida = Path(self.cfg.get("pasta_saida") or _pasta_saida_padrao())
        self.pasta_bruta = Path(self.cfg.get("pasta_bruta") or _pasta_bruta_padrao())
        self.serventia = str(self.cfg.get("serventia") or "")
        self.pedir_acesso = bool(self.cfg.get("pedir_acesso", False))

        self.fila: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self.rodando = False
        self.modo_projudi = True
        self.cancelar = False
        self.pausado = False
        self.confirmacao_login = threading.Event()
        self.aguardando_login = False
        self.resumos: list[dict[str, Any]] = []
        self.total_proc = 0
        self.feitos = 0
        self.frac_atual = 0.0
        self.t0_lote: float | None = None
        self.t0_fila: float | None = None  # após login / 1º processo
        self.duracao_final: float | None = None

        self._montar()
        self.after(100, self._drenar_fila)

    # ------------------------------------------------------------------ UI
    def _card(self, pai: Any, titulo: str, numero: str = "") -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            pai, fg_color=COR_CARD, corner_radius=14, border_width=1, border_color=COR_BORDA
        )
        topo = ctk.CTkFrame(card, fg_color="transparent")
        topo.pack(fill="x", padx=18, pady=(14, 6))
        if numero:
            ctk.CTkLabel(
                topo,
                text=numero,
                width=26,
                height=26,
                corner_radius=13,
                fg_color=COR_AZUL,
                text_color="white",
                font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(
            topo,
            text=titulo,
            text_color=COR_TEXTO,
            font=ctk.CTkFont(size=15, weight="bold"),
        ).pack(side="left")
        return card

    def _botao(self, pai: Any, texto: str, cmd: Any, primario: bool = False, **kw: Any) -> ctk.CTkButton:
        if primario:
            return ctk.CTkButton(
                pai,
                text=texto,
                command=cmd,
                fg_color=COR_AZUL,
                hover_color=COR_AZUL_CLARO,
                text_color="white",
                corner_radius=10,
                height=38,
                font=ctk.CTkFont(size=13, weight="bold"),
                **kw,
            )
        return ctk.CTkButton(
            pai,
            text=texto,
            command=cmd,
            fg_color="#EAEFF6",
            hover_color="#DCE5F2",
            text_color=COR_AZUL,
            corner_radius=10,
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            **kw,
        )

    def _linha_pasta(
        self,
        pai: Any,
        var: ctk.StringVar,
        alterar: Any,
        abrir: Any,
        ajuda: str,
    ) -> None:
        linha = ctk.CTkFrame(pai, fg_color="transparent")
        linha.pack(fill="x", padx=18, pady=(0, 4))
        ent = ctk.CTkEntry(
            linha,
            textvariable=var,
            state="readonly",
            height=36,
            corner_radius=8,
            border_color=COR_BORDA,
            fg_color="#F8FAFC",
            text_color=COR_TEXTO,
        )
        ent.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._botao(linha, "Alterar…", alterar).pack(side="left", padx=(0, 6))
        self._botao(linha, "Abrir", abrir).pack(side="left")
        ctk.CTkLabel(
            pai,
            text=ajuda,
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            wraplength=430,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 10))

    def _montar(self) -> None:
        # Cabeçalho
        topo = ctk.CTkFrame(self, fg_color=COR_AZUL, corner_radius=0, height=76)
        topo.pack(fill="x")
        topo.pack_propagate(False)
        ctk.CTkLabel(
            topo,
            text=APP_NOME,
            text_color="white",
            font=ctk.CTkFont(size=24, weight="bold"),
        ).pack(side="left", padx=28, pady=(14, 0), anchor="w")
        ctk.CTkLabel(
            topo,
            text="Captura Projudi + pré-processamento  ·  PDF para leitura",
            text_color="#B9C8DE",
            font=ctk.CTkFont(size=12),
        ).pack(side="left", padx=(0, 0), pady=(22, 0), anchor="w")

        corpo = ctk.CTkFrame(self, fg_color="transparent")
        corpo.pack(fill="both", expand=True, padx=22, pady=18)
        corpo.grid_columnconfigure(0, weight=5, uniform="c")
        corpo.grid_columnconfigure(1, weight=6, uniform="c")
        corpo.grid_rowconfigure(0, weight=1)

        esq = ctk.CTkFrame(corpo, fg_color="transparent")
        esq.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        dir_ = ctk.CTkFrame(corpo, fg_color="transparent")
        dir_.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        painel = ctk.CTkFrame(
            esq,
            fg_color=COR_CARD,
            corner_radius=14,
            border_width=1,
            border_color=COR_BORDA,
        )
        painel.pack(fill="both", expand=True)
        self._montar_painel_projudi(painel)

        # ---- Direita: abas
        self.abas = ctk.CTkTabview(
            dir_,
            fg_color=COR_CARD,
            corner_radius=14,
            border_width=1,
            border_color=COR_BORDA,
            segmented_button_fg_color="#EAEFF6",
            segmented_button_selected_color=COR_AZUL,
            segmented_button_selected_hover_color=COR_AZUL_CLARO,
            segmented_button_unselected_color=COR_AZUL_CLARO,
            segmented_button_unselected_hover_color="#3A6DB0",
            text_color="white",
        )
        self.abas.pack(fill="both", expand=True)
        self.abas.add("Resultados")
        self.abas.add("Sucessos")
        self.abas.add("Sem acesso")
        self.abas.add("Andamento (log)")
        self.res_frame = ctk.CTkScrollableFrame(self.abas.tab("Resultados"), fg_color="transparent")
        self.res_frame.pack(fill="both", expand=True)
        self.lbl_res_vazio = ctk.CTkLabel(
            self.res_frame,
            text="Os resultados aparecem aqui, com atalhos para abrir\n"
            "o PDF para leitura e a pasta de cada processo.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
            justify="center",
        )
        self.lbl_res_vazio.pack(pady=60)

        self.lista_sucessos = ctk.CTkScrollableFrame(
            self.abas.tab("Sucessos"), fg_color="transparent"
        )
        self.lista_sucessos.pack(fill="both", expand=True)
        self.lbl_sucessos_vazio = ctk.CTkLabel(
            self.lista_sucessos,
            text="Nenhum download concluído ainda.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
        )
        self.lbl_sucessos_vazio.pack(pady=40)

        self.lista_sem_acesso = ctk.CTkScrollableFrame(
            self.abas.tab("Sem acesso"), fg_color="transparent"
        )
        self.lista_sem_acesso.pack(fill="both", expand=True)
        self.lbl_sem_acesso_vazio = ctk.CTkLabel(
            self.lista_sem_acesso,
            text="Nenhum processo sem acesso ainda.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
        )
        self.lbl_sem_acesso_vazio.pack(pady=40)

        self.txt_log = ctk.CTkTextbox(
            self.abas.tab("Andamento (log)"),
            fg_color="#0F1724",
            text_color="#D6E2F5",
            font=ctk.CTkFont(family="Consolas", size=11),
            corner_radius=10,
            wrap="none",
        )
        self.txt_log.pack(fill="both", expand=True)
        self.txt_log.configure(state="disabled")

        self.sucessos_itens: list[str] = []
        self.sem_acesso_itens: list[str] = []

    def _montar_painel_projudi(self, pai: Any) -> None:
        wrap = ctk.CTkScrollableFrame(pai, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=4, pady=4)

        c0 = self._card(wrap, "Serventia e processos", "1")
        c0.pack(fill="x", padx=4, pady=(4, 0))
        ctk.CTkLabel(
            c0,
            text="Serventia (exatamente como no Projudi)",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 2))
        self.var_serventia = ctk.StringVar(value=self.serventia)
        self.ent_serventia = ctk.CTkEntry(
            c0,
            textvariable=self.var_serventia,
            height=36,
            corner_radius=8,
            border_color=COR_BORDA,
            fg_color="#F8FAFC",
            text_color=COR_TEXTO,
            placeholder_text="Ex.: Central Única de Contadores - Cobrança de Custas Cíveis",
        )
        self.ent_serventia.pack(fill="x", padx=18, pady=(0, 8))
        self.ent_serventia.bind("<FocusOut>", lambda _e: self._persistir_serventia())

        ctk.CTkLabel(
            c0,
            text="Números de processo (um por linha)",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 2))
        self.txt_numeros = ctk.CTkTextbox(
            c0,
            height=90,
            corner_radius=8,
            border_width=1,
            border_color=COR_BORDA,
            fg_color="#F8FAFC",
            text_color=COR_TEXTO,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.txt_numeros.pack(fill="x", padx=18, pady=(0, 6))
        self.txt_numeros.bind("<KeyRelease>", lambda _e: self._atualizar_fila_processos())
        barra_fila = ctk.CTkFrame(c0, fg_color="transparent")
        barra_fila.pack(fill="x", padx=18, pady=(0, 4))
        self.lbl_fila_qtd = ctk.CTkLabel(
            barra_fila,
            text="Fila: 0 processo(s)",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.lbl_fila_qtd.pack(side="left")
        self._botao(barra_fila, "Atualizar fila", self._atualizar_fila_processos, width=110).pack(
            side="right"
        )
        self.lista_fila = ctk.CTkScrollableFrame(
            c0,
            fg_color="#F8FAFC",
            corner_radius=8,
            border_width=1,
            border_color=COR_BORDA,
            height=100,
        )
        self.lista_fila.pack(fill="x", padx=18, pady=(0, 14))
        self.lbl_fila_vazio = ctk.CTkLabel(
            self.lista_fila,
            text="Digite os números acima (um por linha) para montar a fila.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
        )
        self.lbl_fila_vazio.pack(pady=16)

        c1 = self._card(wrap, "Pastas", "2")
        c1.pack(fill="x", padx=4, pady=(14, 0))
        ctk.CTkLabel(
            c1,
            text="PDFs brutos (download do Projudi)",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 2))
        self.var_bruta = ctk.StringVar(value=str(self.pasta_bruta))
        self._linha_pasta(
            c1,
            self.var_bruta,
            self._escolher_bruta,
            self._abrir_bruta,
            "Pasta onde o Chrome salva os PDFs baixados (pasta_bruta). Editável e persistida.",
        )
        ctk.CTkLabel(
            c1,
            text="Resultados (PDF para leitura + resumos)",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 2))
        self.var_saida = ctk.StringVar(value=str(self.pasta_saida))
        self._linha_pasta(
            c1,
            self.var_saida,
            self._escolher_saida,
            self._abrir_saida,
            "Após o download, o pré-processador gera o PDF para leitura, CSVs e relatórios.",
        )

        c2 = self._card(wrap, "Captura", "3")
        c2.pack(fill="x", padx=4, pady=(14, 8))
        self.var_pedir_acesso = ctk.BooleanVar(value=self.pedir_acesso)
        self.chk_acesso = ctk.CTkCheckBox(
            c2,
            text="Pedir acesso se não tiver permissão",
            variable=self.var_pedir_acesso,
            command=self._persistir_pedir_acesso,
            text_color=COR_TEXTO,
            font=ctk.CTkFont(size=12),
            fg_color=COR_AZUL,
            hover_color=COR_AZUL_CLARO,
        )
        self.chk_acesso.pack(anchor="w", padx=18, pady=(0, 8))
        ctk.CTkLabel(
            c2,
            text="Login manual (Acesso Corporativo), sem limite de tempo. "
            "Quando aparecer «Serventias Disponíveis», clique em «Já fiz o login». "
            "O Chrome permanece aberto ao final.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            wraplength=430,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 8))

        botoes = ctk.CTkFrame(c2, fg_color="transparent")
        botoes.pack(fill="x", padx=18, pady=(0, 8))
        self.btn_projudi = self._botao(
            botoes, "▶  Abrir Projudi e baixar", self._iniciar_projudi, primario=True
        )
        self.btn_projudi.pack(side="left", fill="x", expand=True)
        self.btn_pausar_p = self._botao(botoes, "Pausar", self._pedir_pausar, width=80)
        self.btn_pausar_p.pack(side="left", padx=(8, 0))
        self.btn_pausar_p.configure(state="disabled")
        self.btn_continuar_p = self._botao(botoes, "Continuar", self._pedir_continuar, width=90)
        self.btn_continuar_p.pack(side="left", padx=(8, 0))
        self.btn_continuar_p.configure(state="disabled")
        self.btn_cancel_p = self._botao(botoes, "Parar", self._pedir_cancelar, width=70)
        self.btn_cancel_p.pack(side="left", padx=(8, 0))
        self.btn_cancel_p.configure(state="disabled")

        self.btn_login_ok = self._botao(
            c2, "✓  Já fiz o login", self._confirmar_login, primario=True
        )
        self.btn_login_ok.pack(fill="x", padx=18, pady=(0, 8))
        self.btn_login_ok.configure(state="disabled", fg_color="#1E8E4E", hover_color="#187A42")

        self.barra_p = ctk.CTkProgressBar(
            c2, height=10, corner_radius=5, progress_color=COR_AZUL_CLARO, fg_color="#E3E9F2"
        )
        self.barra_p.set(0)
        self.barra_p.pack(fill="x", padx=18, pady=(0, 6))
        self.lbl_tempo = ctk.CTkLabel(
            c2,
            text="Tempo: —",
            text_color=COR_AZUL,
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        self.lbl_tempo.pack(fill="x", padx=18, pady=(0, 2))
        self.lbl_status_p = ctk.CTkLabel(
            c2, text="Pronto.", text_color=COR_SUAVE, font=ctk.CTkFont(size=12), anchor="w"
        )
        self.lbl_status_p.pack(fill="x", padx=18, pady=(0, 14))

    # --------------------------------------------------------------- pastas
    def _persistir_serventia(self) -> None:
        self.serventia = self.var_serventia.get().strip()
        self.cfg["serventia"] = self.serventia
        salvar_config(self.cfg)

    def _persistir_pedir_acesso(self) -> None:
        self.pedir_acesso = bool(self.var_pedir_acesso.get())
        self.cfg["pedir_acesso"] = self.pedir_acesso
        salvar_config(self.cfg)

    def _escolher_saida(self) -> None:
        if self.rodando:
            return
        pasta = filedialog.askdirectory(
            title="Escolha a pasta onde salvar os resultados (resumo)",
            initialdir=str(self.pasta_saida) if self.pasta_saida.exists() else str(Path.home()),
        )
        if pasta:
            self.pasta_saida = Path(pasta)
            self.var_saida.set(str(self.pasta_saida))
            self.cfg["pasta_saida"] = str(self.pasta_saida)
            salvar_config(self.cfg)

    def _abrir_saida(self) -> None:
        try:
            self.pasta_saida.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_NOME, f"Não foi possível criar a pasta:\n{exc}")
            return
        _abrir(self.pasta_saida)

    def _escolher_bruta(self) -> None:
        if self.rodando:
            return
        pasta = filedialog.askdirectory(
            title="Escolha a pasta para PDFs brutos (download)",
            initialdir=str(self.pasta_bruta) if self.pasta_bruta.exists() else str(Path.home()),
        )
        if pasta:
            self.pasta_bruta = Path(pasta)
            self.var_bruta.set(str(self.pasta_bruta))
            self.cfg["pasta_bruta"] = str(self.pasta_bruta)
            salvar_config(self.cfg)

    def _abrir_bruta(self) -> None:
        try:
            self.pasta_bruta.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_NOME, f"Não foi possível criar a pasta:\n{exc}")
            return
        _abrir(self.pasta_bruta)

    def _garantir_escrita(self, pasta: Path) -> bool:
        try:
            pasta.mkdir(parents=True, exist_ok=True)
            teste = pasta / ".teste_escrita"
            teste.write_text("ok", encoding="utf-8")
            teste.unlink()
            return True
        except OSError as exc:
            messagebox.showerror(
                APP_NOME, f"Sem permissão para gravar na pasta:\n{pasta}\n\n{exc}"
            )
            return False

    def _preparar_ui_execucao(self, total: int) -> None:
        self.rodando = True
        self.modo_projudi = True
        self.cancelar = False
        self.pausado = False
        self.confirmacao_login.clear()
        self.aguardando_login = False
        self.resumos = []
        self.total_proc = total
        self.feitos = 0
        self.frac_atual = 0.0
        self.t0_lote = time.monotonic()
        self.t0_fila = None
        self.duracao_final = None
        self.barra_p.set(0)
        self.btn_projudi.configure(state="disabled", text="Baixando…")
        self.btn_cancel_p.configure(state="normal")
        self.btn_pausar_p.configure(state="normal")
        self.btn_continuar_p.configure(state="disabled")
        self.btn_login_ok.configure(state="disabled")
        self.lbl_tempo.configure(text="Tempo: 0s")
        self.lbl_status_p.configure(text="Abrindo Projudi…")
        for w in self.res_frame.winfo_children():
            w.destroy()
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self.abas.set("Andamento (log)")
        self.after(400, self._tick_tempo)

    def _tick_tempo(self) -> None:
        if not self.rodando or self.t0_lote is None:
            return
        decorrido = time.monotonic() - self.t0_lote
        texto = f"Tempo: {_fmt_duracao(decorrido)}"
        if self.t0_fila is not None:
            fila = time.monotonic() - self.t0_fila
            texto += f"  ·  fila: {_fmt_duracao(fila)}"
        if self.pausado:
            texto += "  (pausado)"
        self.lbl_tempo.configure(text=texto)
        self.after(400, self._tick_tempo)

    def _iniciar_cronometro_fila(self) -> None:
        if self.t0_fila is None:
            self.t0_fila = time.monotonic()
            self._log("Cronômetro da fila iniciado (após login / 1º processo).")

    def _confirmar_login(self) -> None:
        """Sinaliza à thread RPA que o login manual terminou."""
        if not self.rodando or not self.modo_projudi:
            return
        self.confirmacao_login.set()
        self.lbl_status_p.configure(text="Confirmado — verificando página de serventias…")
        self._log("Usuário confirmou o login no painel.")

    def _atualizar_fila_processos(self) -> None:
        """Monta a lista visual a partir do campo de números."""
        numeros = parse_lista_processos(self.txt_numeros.get("1.0", "end"))
        for w in self.lista_fila.winfo_children():
            w.destroy()
        self.lbl_fila_qtd.configure(text=f"Fila: {len(numeros)} processo(s)")
        if not numeros:
            self.lbl_fila_vazio = ctk.CTkLabel(
                self.lista_fila,
                text="Digite os números acima (um por linha) para montar a fila.",
                text_color=COR_SUAVE,
                font=ctk.CTkFont(size=11),
            )
            self.lbl_fila_vazio.pack(pady=16)
            return
        for i, num in enumerate(numeros, start=1):
            linha = ctk.CTkFrame(
                self.lista_fila,
                fg_color=COR_CARD,
                corner_radius=6,
                border_width=1,
                border_color=COR_BORDA,
            )
            linha.pack(fill="x", pady=2, padx=2)
            ctk.CTkLabel(
                linha,
                text=f"{i}.",
                width=28,
                text_color=COR_SUAVE,
                font=ctk.CTkFont(size=11),
            ).pack(side="left", padx=(8, 4), pady=4)
            ctk.CTkLabel(
                linha,
                text=num,
                anchor="w",
                text_color=COR_TEXTO,
                font=ctk.CTkFont(family="Consolas", size=12),
            ).pack(side="left", fill="x", expand=True, pady=4)

    def _limpar_listas_projudi(self) -> None:
        self.sucessos_itens.clear()
        self.sem_acesso_itens.clear()
        for w in self.lista_sucessos.winfo_children():
            w.destroy()
        for w in self.lista_sem_acesso.winfo_children():
            w.destroy()
        self.lbl_sucessos_vazio = ctk.CTkLabel(
            self.lista_sucessos,
            text="Nenhum download concluído ainda.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
        )
        self.lbl_sucessos_vazio.pack(pady=40)
        self.lbl_sem_acesso_vazio = ctk.CTkLabel(
            self.lista_sem_acesso,
            text="Nenhum processo sem acesso ainda.",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
        )
        self.lbl_sem_acesso_vazio.pack(pady=40)

    def _add_linha_lista(
        self,
        frame: Any,
        numero: str,
        detalhe: str,
        *,
        cor_borda: str,
        cor_fundo: str,
    ) -> None:
        # Remove placeholder vazio se ainda existir
        for w in list(frame.winfo_children()):
            if isinstance(w, ctk.CTkLabel) and "Nenhum" in (w.cget("text") or ""):
                w.destroy()
        card = ctk.CTkFrame(
            frame,
            fg_color=cor_fundo,
            corner_radius=10,
            border_width=1,
            border_color=cor_borda,
        )
        card.pack(fill="x", pady=4, padx=2)
        ctk.CTkLabel(
            card,
            text=numero,
            anchor="w",
            text_color=COR_TEXTO,
            font=ctk.CTkFont(size=13, weight="bold"),
        ).pack(fill="x", padx=12, pady=(10, 2))
        if detalhe:
            ctk.CTkLabel(
                card,
                text=detalhe[:300],
                anchor="w",
                text_color=COR_SUAVE,
                font=ctk.CTkFont(size=11),
                wraplength=420,
                justify="left",
            ).pack(fill="x", padx=12, pady=(0, 10))

    # ------------------------------------------------------------ execução
    def _iniciar_projudi(self) -> None:
        if self.rodando:
            return
        self._persistir_serventia()
        self._persistir_pedir_acesso()
        serventia = self.var_serventia.get().strip()
        if not serventia:
            messagebox.showinfo(APP_NOME, "Informe a serventia antes de capturar.")
            return
        numeros = parse_lista_processos(self.txt_numeros.get("1.0", "end"))
        if not numeros:
            messagebox.showinfo(APP_NOME, "Informe ao menos um número de processo (um por linha).")
            return
        if not self._garantir_escrita(self.pasta_bruta):
            return
        if not self._garantir_escrita(self.pasta_saida):
            return
        self._atualizar_fila_processos()
        self._preparar_ui_execucao(len(numeros))
        self._limpar_listas_projudi()
        threading.Thread(
            target=self._trabalho_projudi,
            args=(numeros, serventia, self.pasta_bruta, self.pasta_saida, self.pedir_acesso),
            daemon=True,
        ).start()

    def _pedir_pausar(self) -> None:
        if not self.rodando or not self.modo_projudi:
            return
        self.pausado = True
        msg = "Pausado — clique em Continuar para retomar."
        self.lbl_status_p.configure(text=msg)
        self._log(msg)
        self.btn_pausar_p.configure(state="disabled")
        self.btn_continuar_p.configure(state="normal")

    def _pedir_continuar(self) -> None:
        if not self.rodando or not self.modo_projudi:
            return
        self.pausado = False
        msg = "Retomando…"
        self.lbl_status_p.configure(text=msg)
        self._log(msg)
        self.btn_continuar_p.configure(state="disabled")
        self.btn_pausar_p.configure(state="normal")

    def _pedir_cancelar(self) -> None:
        self.cancelar = True
        self.pausado = False  # libera wait de pausa para o Parar agir
        msg = "Parando… (encerra no próximo ponto seguro)"
        self.lbl_status_p.configure(text=msg)
        self.btn_cancel_p.configure(state="disabled")
        self.btn_pausar_p.configure(state="disabled")
        self.btn_continuar_p.configure(state="disabled")

    def _trabalho_projudi(
        self,
        numeros: list[str],
        serventia: str,
        pasta_bruta: Path,
        pasta_saida: Path,
        pedir_acesso: bool,
    ) -> None:
        escritor = _FilaLog(self.fila)

        def on_evento(tipo: str, dado: Any) -> None:
            if tipo == "log":
                self.fila.put(("log", str(dado)))
            elif tipo == "aguardando_login":
                self.fila.put(("aguardando_login", None))
            elif tipo == "login_ok":
                self.fila.put(("login_ok", None))
            elif tipo == "inicio_processo":
                self.fila.put(("inicio_projudi", dado))
            elif tipo == "pdf_baixado":
                self.fila.put(("pdf_baixado", dado))
            elif tipo == "sucesso":
                self.fila.put(("sucesso_projudi", dado))
            elif tipo == "resumo":
                self.fila.put(("resumo_projudi", dado))
            elif tipo == "sem_acesso":
                self.fila.put(("sem_acesso_projudi", dado))
            elif tipo == "erro":
                self.fila.put(("erro_projudi", dado))
            elif tipo == "pausado":
                self.fila.put(("pausado_projudi", dado))
            elif tipo == "fim":
                self.fila.put(("fim", dado))

        try:
            with redirect_stdout(escritor), redirect_stderr(escritor):
                executar_captura(
                    numeros,
                    serventia=serventia,
                    pasta_bruta=pasta_bruta,
                    pasta_saida=pasta_saida,
                    pedir_acesso=pedir_acesso,
                    cancelar=lambda: self.cancelar,
                    pausado=lambda: self.pausado,
                    confirmacao_login=self.confirmacao_login,
                    on_evento=on_evento,
                )
        except Exception as exc:  # noqa: BLE001
            print("ERRO na captura:", exc)
            print(traceback.format_exc())
            self.fila.put(("erro_projudi", {"numero": "", "mensagem": str(exc)}))
            self.fila.put(("fim", None))
        finally:
            escritor.flush()

    # ------------------------------------------------------ fila -> interface
    def _drenar_fila(self) -> None:
        try:
            while True:
                tipo, dado = self.fila.get_nowait()
                if tipo == "log":
                    self._log(dado)
                    self._progresso_da_linha(dado)
                elif tipo == "aguardando_login":
                    self.aguardando_login = True
                    self.btn_login_ok.configure(state="normal")
                    self.lbl_status_p.configure(
                        text="Faça o login no Chrome e clique em «Já fiz o login»."
                    )
                elif tipo == "login_ok":
                    self.aguardando_login = False
                    self.btn_login_ok.configure(state="disabled")
                    self.lbl_status_p.configure(text="Login OK — selecionando serventia…")
                    self._iniciar_cronometro_fila()
                elif tipo == "inicio_projudi":
                    self.frac_atual = 0.0
                    self.aguardando_login = False
                    self.btn_login_ok.configure(state="disabled")
                    self._iniciar_cronometro_fila()
                    num = str(dado.get("numero", ""))
                    i = int(dado.get("indice", 0)) + 1
                    self.lbl_status_p.configure(text=f"Capturando {i}/{self.total_proc}: {num}")
                elif tipo == "resumo_projudi":
                    resumo = dado.get("resumo") or {}
                    if resumo and resumo not in self.resumos:
                        self.resumos.append(resumo)
                        self._card_resultado(resumo)
                    self.feitos += 1
                    self.frac_atual = 0.0
                elif tipo == "sucesso_projudi":
                    num = str((dado or {}).get("numero") or "")
                    pdf = str((dado or {}).get("pdf") or "")
                    if num and num not in self.sucessos_itens:
                        self.sucessos_itens.append(num)
                        self._add_linha_lista(
                            self.lista_sucessos,
                            num,
                            f"PDF: {pdf}" if pdf else "Download + resumo OK",
                            cor_borda="#B7E0C2",
                            cor_fundo="#F3FBF5",
                        )
                    self.abas.set("Sucessos")
                elif tipo == "sem_acesso_projudi":
                    num = str((dado or {}).get("numero") or "")
                    msg = str((dado or {}).get("mensagem") or "Sem acesso")
                    self.feitos += 1
                    self.frac_atual = 0.0
                    if num and num not in self.sem_acesso_itens:
                        self.sem_acesso_itens.append(num)
                        self._add_linha_lista(
                            self.lista_sem_acesso,
                            num,
                            msg,
                            cor_borda="#F0C6C1",
                            cor_fundo="#FDF3F2",
                        )
                    self.abas.set("Sem acesso")
                elif tipo == "pdf_baixado":
                    self._log(f"PDF baixado: {dado.get('path')}")
                elif tipo == "pausado_projudi":
                    if dado:
                        self.lbl_status_p.configure(
                            text="Pausado — clique em Continuar para retomar."
                        )
                        self.btn_pausar_p.configure(state="disabled")
                        self.btn_continuar_p.configure(state="normal")
                    else:
                        self.lbl_status_p.configure(text="Retomando…")
                        self.btn_continuar_p.configure(state="disabled")
                        if self.rodando and not self.cancelar:
                            self.btn_pausar_p.configure(state="normal")
                elif tipo == "erro_projudi":
                    self.feitos += 1
                    self.frac_atual = 0.0
                    num = str((dado or {}).get("numero") or "—")
                    msg = str((dado or {}).get("mensagem") or "erro")
                    self._card_erro_texto(num, msg)
                elif tipo == "fim":
                    self._finalizar()
                self._atualizar_barra()
        except queue.Empty:
            pass
        self.after(100, self._drenar_fila)

    def _log(self, linha: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", linha + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _progresso_da_linha(self, linha: str) -> None:
        m = re.search(r"(Extração|Triagem|OCR/PNG):\s*(\d+)/(\d+)", linha)
        if m:
            a, b = int(m.group(2)), max(1, int(m.group(3)))
            base = {"Extração": 0.0, "Triagem": 0.4, "OCR/PNG": 0.75}[m.group(1)]
            peso = {"Extração": 0.4, "Triagem": 0.35, "OCR/PNG": 0.1}[m.group(1)]
            self.frac_atual = max(self.frac_atual, min(0.95, base + peso * a / b))
        elif "[PRESERVACAO]" in linha or "PDF para leitura" in linha:
            self.frac_atual = max(self.frac_atual, 0.95)

    def _atualizar_barra(self) -> None:
        if self.total_proc:
            val = min(1.0, (self.feitos + self.frac_atual) / self.total_proc)
            self.barra_p.set(val)

    def _chip(self, pai: Any, texto: str, cor: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            pai,
            text=f" {texto} ",
            fg_color=cor,
            text_color="white",
            corner_radius=8,
            height=22,
            font=ctk.CTkFont(size=11, weight="bold"),
        )

    def _card_resultado(self, r: dict[str, Any]) -> None:
        pasta = Path(str(r.get("pasta", "")))
        numero = str(r.get("processo", ""))
        achados = sorted(pasta.glob("*_Para_Leitura.pdf")) if pasta.exists() else []
        pdf_leitura = achados[0] if achados else pasta
        st = str(r.get("validacao", ""))
        cor = {"OK": COR_OK, "ALERTA": COR_ALERTA}.get(st, COR_ERRO)
        card = ctk.CTkFrame(self.res_frame, fg_color="#F8FAFC", corner_radius=12, border_width=1, border_color=COR_BORDA)
        card.pack(fill="x", pady=6, padx=2)
        topo = ctk.CTkFrame(card, fg_color="transparent")
        topo.pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(topo, text=numero, text_color=COR_TEXTO, font=ctk.CTkFont(size=14, weight="bold")).pack(side="left")
        self._chip(topo, st, cor).pack(side="right")
        ctk.CTkLabel(
            card,
            text=f"{r.get('paginas')} págs no original  →  {r.get('paginas_reduzido')} págs no PDF para leitura"
            f"   ·   {r.get('n_marcadores', 0)} marcadores",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=12),
            anchor="w",
        ).pack(fill="x", padx=14)
        ctk.CTkLabel(
            card,
            text=f"Ler: {r.get('pag_ler')}   Reduzida: {r.get('pag_reduzida')}   "
            f"Revisão visual: {r.get('pag_revisao_visual')}   Ignoradas: {r.get('pag_ignorar')}",
            text_color=COR_SUAVE,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).pack(fill="x", padx=14, pady=(2, 0))
        chips = ctk.CTkFrame(card, fg_color="transparent")
        chips.pack(fill="x", padx=14, pady=(6, 0))
        for rot, val in (("Ordem", r.get("ordem_ok")), ("Frases", r.get("frases_ok"))):
            self._chip(chips, f"{rot}: {val}", COR_OK if val == "SIM" else COR_ERRO).pack(side="left", padx=(0, 6))
        bt = ctk.CTkFrame(card, fg_color="transparent")
        bt.pack(fill="x", padx=14, pady=(10, 12))
        self._botao(bt, "Abrir PDF para leitura", lambda p=pdf_leitura: _abrir(p), primario=True).pack(side="left", padx=(0, 8))
        self._botao(bt, "Abrir pasta", lambda p=pasta: _abrir(p)).pack(side="left")

    def _card_erro_texto(self, titulo: str, msg: str) -> None:
        card = ctk.CTkFrame(self.res_frame, fg_color="#FDF3F2", corner_radius=12, border_width=1, border_color="#F0C6C1")
        card.pack(fill="x", pady=6, padx=2)
        ctk.CTkLabel(card, text=titulo, text_color=COR_TEXTO, font=ctk.CTkFont(size=13, weight="bold"), anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        ctk.CTkLabel(card, text=msg[:400], text_color=COR_ERRO, font=ctk.CTkFont(size=11), anchor="w", justify="left", wraplength=480).pack(fill="x", padx=14, pady=(0, 12))

    def _finalizar(self) -> None:
        agora = time.monotonic()
        total_s = (agora - self.t0_lote) if self.t0_lote is not None else 0.0
        fila_s = (agora - self.t0_fila) if self.t0_fila is not None else total_s
        self.duracao_final = total_s
        self.rodando = False
        self.aguardando_login = False
        self.pausado = False
        self.confirmacao_login.clear()
        if self.resumos:
            try:
                preprocessar.escrever_resumos(self.resumos, self.pasta_saida)
            except Exception as exc:  # noqa: BLE001
                self._log(f"Falha ao gravar resumos: {exc}")
        self.btn_projudi.configure(state="normal", text="▶  Abrir Projudi e baixar")
        self.btn_cancel_p.configure(state="disabled")
        self.btn_pausar_p.configure(state="disabled")
        self.btn_continuar_p.configure(state="disabled")
        self.btn_login_ok.configure(state="disabled")
        tempo_txt = (
            f"Tempo total: {_fmt_duracao(total_s)}"
            + (f"  ·  fila (após login): {_fmt_duracao(fila_s)}" if self.t0_fila else "")
        )
        self.lbl_tempo.configure(text=tempo_txt)
        self._log(tempo_txt)
        if self.cancelar:
            msg = (
                f"Parado. {len(self.resumos)} de {self.total_proc} · {_fmt_duracao(total_s)}"
            )
        else:
            self.barra_p.set(1.0)
            msg = (
                f"Concluído: {len(self.resumos)} de {self.total_proc} em {_fmt_duracao(fila_s)} "
                f"(total {_fmt_duracao(total_s)}). Resultados em {self.pasta_saida}"
            )
        self.lbl_status_p.configure(text=msg)
        self.abas.set("Resultados")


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
