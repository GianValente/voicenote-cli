"""Menu de pistas com transporte simulado: sem API, sem áudio.

As respostas são fixtures: provam o contrato enviado ao modelo, não a qualidade
real da inferência. O mesmo contrato oferece Documentar e Comunicar em uma chamada.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import diarizar
import voicenote


class FakeClient:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **request):
        self.requests.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=response)
        )])


class EnterTransformaTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output_path = Path(self.directory.name) / "nota.md"
        self.screen = io.StringIO()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.screen))
        stack.enter_context(patch.object(voicenote, "flush_input_buffer"))
        self.clipboard = stack.enter_context(patch.object(voicenote, "copy_to_clipboard"))
        # O portão 1 vem antes; este arquivo testa o portão 2.
        stack.enter_context(patch.object(voicenote, "ask_transform_or_keep", return_value=True))

    def run_offer(self, transcript, responses, answers):
        self.output_path.write_text(transcript + "\n", encoding="utf-8")
        client = FakeClient(*responses)
        with patch("builtins.input", side_effect=answers) as user_input:
            status = voicenote.offer_formatting(client, transcript, self.output_path)
        return status, client.requests, user_input.call_args_list

    def test_enter_sends_original_and_both_paths_in_one_call_then_accepts(self):
        cases = (
            ("Registre a decisão: a revisão ficou para sexta.", "Decisão: revisar na sexta."),
            ("Mande para Ana: a revisão ficou para sexta.", "Ana, a revisão ficou para sexta."),
        )
        for transcript, response in cases:
            with self.subTest(transcript=transcript):
                status, requests, prompts = self.run_offer(transcript, [response], ["", ""])

                self.assertEqual(status, voicenote.TRANSFORMATION_APPLIED)
                self.assertEqual(len(requests), 1)
                self.assertEqual(requests[0]["model"], voicenote.FORMAT_MODEL)
                prompt = requests[0]["messages"][0]["content"]
                self.assertTrue(prompt.endswith(f"TRANSCRIPT:\n{transcript}\n"))
                for _, label, block in voicenote.TRANSFORMATION_PATHS:
                    self.assertIn(f"PATH {label}:\n{block}", prompt)
                self.assertIn("Infer exactly ONE transformation path", prompt)
                self.assertIn("neither path is a fixed default", prompt)
                self.assertIn("Apply ONLY the chosen path's instructions", prompt)
                self.assertIn("Documentar does not inherit Comunicar's size budget", prompt)
                self.assertEqual(len(prompts), 2)
                self.assertIn("Pista:", prompts[0].args[0])
                self.assertIn("Retransformar", prompts[1].args[0])
                saved = self.output_path.read_text(encoding="utf-8")
                self.assertTrue(saved.startswith(transcript + "\n"))
                self.assertEqual(saved.count("## TEXTO TRANSFORMADO"), 1)
                self.assertIn("*Pista da transcrição ·", saved)
                self.assertIn(response, saved)
                self.clipboard.assert_called_with(response)

    def test_manual_choices_still_apply_only_the_selected_path(self):
        for key, label, block in voicenote.TRANSFORMATION_PATHS:
            with self.subTest(choice=key):
                status, requests, prompts = self.run_offer(
                    "LITERAL ORIGINAL", ["RESULTADO"], [key, ""]
                )
                self.assertEqual(status, voicenote.TRANSFORMATION_APPLIED)
                self.assertEqual(len(requests), 1)
                self.assertEqual(len(prompts), 2)
                prompt = requests[0]["messages"][0]["content"]
                self.assertIn(f"Transformation path: {label}\n{block}", prompt)
                self.assertNotIn("Infer exactly ONE transformation path", prompt)
                for other_key, _, other_block in voicenote.TRANSFORMATION_PATHS:
                    if key != other_key:
                        self.assertNotIn(other_block, prompt)

    def test_s_skips_without_call_or_file_change(self):
        for answer in ("s", " S "):
            with self.subTest(answer=answer):
                status, requests, prompts = self.run_offer("LITERAL", [], [answer])
                self.assertEqual(status, voicenote.TRANSFORMATION_SKIPPED)
                self.assertEqual(requests, [])
                self.assertEqual(len(prompts), 1)
                self.assertEqual(self.output_path.read_text(encoding="utf-8"), "LITERAL\n")
        self.clipboard.assert_not_called()

    def test_invalid_input_can_recover_to_each_supported_choice(self):
        choices = (("", voicenote.AUTO_TRANSFORMATION_PATH),
                   ("1", voicenote.TRANSFORMATION_PATHS[0]),
                   ("2", voicenote.TRANSFORMATION_PATHS[1]), ("s", None))
        for answer, expected in choices:
            with self.subTest(answer=answer), patch(
                "builtins.input", side_effect=["inválido", answer]
            ) as user_input:
                self.assertEqual(voicenote.choose_transformation_path(), expected)
                self.assertEqual(user_input.call_count, 2)
        self.assertIn("Não entendi", self.screen.getvalue())

    def test_automatic_retransforms_accumulate_on_literal_and_stop_at_limit(self):
        corrections = ["tire o começo", "destaque o prazo", "mantenha a ordem original"]
        responses = [f"VERSÃO {i}" for i in range(4)]
        status, requests, prompts = self.run_offer(
            "LITERAL ORIGINAL", responses, ["", *corrections]
        )
        self.assertEqual(status, voicenote.TRANSFORMATION_APPLIED)
        self.assertEqual(len(requests), 1 + voicenote.MAX_RETRANSFORMACOES)
        self.assertEqual(len(prompts), 1 + voicenote.MAX_RETRANSFORMACOES)
        for index, request in enumerate(requests):
            prompt = request["messages"][0]["content"]
            self.assertTrue(prompt.endswith("TRANSCRIPT:\nLITERAL ORIGINAL\n"))
            for correction in corrections[:index]:
                self.assertIn(correction, prompt)
            for correction in corrections[index:]:
                self.assertNotIn(correction, prompt)
            for response in responses:
                self.assertNotIn(response, prompt)
        last_prompt = requests[-1]["messages"][0]["content"]
        self.assertIn("a de número maior vence", last_prompt)
        self.assertIn("1. tire o começo\n2. destaque o prazo\n3. mantenha a ordem original", last_prompt)
        saved = self.output_path.read_text(encoding="utf-8")
        self.assertTrue(saved.startswith("LITERAL ORIGINAL\n"))
        self.assertEqual(saved.count("## TEXTO TRANSFORMADO"), 1)
        self.assertIn(responses[-1], saved)
        for response in responses[:-1]:
            self.assertNotIn(response, saved)
        self.assertIn("Chegou ao teto de 3 retransformações", self.screen.getvalue())

    def test_empty_noop_and_provider_error_preserve_literal_without_retry(self):
        cases = ((None, voicenote.TRANSFORMATION_SHORT),
                 (" \n ", voicenote.TRANSFORMATION_SHORT),
                 ("LITERAL ORIGINAL", voicenote.TRANSFORMATION_NOOP),
                 (RuntimeError("fixture indisponível"), voicenote.TRANSFORMATION_ERROR))
        for response, expected in cases:
            for during_correction in (False, True):
                with self.subTest(response=response, during_correction=during_correction):
                    responses = ["RASCUNHO", response] if during_correction else [response]
                    answers = ["", "corrija o prazo"] if during_correction else [""]
                    status, requests, prompts = self.run_offer(
                        "LITERAL ORIGINAL", responses, answers
                    )
                    self.assertEqual(status, expected)
                    self.assertEqual(len(requests), len(responses))
                    self.assertEqual(len(prompts), len(answers))
                    self.assertEqual(
                        self.output_path.read_text(encoding="utf-8"), "LITERAL ORIGINAL\n"
                    )
        self.clipboard.assert_not_called()

    def test_individual_and_group_queue_use_same_menu_and_skip_counter(self):
        result = diarizar.DiarizationResult(
            text="DECISÃO ORIGINAL",
            utterances=[{"speaker": "A", "start": 0, "end": 1000,
                         "text": "DECISÃO ORIGINAL"}],
        )
        for mode in (voicenote.MODE_INDIVIDUAL, voicenote.MODE_GROUP):
            with self.subTest(mode=mode):
                audio_files = [Path(self.directory.name) / f"{mode}-{i}.m4a" for i in range(2)]
                output_paths = [audio.with_suffix(".md") for audio in audio_files]
                client = FakeClient("DECISÃO ORGANIZADA")
                screen = io.StringIO()
                with contextlib.ExitStack() as stack:
                    stack.enter_context(contextlib.redirect_stdout(screen))
                    stack.enter_context(patch("builtins.input", side_effect=["", "", "s"]))
                    replacements = {
                        "get_audio_files_from_queue": audio_files,
                        "file_size_mb": 1.0,
                        "ask_yes_no": True,
                        "choose_transcription_mode": mode,
                        "transcribe_audio": "DECISÃO ORIGINAL",
                        # `diarize_audio` devolve (resultado, contagem de locutores).
                        "diarize_audio": (result, None),
                    }
                    mocked = {name: stack.enter_context(patch.object(voicenote, name, return_value=value))
                              for name, value in replacements.items()}
                    stack.enter_context(patch.object(voicenote, "get_unique_output_path", side_effect=output_paths))
                    stack.enter_context(patch.object(voicenote, "move_audio_to_processed"))
                    stack.enter_context(patch.object(voicenote, "clean_temp"))
                    voicenote.transcribe_queue_flow(client)

                self.assertEqual(len(client.requests), 1)
                prompt = client.requests[0]["messages"][0]["content"]
                self.assertIn("DECISÃO ORIGINAL", prompt)
                if mode == voicenote.MODE_INDIVIDUAL:
                    mocked["diarize_audio"].assert_not_called()
                    self.assertEqual(mocked["transcribe_audio"].call_count, 2)
                    self.assertIn("Processados individuais: 2", screen.getvalue())
                else:
                    mocked["transcribe_audio"].assert_not_called()
                    self.assertEqual(mocked["diarize_audio"].call_count, 2)
                    self.assertIn(diarizar.render_markdown(audio_files[0], result), prompt)
                    self.assertIn("**Locutor A**", prompt)
                    self.assertIn("Processados com diarização: 2", screen.getvalue())
                self.assertIn("Transformação pulada (s): 1", screen.getvalue())
                self.assertIn("Transcritos com sucesso: 2", screen.getvalue())
                self.assertIn("Com erro: 0", screen.getvalue())
                self.assertNotIn("Erros de transformação:", screen.getvalue())
                for index, output_path in enumerate(output_paths):
                    saved = output_path.read_text(encoding="utf-8")
                    self.assertIn("DECISÃO ORIGINAL", saved)
                    self.assertEqual(saved.count("## TEXTO TRANSFORMADO"), 1 if index == 0 else 0)
                    if mode == voicenote.MODE_GROUP:
                        self.assertIn("**Locutor A**", saved)


if __name__ == "__main__":
    unittest.main()
