"""Testes sintéticos — seção 10 do prompt_coleta_projudi.md (unittest)."""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from coleta.constantes import (
    ACAO_IGNORAR,
    ACAO_PENDENCIA_VISUAL,
    ACAO_VARRER,
    FRASE_COBERTURA_OBRIGATORIA,
    VERSAO_REGRAS,
)
from coleta.pipeline import processar_pdf
from coleta.saida import marcar_piloto_ok, piloto_valido_para_lote, publicar_atomicamente
from coleta.carimbo import intervalo_coincide_carimbo, spans_carimbo_usuario
from testes_coleta.helpers import (
    CNJ_A,
    pdf_capa_processo_mov,
    pdf_carimbo_buscas,
    pdf_carimbo_exportador_sem_adv_corpo,
    pdf_carimbo_mais_adv_no_corpo,
    pdf_carimbo_quebrado_linha,
    pdf_cronologia_sem_arquivo,
    pdf_estrutura_incerta,
    pdf_multiplos_processos,
    pdf_quatro_advogados,
    pdf_sem_cnj,
    pdf_sem_texto,
)


class BaseColetaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="tcoleta_"))
        self.entrada = self.tmp / "pdfs"
        self.saida = self.tmp / "saida"
        self.entrada.mkdir()
        self.saida.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ler_triagem(self, pasta: Path) -> list[dict]:
        with (pasta / "triagem.csv").open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def _ler_validacoes(self, pasta: Path) -> dict[str, str]:
        with (pasta / "validacoes.csv").open(encoding="utf-8", newline="") as f:
            return {r["codigo"]: r["resultado"] for r in csv.DictReader(f)}


class TestCapaProcessoMovimentacao(BaseColetaTest):
    def test_fluxo_basico(self) -> None:
        pdf = pdf_capa_processo_mov(self.entrada / "basico.pdf")
        r = processar_pdf(pdf, self.saida, seed=42, modo="piloto")
        self.assertTrue(r.sucesso, r.mensagem)
        self.assertTrue(r.aprovado, r.mensagem)
        self.assertIsNotNone(r.pasta)
        assert r.pasta is not None
        self.assertTrue((r.pasta / "texto" / "p000001.txt").is_file())
        self.assertTrue((r.pasta / "paginas.csv").is_file())
        self.assertTrue((r.pasta / "blocos.jsonl").is_file())
        self.assertTrue((r.pasta / "documentos.csv").is_file())
        self.assertTrue((r.pasta / "pacote_ia" / "manifesto.json").is_file())
        cob = (r.pasta / "cobertura.md").read_text(encoding="utf-8")
        self.assertIn(FRASE_COBERTURA_OBRIGATORIA, cob)
        # CNJ sintético
        self.assertEqual(r.cnj, CNJ_A)
        self.assertIn(r.sha256, str(r.pasta))


class TestCarimboBuscas(BaseColetaTest):
    def test_exclusao_tecnica(self) -> None:
        pdf = pdf_carimbo_buscas(self.entrada / "buscas.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        excl = list(
            csv.DictReader(
                (r.pasta / "exclusoes_tecnicas.csv").open(encoding="utf-8", newline="")
            )
        )
        self.assertTrue(any("buscas" in e.get("motivo", "") for e in excl))
        tri = self._ler_triagem(r.pasta)
        # página do carimbo tende a IGNORAR (sem estrutura incerta global forte)
        pags_ign = [t for t in tri if t["acao"] == ACAO_IGNORAR]
        self.assertTrue(len(pags_ign) >= 1 or any(t["regra"] == "I02" for t in tri))


