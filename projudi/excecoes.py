"""Exceções próprias da captura (permitem tratar cada caso sem ler mensagens)."""

from __future__ import annotations


class CapturaCancelada(RuntimeError):
    """O usuário pediu para parar. Não é erro."""


class SemAcesso(RuntimeError):
    """O Projudi informou que o usuário não tem acesso ao processo."""


class ProcessoDivergente(RuntimeError):
    """A capa ou o PDF pertence a um processo diferente do solicitado."""


class SessaoExpirada(RuntimeError):
    """O Projudi voltou para a tela de login no meio do lote."""
