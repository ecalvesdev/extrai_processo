"""Carimbo de exportação `Usuário: … - Data:` — exclusão de buscas/ADV/C08.

Offsets de evidência permanecem relativos ao `texto_completo` da página.
O carimbo é mascarado (espaços) para busca, preservando alinhamento de índices.
"""

from __future__ import annotations

import re

# Aceita carimbo em uma linha ou quebrado (nome / "- Data:" em linhas seguintes).
# Limite 200 chars no meio evita engolir o resto da página.
RE_CARIMBO_USUARIO = re.compile(
    r"Usu[aá]rio:\s*.{0,200}?\s*-\s*Data:(?:\s*[^\n]*)?",
    re.IGNORECASE | re.DOTALL,
)


def spans_carimbo_usuario(texto: str) -> list[tuple[int, int]]:
    """Intervalos [start, end) do carimbo no texto (offsets Python)."""
    if not texto:
        return []
    return [(m.start(), m.end()) for m in RE_CARIMBO_USUARIO.finditer(texto)]


def _overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def intervalo_coincide_carimbo(inicio: int, fim: int, texto: str) -> bool:
    """True se [inicio, fim) intersecta algum span de carimbo."""
    if fim < inicio:
        return False
    for s, e in spans_carimbo_usuario(texto):
        if _overlap(inicio, fim, s, e):
            return True
    return False


def mascarar_carimbos_usuario(texto: str) -> str:
    """Substitui spans do carimbo por espaços (mesmo comprimento → offsets estáveis)."""
    if not texto:
        return texto
    spans = spans_carimbo_usuario(texto)
    if not spans:
        return texto
    chars = list(texto)
    for s, e in spans:
        for i in range(s, min(e, len(chars))):
            chars[i] = " "
    return "".join(chars)
