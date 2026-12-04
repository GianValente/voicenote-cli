"""Documentar vira ata, concordância de pessoa completa e contagem de locutores.

As provas 1-4 são sobre a MOLDURA enviada ao modelo — o que é determinístico e
verificável sem rede é a instrução no prompt, não a obediência real do modelo a
ela. As provas 5-9 são sobre o programa (POST da diarização, pergunta de
locutores), que é lógica local e dá pra testar o comportamento de verdade.
"""

import contextlib
import io
import unittest
from pathlib import Path
from unittest.mock import patch

import diarizar
import voicenote


DOCUMENTAR = voicenote.TRANSFORMATION_PATHS[0]
COMUNICAR = voicenote.TRANSFORMATION_PATHS[1]

TRANSCRICAO_COM_LOCUTORES = (
    "**Locutor A** (00:00:00–00:00:05): a gente decidiu adiar o lançamento.\n"
    "**Locutor B** (00:00:05–00:00:12): eu fico responsável por avisar o time."
)

TRANSCRICAO_SEM_LOCUTORES = (
    "decidimos adiar o lançamento e eu fico responsável por avisar o time"
)

# Fala PARA uma pessoa que carrega um trecho SOBRE outra em 3ª pessoa (herdado
# de quando a fala ainda não era dirigida a ela). Conteúdo inventado.
TRANSCRICAO_TERCEIRA_PESSOA = (
    "Ana, manda isso pra ele. Lembra de fazer o teste com os amigos dele lá "
    "no Rio, porque ele sempre esquece."
)


def _prompt_para(pista, transcricao):
    """Captura o prompt final enviado ao modelo, sem chamar API de verdade."""
    capturados = []
    with patch.object(
        voicenote,
        "_ask",
        side_effect=lambda _client, prompt: capturados.append(prompt) or "SAÍDA",
    ):
        voicenote.format_transcript(object(), transcricao, pista, "")
    return capturados[0]


class DocumentarViraAtaTests(unittest.TestCase):
    # --- prova 1 ---------------------------------------------------------
    # entrada COM locutores, pista Documentar: a moldura pede atribuição por
    # locutor, e os rótulos da entrada sobrevivem verbatim dentro do prompt.
    def test_prova1_com_locutores_moldura_pede_atribuicao_e_rotulos_sobrevivem(self):
        prompt = _prompt_para(DOCUMENTAR, TRANSCRICAO_COM_LOCUTORES)

        self.assertIn(TRANSCRICAO_COM_LOCUTORES, prompt)
        self.assertIn("**Locutor A**", prompt)
        self.assertIn("**Locutor B**", prompt)
        self.assertIn("who pointed out what", prompt)
        self.assertIn("ATTRIBUTED BY SPEAKER", prompt)

    # --- prova 2 ---------------------------------------------------------
    # entrada SEM locutores, pista Documentar: a moldura proíbe explicitamente
    # inventar locutor, "the speaker" genérico ou "the author" — a seção de
    # autoria não deve existir pra essa entrada.
    def test_prova2_sem_locutores_nenhuma_atribuicao_inventada(self):
        prompt = _prompt_para(DOCUMENTAR, TRANSCRICAO_SEM_LOCUTORES)

        self.assertIn(TRANSCRICAO_SEM_LOCUTORES, prompt)
        self.assertIn("NEVER invent attribution", prompt)
        self.assertIn('no fabricated "Locutor A"', prompt)
        self.assertIn('no "the author"', prompt)
        self.assertIn(
            'Individual speech has no "who said what": it only has "what was said"',
            prompt,
        )

    # --- prova 3 ---------------------------------------------------------
    # a moldura de Documentar não impõe teto de caracteres (o orçamento de
    # tamanho é só do Comunicar) — nem cabeçalho vazio: seção sem conteúdo não aparece.
    def test_prova3_documentar_sem_teto_e_sem_secao_vazia(self):
        prompt = _prompt_para(DOCUMENTAR, TRANSCRICAO_SEM_LOCUTORES)

        self.assertNotIn("SIZE BUDGET", prompt)
        self.assertNotIn("500 characters", prompt)
        self.assertIn(
            "A heading with nothing behind it does not appear at all", prompt
        )
        self.assertIn("Decisions: none", prompt)  # citado como exemplo proibido


