"""Diarização (diarizar.py): rota de um job, chave, configuração. Sem rede, sem chave real."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import diarizar

SEGREDO = "redacted-test-key-NAO-PODE-APARECER"


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self):
        self.calls = []
        self.uploaded = None

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/upload"):
            self.uploaded = kwargs["data"].read()
            return FakeResponse({"upload_url": "https://fixture.invalid/audio"})
        return FakeResponse({"id": "fixture-job"})

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse(
            {
                "status": "completed",
                "text": "Texto literal da conversa.",
                "utterances": [
                    {"speaker": "A", "start": 0, "end": 900, "text": "Texto literal"},
                    {"speaker": "B", "start": 900, "end": 1800, "text": "da conversa."},
                ],
            }
        )


def _config():
    return diarizar.DiarizationConfig(
        provider="assemblyai",
        endpoint="https://fixture.invalid/v2",
        poll_seconds=0,
        poll_timeout_seconds=10,
    )


def _sem_chave_no_ambiente():
    env = dict(os.environ)
    env.pop(diarizar.KEY_ENV, None)
    return patch.dict(os.environ, env, clear=True)


class DiarizarTests(unittest.TestCase):
    def test_um_upload_um_job_e_o_literal_preservado(self):
        session = FakeSession()
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "conversa.wav"
            fixture = b"synthetic audio fixture"
            audio.write_bytes(fixture)

            result = diarizar.AssemblyAIDiarizer(
                _config(), SEGREDO, session, sleep=lambda _: None
            ).transcribe(audio)
            markdown = diarizar.render_markdown(audio, result)

        self.assertEqual([call[0] for call in session.calls], ["POST", "POST", "GET"])
        self.assertEqual(session.uploaded, fixture)
        self.assertTrue(session.calls[1][2]["json"]["speaker_labels"])
        self.assertEqual(result.text, "Texto literal da conversa.")
        self.assertIn("## Texto literal\n\nTexto literal da conversa.", markdown)
        self.assertIn("**Locutor A**", markdown)
        self.assertIn("**Locutor B**", markdown)

    def test_sem_chave_desliga_sem_erro_e_sem_vazar_nada(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "fixture.wav"
            audio.write_bytes(b"fixture")
            missing_key = Path(directory) / ".assemblyai_api_key"

            output = io.StringIO()
            with _sem_chave_no_ambiente(), patch.object(diarizar, "KEY_PATH", missing_key), \
                    patch("sys.stdout", output):
                status = diarizar.main([str(audio)])

        self.assertEqual(status, 0)
        self.assertIn("Diarização opcional desativada", output.getvalue())
        self.assertIn("ASSEMBLYAI_API_KEY", output.getvalue())

    def test_variavel_de_ambiente_vem_primeiro(self):
        with tempfile.TemporaryDirectory() as directory:
            arquivo = Path(directory) / ".assemblyai_api_key"
            arquivo.write_text("chave-do-arquivo", encoding="utf-8")
            os.chmod(arquivo, 0o600)
            with patch.dict(os.environ, {diarizar.KEY_ENV: "  chave-do-ambiente \n"}):
                self.assertEqual(diarizar.read_api_key(arquivo), "chave-do-ambiente")
                self.assertIsNone(diarizar.key_problem(arquivo))
            with _sem_chave_no_ambiente():
                self.assertEqual(diarizar.read_api_key(arquivo), "chave-do-arquivo")

    @unittest.skipIf(os.name == "nt", "permissão 600 só é exigida em macOS/Linux")
    def test_arquivo_com_permissao_aberta_e_recusado_e_explicado(self):
        with tempfile.TemporaryDirectory() as directory:
            arquivo = Path(directory) / ".assemblyai_api_key"
            arquivo.write_text(SEGREDO, encoding="utf-8")
            os.chmod(arquivo, 0o644)
            with _sem_chave_no_ambiente():
                self.assertIsNone(diarizar.read_api_key(arquivo))
                motivo = diarizar.key_problem(arquivo)
        self.assertIn("chmod 600", motivo)
        self.assertNotIn(SEGREDO, motivo)

    def test_no_windows_nao_exige_600(self):
        with tempfile.TemporaryDirectory() as directory:
            arquivo = Path(directory) / ".assemblyai_api_key"
            arquivo.write_text("chave-windows", encoding="utf-8")
            os.chmod(arquivo, 0o644)
            with _sem_chave_no_ambiente(), patch.object(diarizar.os, "name", "nt"):
                self.assertEqual(diarizar.read_api_key(arquivo), "chave-windows")

    def test_availability_diz_o_motivo_sem_chave(self):
        with tempfile.TemporaryDirectory() as directory, _sem_chave_no_ambiente():
            motivo = diarizar.availability(Path(directory) / "nao-existe")
        self.assertIn("ASSEMBLYAI_API_KEY", motivo)

    def test_chave_nunca_aparece_em_erro_nem_em_repr(self):
        class SessaoQueExplode:
            def post(self, url, **kwargs):
                raise ConnectionError(f"falhou com header {kwargs['headers']}")

        class SessaoQueRecusa:
            def post(self, url, **kwargs):
                return FakeResponse({"error": f"chave {SEGREDO} inválida"}, status_code=401)

        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "fixture.wav"
            audio.write_bytes(b"fixture")
            for sessao in (SessaoQueExplode(), SessaoQueRecusa()):
                cliente = diarizar.AssemblyAIDiarizer(_config(), SEGREDO, sessao, sleep=lambda _: None)
                self.assertNotIn(SEGREDO, repr(cliente))
                with self.assertRaises(diarizar.DiarizationError) as caught:
                    cliente.transcribe(audio)
                self.assertNotIn(SEGREDO, str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)

    def test_sem_arquivo_de_config_nao_precisa_de_tomllib(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(sys.modules, {"tomllib": None, "tomli": None}):
            config = diarizar.load_config(Path(directory) / "nao-existe.toml")
        self.assertEqual(config.provider, "assemblyai")
        self.assertEqual(config.endpoint, diarizar.DEFAULT_ENDPOINT)

    def test_config_sem_tomllib_explica_a_versao_do_python(self):
        with tempfile.TemporaryDirectory() as directory:
            arquivo = Path(directory) / "diarizacao.toml"
            arquivo.write_text('provider = "assemblyai"\n', encoding="utf-8")
            with patch.dict(sys.modules, {"tomllib": None, "tomli": None}):
                with self.assertRaises(diarizar.DiarizationError) as caught:
                    diarizar.load_config(arquivo)
        self.assertIn("3.11", str(caught.exception))

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib só existe no Python 3.11+")
    def test_config_lida_no_python_novo(self):
        with tempfile.TemporaryDirectory() as directory:
            arquivo = Path(directory) / "diarizacao.toml"
            arquivo.write_text('provider = "assemblyai"\npoll_seconds = 1\n', encoding="utf-8")
            config = diarizar.load_config(arquivo)
        self.assertEqual(config.poll_seconds, 1.0)


if __name__ == "__main__":
    unittest.main()
