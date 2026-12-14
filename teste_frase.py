"""Teste unitário da extração da frase da movimentação (strings sintéticas)."""
import sys

sys.stdout.reconfigure(encoding="utf-8")
from preprocessar import extrair_frase_mov

CASOS = [
    (
        "simples",
        'A movimentação: ( Juntada de Petição ) do dia 01/02/2020 10:20:30 não possui "Arquivos".',
        "Juntada de Petição",
        "01/02/2020 10:20:30",
    ),
    (
        "parenteses internos",
        'A movimentação: ( Despacho -> Suspensão ou Sobrestamento - (Por dias) ) '
        'do dia 03/04/2021 11:22:33 não possui "Arquivos".',
        "Despacho -> Suspensão ou Sobrestamento - (Por dias)",
        "03/04/2021 11:22:33",
    ),
    (
        "quebra de linha",
        'xx A movimentação: ( Arquivamento\n Definitivo -> (Baixa) ) do dia\n05/06/2022 '
        '12:00:01 não possui\n"Arquivos".\nrodapé',
        "Arquivamento Definitivo -> (Baixa)",
        "05/06/2022 12:00:01",
    ),
]
falhas = 0
for nome, txt, titulo, data in CASOS:
    r = extrair_frase_mov(txt)
    ok = (
        r["status"] == "completa"
        and r["titulo"] == titulo
        and r["data"] == data
        and r["frase"].startswith("A movimentação: (")
        and r["frase"].endswith('não possui "Arquivos".')
    )
    print(("OK   " if ok else "FALHA"), nome, "|", r["titulo"], "|", r["data"])
    falhas += not ok
r = extrair_frase_mov("nada aqui")
assert r["frase"] == "frase da movimentação não localizada no texto da página"
sys.exit(1 if falhas else 0)