class TestPaginaSemTexto(BaseColetaTest):
    def test_pendencia_visual_e_png(self) -> None:
        pdf = pdf_sem_texto(self.entrada / "vazio.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        pend = [t for t in tri if t["acao"] == ACAO_PENDENCIA_VISUAL]
        self.assertTrue(pend, "esperava PENDENCIA_VISUAL")
        for t in pend:
            self.assertTrue(t.get("png"), "PNG obrigatorio")
            png_path = r.pasta / t["png"]
            self.assertTrue(png_path.is_file(), png_path)
        # V8
        vals = self._ler_validacoes(r.pasta)
        self.assertEqual(vals.get("V8"), "PASSOU")


class TestQuatroAdvogados(BaseColetaTest):
    def test_protecao_adv_nunca_ignorar(self) -> None:
        pdf = pdf_quatro_advogados(self.entrada / "adv.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        for t in tri:
            if t.get("protecao_adv") == "1":
                self.assertNotEqual(t["acao"], ACAO_IGNORAR)
                self.assertEqual(t["regra"], "I01")
        vals = self._ler_validacoes(r.pasta)
        self.assertEqual(vals.get("V7"), "PASSOU")
        # valores/datas coletados
        vals_csv = (r.pasta / "valores.csv").read_text(encoding="utf-8")
        self.assertIn("500,00", vals_csv)
        adv = list(
            csv.DictReader((r.pasta / "advogados.csv").open(encoding="utf-8", newline=""))
        )
        codigos = {a.get("codigo") for a in adv if a.get("status") == "CANDIDATO_A_VALIDAR"}
        self.assertTrue({"ADV01", "ADV02", "ADV03", "ADV04"} <= codigos)


class TestCronologiaSemArquivo(BaseColetaTest):
    def test_cronologia(self) -> None:
        pdf = pdf_cronologia_sem_arquivo(self.entrada / "crono.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        crono = list(
            csv.DictReader(
                (r.pasta / "cronologia_sem_arquivo.csv").open(
                    encoding="utf-8", newline=""
                )
            )
        )
        self.assertTrue(crono)
        self.assertEqual(crono[0]["tipo"], "cronologia_sem_arquivo")


class TestEstruturaIncerta(BaseColetaTest):
    def test_nao_ignorar(self) -> None:
        pdf = pdf_estrutura_incerta(self.entrada / "incerta.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        for t in tri:
            self.assertNotEqual(
                t["acao"],
                ACAO_IGNORAR,
                f"pagina {t['pagina']} IGNORAR sob ESTRUTURA_INCERTA",
            )


class TestMultiplosProcessos(BaseColetaTest):
    def test_bloqueia_pacote(self) -> None:
        pdf = pdf_multiplos_processos(self.entrada / "multi.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        self.assertTrue(r.multiplos)
        self.assertFalse(r.aprovado)
        assert r.pasta is not None
        man = json.loads(
            (r.pasta / "pacote_ia" / "manifesto.json").read_text(encoding="utf-8")
        )
        self.assertTrue(man.get("bloqueado"))


class TestSemCnj(BaseColetaTest):
    def test_sem_cnj_hash(self) -> None:
        pdf = pdf_sem_cnj(self.entrada / "semcnj.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        self.assertIsNotNone(r.cnj)
        assert r.cnj is not None
        self.assertTrue(r.cnj.startswith("SEM_CNJ_"))
        assert r.pasta is not None
        vals = self._ler_validacoes(r.pasta)
        self.assertEqual(vals.get("V3"), "PASSOU")


class TestSeedDeterministico(BaseColetaTest):
    def test_mesmo_hash_pasta(self) -> None:
        pdf = pdf_capa_processo_mov(self.entrada / "seed.pdf")
        r1 = processar_pdf(pdf, self.saida / "a", seed=42)
        r2 = processar_pdf(pdf, self.saida / "b", seed=42)
        self.assertEqual(r1.sha256, r2.sha256)
        self.assertTrue(r1.aprovado and r2.aprovado)


class TestValidacoesV1V14(BaseColetaTest):
    def test_todas_passam_no_basico(self) -> None:
        pdf = pdf_capa_processo_mov(self.entrada / "val.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.aprovado, r.mensagem)
        assert r.pasta is not None
        vals = self._ler_validacoes(r.pasta)
        for codigo in [f"V{i}" for i in range(1, 15)] + ["V7b"]:
            self.assertIn(codigo, vals, codigo)
            self.assertIn(vals[codigo], ("PASSOU", "NAO_APLICAVEL"), f"{codigo}={vals[codigo]}")


class TestCarimboNaoContaComoAdv(BaseColetaTest):
    def test_so_carimbo_sem_protecao_nem_c08(self) -> None:
        pdf = pdf_carimbo_exportador_sem_adv_corpo(self.entrada / "carimbo_adv.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        # página 2 tem só carimbo com nome — não protecao_adv
        p2 = next(t for t in tri if t["pagina"] == "2")
        self.assertEqual(p2["protecao_adv"], "0")
        self.assertNotEqual(p2["regra"], "I01")
        adv = list(
            csv.DictReader((r.pasta / "advogados.csv").open(encoding="utf-8", newline=""))
        )
        adv01 = [a for a in adv if a.get("codigo") == "ADV01"]
        self.assertTrue(adv01)
        self.assertTrue(
            all(a.get("status") == "NAO_LOCALIZADO_NO_TEXTO" for a in adv01),
            adv01,
        )
        vals = self._ler_validacoes(r.pasta)
        self.assertEqual(vals.get("V7b"), "PASSOU")

    def test_carimbo_mais_mencao_corpo_protege(self) -> None:
        pdf = pdf_carimbo_mais_adv_no_corpo(self.entrada / "carimbo_mais_corpo.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        p2 = next(t for t in tri if t["pagina"] == "2")
        self.assertEqual(p2["protecao_adv"], "1")
        self.assertEqual(p2["acao"], ACAO_VARRER)
        self.assertNotEqual(p2["acao"], ACAO_IGNORAR)
        adv = list(
            csv.DictReader((r.pasta / "advogados.csv").open(encoding="utf-8", newline=""))
        )
        adv01_ok = [
            a
            for a in adv
            if a.get("codigo") == "ADV01" and a.get("status") == "CANDIDATO_A_VALIDAR"
        ]
        self.assertTrue(adv01_ok, adv)
        # Assert: nenhum intervalo C08 overlap com carimbo
        texto_p2 = (r.pasta / "texto" / "p000002.txt").read_text(encoding="utf-8")
        self.assertTrue(spans_carimbo_usuario(texto_p2), "carimbo deve existir na pagina")
        for a in adv:
            if a.get("status") != "CANDIDATO_A_VALIDAR":
                continue
            if str(a.get("pagina")) != "2":
                continue
            ini = int(a["offset_inicio"])
            fim = int(a["offset_fim"])
            self.assertFalse(
                intervalo_coincide_carimbo(ini, fim, texto_p2),
                f"C08 overlap carimbo: [{ini},{fim}) trecho={a.get('texto')!r}",
            )
        vals = self._ler_validacoes(r.pasta)
        self.assertEqual(vals.get("V7b"), "PASSOU")

    def test_carimbo_quebrado_nao_protege(self) -> None:
        pdf = pdf_carimbo_quebrado_linha(self.entrada / "carimbo_quebrado.pdf")
        r = processar_pdf(pdf, self.saida, seed=42)
        self.assertTrue(r.sucesso, r.mensagem)
        assert r.pasta is not None
        tri = self._ler_triagem(r.pasta)
        p2 = next(t for t in tri if t["pagina"] == "2")
        self.assertEqual(p2["protecao_adv"], "0")


class TestPilotoLote(BaseColetaTest):
    def test_piloto_marca_ok(self) -> None:
        pdf = pdf_capa_processo_mov(self.entrada / "p.pdf")
        r = processar_pdf(pdf, self.saida, seed=42, modo="piloto")
        self.assertTrue(r.aprovado)
        marcar_piloto_ok(self.saida, 42)
        self.assertTrue(piloto_valido_para_lote(self.saida, 42))
        self.assertFalse(piloto_valido_para_lote(self.saida, 99))


class TestCliHelp(unittest.TestCase):
    def test_help(self) -> None:
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[1]
        proc = subprocess.run(
            [sys.executable, "-I", str(root / "coletar.py"), "--help"],
            capture_output=True,
            text=True,
            cwd=str(root),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--entrada", proc.stdout)
        self.assertIn("--modo", proc.stdout)


class TestPublicacaoAtomica(BaseColetaTest):
    def _pastas(self) -> tuple[Path, Path]:
        destino = self.saida / "cnj" / "hash"
        destino.mkdir(parents=True)
        (destino / "v.txt").write_text("antigo", encoding="utf-8")
        tmp = self.saida / "tmp"
        tmp.mkdir()
        (tmp / "v.txt").write_text("novo", encoding="utf-8")
        return tmp, destino

    def test_substitui_e_nao_deixa_sobras(self) -> None:
        tmp, destino = self._pastas()
        self.assertTrue(publicar_atomicamente(tmp, destino))
        self.assertEqual((destino / "v.txt").read_text(encoding="utf-8"), "novo")
        self.assertEqual([p.name for p in destino.parent.iterdir()], ["hash"])

    def test_falha_preserva_a_versao_anterior(self) -> None:
        _tmp, destino = self._pastas()
        self.assertFalse(publicar_atomicamente(self.saida / "nao_existe", destino))
        self.assertEqual((destino / "v.txt").read_text(encoding="utf-8"), "antigo")


if __name__ == "__main__":
    unittest.main()
