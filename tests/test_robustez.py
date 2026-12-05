"""Robustez: erro sem segredo, fatiamento de qualquer codec, gravação que sempre encerra
o ffmpeg e versão mínima do Python. Sem rede; o fatiamento usa o ffmpeg de verdade."""
import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import voicenote

SEGREDO_SK = "sk-proj-FICTICIO_abc123-XYZ.789**"
SEGREDO_ENV = "chave-ficticia-do-ambiente-0123456789"


class ErroDaAPI(Exception):
    """Imita um erro do SDK: mensagem, corpo bruto e código HTTP."""

    def __init__(self):
        super().__init__(f"Incorrect API key provided: {SEGREDO_SK}. Também: {SEGREDO_ENV}")
        self.body = {"error": {"message": f"chave {SEGREDO_SK} recusada", "raw": SEGREDO_ENV}}
        self.status_code = 401


def _ambiente_com_segredo():
    return patch.dict(os.environ, {"OPENAI_API_KEY": SEGREDO_ENV})


class ErroSemSegredoTests(unittest.TestCase):
    def assertSemSegredo(self, texto):
        self.assertNotIn(SEGREDO_SK, texto)
        self.assertNotIn("sk-proj", texto)
        self.assertNotIn(SEGREDO_ENV, texto)

    def test_mascara_sk_e_valor_do_ambiente(self):
        with _ambiente_com_segredo():
            texto = voicenote.mask_secrets(f"a {SEGREDO_SK} b {SEGREDO_ENV} c sk-ab**cd")
        self.assertSemSegredo(texto)
        self.assertNotIn("sk-ab", texto)
        self.assertIn("[chave oculta]", texto)

    def test_safe_error_tem_tipo_e_http_sem_corpo(self):
        with _ambiente_com_segredo():
            texto = voicenote.safe_error(ErroDaAPI())
        self.assertSemSegredo(texto)
        self.assertTrue(texto.startswith("ErroDaAPI (HTTP 401):"))
        self.assertNotIn("raw", texto)  # o corpo bruto não entra

    def test_falha_na_transcricao_nao_vaza_na_tela_nem_no_resultado(self):
        with tempfile.TemporaryDirectory() as pasta, _ambiente_com_segredo():
            audio = Path(pasta) / "nota.m4a"
            audio.write_bytes(b"x")
            with patch.object(voicenote, "transcribe_audio", side_effect=ErroDaAPI()), \
                    contextlib.redirect_stdout(io.StringIO()) as tela:
                resultado = voicenote.process_single_audio(object(), audio, offer_format=False)
        self.assertFalse(resultado.success)
        self.assertSemSegredo(tela.getvalue())
        self.assertSemSegredo(resultado.error)
        self.assertIn("HTTP 401", resultado.error)

    def test_falha_na_nova_tentativa_nao_vaza(self):
        laco_falso = {"copies": 3, "starts": [0, 1, 2], "end": 3}
        chamadas = []

        def cria(**kwargs):
            chamadas.append(1)
            if len(chamadas) == 1:
                return SimpleNamespace(text="primeira")
            raise ErroDaAPI()

        client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=cria)))
        with tempfile.TemporaryDirectory() as pasta, _ambiente_com_segredo():
            audio = Path(pasta) / "parte.m4a"
            audio.write_bytes(b"x")
            with patch.object(voicenote, "find_loop", side_effect=[laco_falso, None]), \
                    patch.object(voicenote, "split_in_half", return_value=[]), \
                    contextlib.redirect_stdout(io.StringIO()) as tela:
                texto = voicenote.transcribe_part(client, audio)
        self.assertEqual(texto, "primeira")
        self.assertIn("nova tentativa falhou", tela.getvalue())
        self.assertSemSegredo(tela.getvalue())

    def test_falha_na_transformacao_nao_vaza(self):
        with tempfile.TemporaryDirectory() as pasta, _ambiente_com_segredo():
            saida = Path(pasta) / "nota.md"
            saida.write_text("LITERAL\n", encoding="utf-8")
            with patch.object(voicenote, "ask_transform_or_keep", return_value=True), \
                    patch.object(voicenote, "choose_transformation_path",
                                 return_value=voicenote.TRANSFORMATION_PATHS[1]), \
                    patch.object(voicenote, "format_transcript", side_effect=ErroDaAPI()), \
                    contextlib.redirect_stdout(io.StringIO()) as tela:
                estado = voicenote.offer_formatting(object(), "LITERAL", saida)
        self.assertEqual(estado, voicenote.TRANSFORMATION_ERROR)
        self.assertIn("Não consegui transformar", tela.getvalue())
        self.assertSemSegredo(tela.getvalue())

    def test_falha_ao_salvar_transformacao_nao_vaza(self):
        with tempfile.TemporaryDirectory() as pasta, _ambiente_com_segredo():
            saida = Path(pasta) / "nota.md"
            with patch.object(voicenote, "ask_transform_or_keep", return_value=True), \
                    patch.object(voicenote, "choose_transformation_path",
                                 return_value=voicenote.TRANSFORMATION_PATHS[1]), \
                    patch.object(voicenote, "format_transcript", return_value="NOVO"), \
                    patch.object(voicenote, "ask_transformation_instruction", return_value=""), \
                    patch.object(voicenote, "append_formatted", side_effect=OSError(SEGREDO_SK)), \
                    contextlib.redirect_stdout(io.StringIO()) as tela:
                estado = voicenote.offer_formatting(object(), "LITERAL", saida)
        self.assertEqual(estado, voicenote.TRANSFORMATION_ERROR)
        self.assertSemSegredo(tela.getvalue())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "precisa do ffmpeg instalado")
