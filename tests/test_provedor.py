"""Ponto de troca de provedor: nome do modelo por variável e base URL do SDK. Sem rede."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import voicenote


def _sem_variaveis():
    env = {k: v for k, v in os.environ.items()
           if k not in ("VOICENOTE_TRANSCRIBE_MODEL", "VOICENOTE_FORMAT_MODEL")}
    return patch.dict(os.environ, env, clear=True)


class FakeClient:
    def __init__(self):
        self.pedidos = []
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._transcreve))
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._conversa))

    def _transcreve(self, **pedido):
        self.pedidos.append(("transcricao", pedido["model"]))
        return SimpleNamespace(text="texto")

    def _conversa(self, **pedido):
        self.pedidos.append(("transformacao", pedido["model"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])


class ModeloPorVariavelTests(unittest.TestCase):
    def test_padrao_sao_os_modelos_atuais(self):
        with _sem_variaveis():
            self.assertEqual(voicenote.transcribe_model(), "gpt-4o-mini-transcribe")
            self.assertEqual(voicenote.format_model(), "gpt-5.4-mini")

    def test_variavel_vazia_cai_no_padrao(self):
        with patch.dict(os.environ, {"VOICENOTE_TRANSCRIBE_MODEL": "  ", "VOICENOTE_FORMAT_MODEL": ""}):
            self.assertEqual(voicenote.transcribe_model(), voicenote.MODEL)
            self.assertEqual(voicenote.format_model(), voicenote.FORMAT_MODEL)

    def test_variaveis_chegam_nas_chamadas_e_no_arquivo(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as pasta, \
                patch.dict(os.environ, {"VOICENOTE_TRANSCRIBE_MODEL": "whisper-local",
                                        "VOICENOTE_FORMAT_MODEL": "llama-local"}), \
                patch.object(voicenote, "TRANSCRIPTS_DIR", Path(pasta)), \
                contextlib.redirect_stdout(io.StringIO()):
            audio = Path(pasta) / "nota.m4a"
            audio.write_bytes(b"x")
            voicenote.transcribe_file(client, audio)
            voicenote._ask(client, "prompt")
            salvo = voicenote.save_markdown(audio, "texto")
            voicenote.append_formatted(salvo, "Comunicar", "ok")
            conteudo = salvo.read_text(encoding="utf-8")
        self.assertEqual(client.pedidos, [("transcricao", "whisper-local"),
                                          ("transformacao", "llama-local")])
        self.assertIn("**Modelo:** whisper-local", conteudo)
        self.assertIn("modelo llama-local", conteudo)


class BaseUrlTests(unittest.TestCase):
    def test_sdk_openai_respeita_OPENAI_BASE_URL(self):
        # o voicenote cria o cliente com OpenAI() sem argumentos: a base vem do ambiente
        from openai import OpenAI
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "http://127.0.0.1:8000/v1",
                                     "OPENAI_API_KEY": "qualquer-coisa"}):
            cliente = OpenAI()
        self.assertEqual(str(cliente.base_url).rstrip("/"), "http://127.0.0.1:8000/v1")


if __name__ == "__main__":
    unittest.main()