class ConcordanciaDePessoaTests(unittest.TestCase):
    # --- prova 4 ---------------------------------------------------------
    # `Comunicar` com destinatário nomeado: a moldura manda converter
    # possessivo e conjugação de 3ª pessoa junto com o pronome, não só trocar
    # "ele" por "você" e deixar o resto herdado da fala.
    def test_prova4_moldura_manda_converter_possessivo_e_conjugacao_junto(self):
        prompt = _prompt_para(COMUNICAR, TRANSCRICAO_TERCEIRA_PESSOA)

        self.assertIn(TRANSCRICAO_TERCEIRA_PESSOA, prompt)
        self.assertIn("THE AGREEMENT IS COMPLETE, NOT ONLY", prompt)
        self.assertIn("os amigos DELE", prompt)
        self.assertIn("os seus amigos", prompt)
        self.assertIn("ele lembra", prompt)
        self.assertIn("você lembra", prompt)
        self.assertIn("half-finished conversion", prompt)


class ContagemDeLocutoresTests(unittest.TestCase):
    def _fake_diarizer(self, capturados):
        class FakeDiarizer:
            def __init__(self, config, api_key, session):
                pass

            def transcribe(self, audio_path, speaker_count=None):
                capturados.append(speaker_count)
                return diarizar.DiarizationResult(text="literal", utterances=[])

        return FakeDiarizer

    def _rodar_diarize_audio(self, audio_path, resposta_pergunta):
        capturados = []
        with patch.object(voicenote.diarizar, "read_api_key", return_value="fixture-key"), patch.object(
            voicenote.diarizar, "load_config", return_value="fixture-config"
        ), patch.object(
            voicenote.diarizar, "load_http_dependency", return_value="fixture-http"
        ), patch.object(
            voicenote.diarizar, "AssemblyAIDiarizer", side_effect=self._fake_diarizer(capturados)
        ), patch.object(
            voicenote, "ask_speaker_count", return_value=resposta_pergunta
        ):
            voicenote.diarize_audio(audio_path)
        return capturados[0]

    # --- prova 5 ---------------------------------------------------------
    # grupo + número informado: o speaker_count chega até o cliente, e daí o
    # corpo do POST carrega `speakers_expected` com aquele número.
    def test_prova5_numero_informado_vai_como_speakers_expected(self):
        session_calls = []

        class FakeSession:
            def post(self, url, **kwargs):
                session_calls.append((url, kwargs))
                if url.endswith("/upload"):
                    return _resposta({"upload_url": "https://fixture.invalid/audio"})
                return _resposta({"id": "job-1"})

            def get(self, url, **kwargs):
                return _resposta(
                    {"status": "completed", "text": "literal", "utterances": []}
                )

        config = diarizar.DiarizationConfig(
            provider="assemblyai", endpoint="https://fixture.invalid/v2", poll_seconds=0
        )
        cliente = diarizar.AssemblyAIDiarizer(
            config, "fixture-key", FakeSession(), sleep=lambda _: None
        )
        with tempdir() as directory:
            audio = Path(directory) / "fixture.wav"
            audio.write_bytes(b"fixture")
            cliente.transcribe(audio, speaker_count=4)

        job_call = next(call for call in session_calls if call[0].endswith("/transcript"))
        body = job_call[1]["json"]
        self.assertEqual(body["speakers_expected"], 4)
        self.assertNotIn("speaker_options", body)

    # --- prova 6 ---------------------------------------------------------
    # grupo + ENTER: leva speaker_options.min_speakers_expected = 2, e NÃO
    # speakers_expected.
    def test_prova6_enter_vai_como_speaker_options_min_2(self):
        session_calls = []

        class FakeSession:
            def post(self, url, **kwargs):
                session_calls.append((url, kwargs))
                if url.endswith("/upload"):
                    return _resposta({"upload_url": "https://fixture.invalid/audio"})
                return _resposta({"id": "job-1"})

            def get(self, url, **kwargs):
                return _resposta(
                    {"status": "completed", "text": "literal", "utterances": []}
                )

        config = diarizar.DiarizationConfig(
            provider="assemblyai", endpoint="https://fixture.invalid/v2", poll_seconds=0
        )
        cliente = diarizar.AssemblyAIDiarizer(
            config, "fixture-key", FakeSession(), sleep=lambda _: None
        )
        with tempdir() as directory:
            audio = Path(directory) / "fixture.wav"
            audio.write_bytes(b"fixture")
            cliente.transcribe(audio, speaker_count=None)

        job_call = next(call for call in session_calls if call[0].endswith("/transcript"))
        body = job_call[1]["json"]
        self.assertEqual(body["speaker_options"], {"min_speakers_expected": 2})
        self.assertNotIn("speakers_expected", body)

    # a pergunta em si chega até o cliente com o valor certo, nos dois casos.
    def test_prova5e6_pergunta_liga_ate_o_cliente(self):
        with tempdir() as directory:
            audio = Path(directory) / "conversa.m4a"
            audio.write_bytes(b"fixture")

            self.assertEqual(self._rodar_diarize_audio(audio, 4), 4)
            self.assertEqual(self._rodar_diarize_audio(audio, None), None)

    # --- prova 7 ---------------------------------------------------------
    # modo individual: nenhum dos dois campos vai no POST — na verdade,
    # nenhum POST de diarização acontece, porque a rota A nunca é chamada.
    def test_prova7_modo_individual_nao_manda_nenhum_dos_dois_campos(self):
        with tempdir() as directory:
            audio = Path(directory) / "nota.m4a"
            output_path = Path(directory) / "nota.md"
            audio.write_bytes(b"fixture individual")

            with patch.object(
                voicenote, "transcribe_audio", return_value="texto individual"
            ), patch.object(voicenote, "diarize_audio") as diarize, patch.object(
                voicenote.diarizar, "AssemblyAIDiarizer"
            ) as assembly, patch.object(
                voicenote, "save_markdown", return_value=output_path
            ), patch.object(voicenote, "print_transcript"), patch.object(
                voicenote, "move_audio_to_processed"
            ), patch.object(voicenote, "clean_temp"):
                voicenote.process_single_audio(
                    object(), audio, show_transcript=False, offer_format=False,
                    mode=voicenote.MODE_INDIVIDUAL,
                )

            diarize.assert_not_called()
            assembly.assert_not_called()

    # --- prova 8 ---------------------------------------------------------
    # número inválido (0, 1, texto): recusa e repergunta; ENTER continua
    # valendo depois do erro; nunca devolve algo que viraria lixo no POST.
    def test_prova8_numero_invalido_recusa_e_repergunta(self):
        output = io.StringIO()
        with patch("builtins.input", side_effect=["0", "1", "abc", "3"]), patch.object(
            voicenote, "flush_input_buffer"
        ), contextlib.redirect_stdout(output):
            resultado = voicenote.ask_speaker_count()

        self.assertEqual(resultado, 3)
        screen = output.getvalue()
        self.assertEqual(screen.count("Não entendi"), 3)

    def test_prova8_enter_continua_valendo_como_nao_sei(self):
        with patch("builtins.input", return_value=""), patch.object(
            voicenote, "flush_input_buffer"
        ):
            self.assertIsNone(voicenote.ask_speaker_count())

    # --- extra ⛔ --------------------------------------------------------
    # se a AssemblyAI recusar o campo (HTTP de erro no /transcript), o erro
    # sobe como DiarizationError — não é engolido nem vira sucesso silencioso.
    def test_extra_recusa_da_api_nao_e_engolida(self):
        class FakeSession:
            def post(self, url, **kwargs):
                if url.endswith("/upload"):
                    return _resposta({"upload_url": "https://fixture.invalid/audio"})
                return _resposta({"error": "invalid speakers_expected"}, status_code=400)

            def get(self, url, **kwargs):
                raise AssertionError("não deveria chegar a consultar o job")

        config = diarizar.DiarizationConfig(
            provider="assemblyai", endpoint="https://fixture.invalid/v2", poll_seconds=0
        )
        cliente = diarizar.AssemblyAIDiarizer(
            config, "fixture-key", FakeSession(), sleep=lambda _: None
        )
        with tempdir() as directory:
            audio = Path(directory) / "fixture.wav"
            audio.write_bytes(b"fixture")
            with self.assertRaises(diarizar.DiarizationError):
                cliente.transcribe(audio, speaker_count=99)

    # --- prova 9 ---------------------------------------------------------
    # os módulos continuam importáveis (e recarregáveis) e coerentes entre si.
    def test_prova9_modulos_tocados_continuam_coerentes(self):
        import importlib

        importlib.reload(diarizar)
        importlib.reload(voicenote)
        self.assertTrue(callable(voicenote.ask_speaker_count))
        self.assertTrue(callable(diarizar.AssemblyAIDiarizer.transcribe))


def _resposta(payload, status_code=200):
    class FakeResponse:
        def __init__(self, payload, status_code):
            self.payload = payload
            self.status_code = status_code

        def json(self):
            return self.payload

    return FakeResponse(payload, status_code)


def tempdir():
    import tempfile

    return tempfile.TemporaryDirectory()


if __name__ == "__main__":
    unittest.main()