class FatiamentoDeQualquerCodecTests(unittest.TestCase):
    """WAV PCM não cabe em .m4a por cópia: antes o fatiamento quebrava aqui."""

    def _gera(self, pasta, nome, segundos, *codec):
        destino = Path(pasta) / nome
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=8000:duration={segundos}",
             # silêncio de 2 s a cada 20 s, pra o corte ter pausa onde cair
             "-af", "volume=enable='between(mod(t\\,20)\\,18\\,20)':volume=0",
             "-ac", "1", *codec, str(destino)],
            check=True,
        )
        return destino

    def test_wav_pcm_longo_e_fatiado_e_recodificado(self):
        with tempfile.TemporaryDirectory() as pasta:
            wav = self._gera(pasta, "reuniao.wav", 780, "-c:a", "pcm_s16le")
            self.assertEqual(voicenote.audio_codec(wav), "pcm_s16le")
            with patch.object(voicenote, "TEMP_DIR", Path(pasta) / "temp"), \
                    contextlib.redirect_stdout(io.StringIO()):
                partes = voicenote.split_audio(wav)
                metades = voicenote.split_in_half(wav)
            self.assertGreaterEqual(len(partes), 2)
            total = sum(voicenote.audio_duration_seconds(p) for p in partes)
            self.assertAlmostEqual(total, 780, delta=3)
            for parte in partes + metades:
                self.assertEqual(parte.suffix, ".m4a")
                self.assertEqual(voicenote.audio_codec(parte), "aac")
                self.assertGreater(voicenote.audio_duration_seconds(parte), 0)
            self.assertEqual(len(metades), 2)

    def test_aac_continua_sem_recodificar(self):
        with tempfile.TemporaryDirectory() as pasta:
            m4a = self._gera(pasta, "nota.m4a", 30, "-c:a", "aac")
            mp3_ou_outro = self._gera(pasta, "nota.webm", 5, "-c:a", "libopus") \
                if "libopus" in subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                                               capture_output=True, text=True).stdout else None
            self.assertIn("copy", voicenote.segment_codec_args(m4a))
            if mp3_ou_outro:
                self.assertIn("aac", voicenote.segment_codec_args(mp3_ou_outro))


class FakeProcess:
    """Popen de mentira: fica 'gravando' até receber q, terminate ou kill."""

    def __init__(self, aceita_q=True):
        self.aceita_q = aceita_q
        self.returncode = None
        self.recebido = []
        self.stdin = SimpleNamespace(write=self._write, flush=lambda: None)
        self.stderr = SimpleNamespace(readline=lambda: "")

    def _write(self, texto):
        if not self.aceita_q:
            raise BrokenPipeError("stdin fechado")
        self.recebido.append(texto)
        self.returncode = 0

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("ffmpeg", timeout)
        return self.returncode

    def terminate(self):
        self.recebido.append("terminate")
        self.returncode = -15

    def kill(self):
        self.recebido.append("kill")
        self.returncode = -9


class GravacaoSempreEncerraTests(unittest.TestCase):
    def _grava(self, processo, interrupcao):
        with tempfile.TemporaryDirectory() as pasta, \
                patch.object(voicenote, "FILA_DIR", Path(pasta)), \
                patch.object(voicenote.subprocess, "Popen", return_value=processo), \
                patch.object(voicenote, "flush_input_buffer"), \
                patch("builtins.input", side_effect=interrupcao), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(interrupcao):
                voicenote.record_audio("default")

    def test_ctrl_c_na_espera_manda_q_pro_ffmpeg(self):
        processo = FakeProcess()
        self._grava(processo, KeyboardInterrupt)
        self.assertEqual(processo.recebido, ["q\n"])
        self.assertIsNotNone(processo.poll())

    def test_eof_na_espera_tambem_encerra(self):
        processo = FakeProcess()
        self._grava(processo, EOFError)
        self.assertEqual(processo.recebido, ["q\n"])

    def test_sem_q_cai_pro_terminate(self):
        processo = FakeProcess(aceita_q=False)
        self._grava(processo, KeyboardInterrupt)
        self.assertEqual(processo.recebido, ["terminate"])
        self.assertIsNotNone(processo.poll())


class VersaoDoPythonTests(unittest.TestCase):
    def test_python_velho_explica_e_sai(self):
        with contextlib.redirect_stdout(io.StringIO()) as tela:
            with self.assertRaises(SystemExit) as saida:
                voicenote.check_python_version((3, 8, 18))
        self.assertEqual(saida.exception.code, 1)
        self.assertIn("3.9", tela.getvalue())
        self.assertIn("3.8", tela.getvalue())

    def test_python_minimo_passa(self):
        voicenote.check_python_version((3, 9, 0))
        voicenote.check_python_version((3, 13, 1))


if __name__ == "__main__":
    unittest.main()
