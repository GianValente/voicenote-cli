"""Camada de sistema operacional, modo sem diarização, versão e import. Sem rede."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import voicenote

RAIZ = Path(voicenote.__file__).resolve().parent


class BackendDeAudioTests(unittest.TestCase):
    def test_backend_padrao_por_sistema(self):
        esperado = {"Darwin": "avfoundation", "Windows": "dshow", "Linux": "pulse"}
        for sistema, backend in esperado.items():
            with self.subTest(sistema), patch.object(voicenote, "SYSTEM", sistema), \
                    patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": ""}):
                self.assertEqual(voicenote.audio_backend(), backend)

    def test_variavel_forca_o_backend(self):
        with patch.object(voicenote, "SYSTEM", "Linux"), \
                patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": "ALSA"}):
            self.assertEqual(voicenote.audio_backend(), "alsa")
        with patch.object(voicenote, "SYSTEM", "Linux"), \
                patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": "inventado"}):
            self.assertEqual(voicenote.audio_backend(), "pulse")

    def test_argumentos_de_entrada_do_ffmpeg(self):
        casos = {
            "avfoundation": ("2", ["-f", "avfoundation", "-i", ":2"]),
            "dshow": ("Microfone (USB)", ["-f", "dshow", "-i", "audio=Microfone (USB)"]),
            "pulse": ("", ["-f", "pulse", "-i", "default"]),
            "alsa": ("hw:1", ["-f", "alsa", "-i", "hw:1"]),
        }
        for backend, (device, args) in casos.items():
            with self.subTest(backend), patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": backend}):
                self.assertEqual(voicenote.ffmpeg_input_args(device), args)

    def test_dica_de_instalar_ffmpeg_por_sistema(self):
        dicas = {"Darwin": "brew install ffmpeg", "Windows": "winget install", "Linux": "apt install ffmpeg"}
        for sistema, trecho in dicas.items():
            with self.subTest(sistema), patch.object(voicenote, "SYSTEM", sistema):
                self.assertIn(trecho, voicenote.ffmpeg_install_hint())

    def test_dshow_lista_dispositivos_pelo_nome(self):
        saida = (
            '[dshow @ 000001] "Microfone (Realtek Audio)" (audio)\n'
            '[dshow @ 000001]   Alternative name "@device_cm_{X}"\n'
            '[dshow @ 000001] "Integrated Camera" (video)\n'
        )
        falso = subprocess.CompletedProcess([], 1, stdout="", stderr=saida)
        with patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": "dshow"}), \
                patch.object(voicenote.subprocess, "run", return_value=falso):
            self.assertEqual(voicenote.enumerate_audio_devices(),
                             [("Microfone (Realtek Audio)", "Microfone (Realtek Audio)")])

    def test_dshow_escolhe_pelo_numero(self):
        with patch.dict(os.environ, {"VOICENOTE_AUDIO_BACKEND": "dshow"}), \
                patch.object(voicenote, "enumerate_audio_devices",
                             return_value=[("Mic A", "Mic A"), ("Mic B", "Mic B")]), \
                patch.object(voicenote, "flush_input_buffer"), \
                patch("builtins.input", side_effect=["9", "2"]), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(voicenote.choose_audio_device(), ("Mic B", "Mic B"))


class ClipboardTests(unittest.TestCase):
    def _copia(self, sistema, existentes):
        chamadas = []

        def run(cmd, **kwargs):
            chamadas.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(voicenote, "SYSTEM", sistema), \
                patch.object(voicenote.shutil, "which", side_effect=lambda c: c if c in existentes else None), \
                patch.object(voicenote.subprocess, "run", side_effect=run), \
                contextlib.redirect_stdout(io.StringIO()) as tela:
            voicenote.copy_to_clipboard("ação")
        return chamadas, tela.getvalue()

    def test_mac_usa_pbcopy(self):
        chamadas, _ = self._copia("Darwin", {"pbcopy"})
        self.assertEqual(chamadas[0][0], ["pbcopy"])
        self.assertEqual(chamadas[0][1]["input"], "ação".encode("utf-8"))

    def test_linux_prefere_wl_copy_e_cai_pro_xclip(self):
        chamadas, _ = self._copia("Linux", {"wl-copy", "xclip"})
        self.assertEqual(chamadas[0][0], ["wl-copy"])
        chamadas, _ = self._copia("Linux", {"xclip"})
        self.assertEqual(chamadas[0][0], ["xclip", "-selection", "clipboard"])

    def test_windows_manda_utf16_pro_clip(self):
        chamadas, _ = self._copia("Windows", {"clip"})
        self.assertEqual(chamadas[0][0], ["clip"])
        self.assertEqual(chamadas[0][1]["input"], ("﻿" + "ação").encode("utf-16-le"))

    def test_sem_ferramenta_avisa_e_nao_quebra(self):
        chamadas, tela = self._copia("Linux", set())
        self.assertEqual(chamadas, [])
        self.assertIn("Clipboard automático indisponível", tela)
        self.assertIn("xclip", tela)


class ModoSemDiarizacaoTests(unittest.TestCase):
    def test_sem_chave_vai_direto_pro_individual_e_explica(self):
        with patch.object(voicenote.diarizar, "availability",
                          return_value="falta definir a variável ASSEMBLYAI_API_KEY"), \
                patch("builtins.input", side_effect=AssertionError("não devia perguntar")), \
                contextlib.redirect_stdout(io.StringIO()) as tela:
            self.assertEqual(voicenote.choose_transcription_mode(), voicenote.MODE_INDIVIDUAL)
        self.assertIn("ASSEMBLYAI_API_KEY", tela.getvalue())

    def test_com_chave_oferece_os_dois_modos(self):
        with patch.object(voicenote.diarizar, "availability", return_value=None), \
                patch.object(voicenote, "flush_input_buffer"), \
                patch("builtins.input", side_effect=["x", "2"]), \
                contextlib.redirect_stdout(io.StringIO()) as tela:
            self.assertEqual(voicenote.choose_transcription_mode(), voicenote.MODE_GROUP)
        self.assertIn("Conversa em grupo", tela.getvalue())


class VersaoEImportTests(unittest.TestCase):
    def _roda(self, *args, home):
        env = {k: v for k, v in os.environ.items()
               if k not in ("OPENAI_API_KEY", "ASSEMBLYAI_API_KEY", "VOICENOTE_HOME")}
        env.update(HOME=home, USERPROFILE=home, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, *args], cwd=home, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_version_responde_e_nao_cria_nada(self):
        with tempfile.TemporaryDirectory() as home:
            for flag in ("--version", "-V"):
                saida = self._roda(str(RAIZ / "voicenote.py"), flag, home=home)
                self.assertEqual(saida.returncode, 0, saida.stderr)
                self.assertEqual(saida.stdout.strip(), f"VoiceNote CLI {voicenote.__version__}")
            self.assertEqual(os.listdir(home), [])  # nem ~/.voicenote nasceu

    def test_versao_e_0_3_0(self):
        self.assertEqual(voicenote.__version__, "0.3.0")
        self.assertEqual(voicenote.VERSAO, voicenote.__version__)

    def test_import_num_home_vazio_nao_escreve_nada(self):
        with tempfile.TemporaryDirectory() as home:
            codigo = (f"import sys; sys.path.insert(0, {str(RAIZ)!r}); import voicenote, diarizar; "
                      "print(voicenote.BASE_DIR); print(diarizar.availability())")
            saida = self._roda("-c", codigo, home=home)
            self.assertEqual(saida.returncode, 0, saida.stderr)
            base, motivo = saida.stdout.strip().splitlines()
            self.assertEqual(Path(base), Path(home) / ".voicenote")
            self.assertIn("ASSEMBLYAI_API_KEY", motivo)
            self.assertEqual(os.listdir(home), [])

    def test_sem_chave_da_openai_explica_e_sai(self):
        with tempfile.TemporaryDirectory() as home:
            saida = self._roda(str(RAIZ / "voicenote.py"), home=home)
        texto = saida.stdout
        self.assertEqual(saida.returncode, 1)
        # ou falta o ffmpeg (máquina sem ffmpeg) ou falta a chave: os dois explicam o que fazer
        self.assertTrue("OPENAI_API_KEY" in texto or "Instale" in texto, texto)


if __name__ == "__main__":
    unittest.main()
