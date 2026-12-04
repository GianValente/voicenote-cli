import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import voicenote


DOCUMENTAR = voicenote.TRANSFORMATION_PATHS[0]
COMUNICAR = voicenote.TRANSFORMATION_PATHS[1]


class FormatacaoTests(unittest.TestCase):
    def setUp(self):
        # O portão 1 ("transformar?") passou a existir ANTES da escolha de
        # pista. Estes testes são sobre o portão 2 e o laço de retransformação —
        # então assumem "sim, transformar" e seguem. ⚠️ Quem testa o portão 1 é o
        # `test_dois_portoes.py`; duplicar aqui só criaria dois donos pra mesma
        # asserção, e é assim que uma delas envelhece calada.
        portao = patch.object(voicenote, "ask_transform_or_keep", return_value=True)
        portao.start()
        self.addCleanup(portao.stop)

    def test_menu_has_exactly_two_paths(self):
        output = io.StringIO()
        with patch("builtins.input", return_value=""), patch.object(
            voicenote, "flush_input_buffer"
        ), contextlib.redirect_stdout(output):
            self.assertEqual(
                voicenote.choose_transformation_path(), voicenote.AUTO_TRANSFORMATION_PATH
            )

        screen = output.getvalue()
        self.assertIn("1. Documentar", screen)
        self.assertIn("2. Comunicar", screen)
        self.assertIn("ENTER. transformar lendo a pista da transcrição", screen)
        self.assertIn("s. sair, ficar só com a transcrição", screen)
        self.assertNotIn("E-mail", screen)
        self.assertNotIn("WhatsApp", screen)
        self.assertNotIn("Lista de tarefas", screen)
        self.assertNotIn("Prompt pra uma IA", screen)

    def test_instruction_has_explicit_limit_and_empty_is_valid(self):
        with patch("builtins.input", return_value=""), patch.object(
            voicenote, "flush_input_buffer"
        ):
            self.assertEqual(voicenote.ask_transformation_instruction(), "")

        too_long = "x" * (voicenote.INSTRUCTION_MAX_CHARS + 1)
        with patch("builtins.input", side_effect=[too_long, "ok"]), patch.object(
            voicenote, "flush_input_buffer"
        ):
            self.assertEqual(voicenote.ask_transformation_instruction(), "ok")

    def _output_with_literal(self, directory):
        output_path = Path(directory) / "nota.md"
        output_path.write_text("LITERAL ORIGINAL\n", encoding="utf-8")
        return output_path

    # --- prova 1 -------------------------------------------------------
    # transcrição longa e concreta transforma; nunca mais existe saída dizendo
    # que a fala era curta ou vaga.
    def test_long_concrete_transcript_always_transforms(self):
        transcricao_longa = (
            "reunião de planejamento do trimestre, metas de vendas por região, "
            "revisão do orçamento de marketing, contratação de duas pessoas pro "
            "suporte, prazo do relatório na sexta, riscos do fornecedor, próximos passos."
        )
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=DOCUMENTAR
            ), patch.object(voicenote, "_ask", return_value="TEXTO TRANSFORMADO"), patch.object(
                voicenote, "ask_transformation_instruction", return_value=""
            ), patch.object(voicenote, "copy_to_clipboard"), contextlib.redirect_stdout(output):
                resultado = voicenote.offer_formatting(
                    object(), transcricao_longa, output_path
                )

        self.assertEqual(resultado, voicenote.TRANSFORMATION_APPLIED)
        screen = output.getvalue()
        self.assertNotIn("curta ou vaga", screen)
        self.assertIn("TEXTO TRANSFORMADO", screen)

    # --- prova 2 -------------------------------------------------------
    # a moldura instrui o modelo a ler ênfase e destinatário na própria
    # transcrição, com o texto completo e verbatim — é o material que faz
    # "o mais importante é X" sair em destaque.
    def test_format_frame_instructs_reading_emphasis_and_recipient_cues(self):
        transcricao = "o mais importante é revisar o contrato antes de sexta"
        prompts = []
        with patch.object(
            voicenote,
            "_ask",
            side_effect=lambda _client, prompt: prompts.append(prompt) or "SAÍDA",
        ):
            voicenote.format_transcript(object(), transcricao, DOCUMENTAR, "")

        self.assertEqual(len(prompts), 1)
        prompt = prompts[0]
        self.assertIn(transcricao, prompt)
        self.assertIn("emphasis", prompt.lower())
        self.assertIn("highlighted", prompt.lower())
        self.assertIn("recipient", prompt.lower())

    # --- prova 3 -------------------------------------------------------
    # o 1º shot não pede instrução: o dublê registra zero prompt de instrução
    # antes da 1ª transformação.
    def test_first_shot_never_asks_for_instruction(self):
        eventos = []

        def fake_format(_client, _transcript, _pista, instrucao):
            eventos.append(("format", instrucao))
            return "RESULTADO"

        def fake_ask_instruction():
            eventos.append(("ask_instruction", None))
            return ""  # ENTER: aceita e sai do laço

        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", side_effect=fake_format
            ), patch.object(
                voicenote, "ask_transformation_instruction", side_effect=fake_ask_instruction
            ), patch.object(voicenote, "copy_to_clipboard"):
                voicenote.offer_formatting(object(), "LITERAL ORIGINAL", output_path)

        self.assertEqual(eventos[0], ("format", ""))
        self.assertEqual(sum(1 for tipo, _ in eventos if tipo == "ask_instruction"), 1)

    # --- prova 4 -------------------------------------------------------
    # retransformar com instrução: o 2º shot recebe a transcrição ORIGINAL +
    # a instrução; o texto do 1º shot não entra no prompt.
    def test_retransform_uses_original_transcript_and_instruction(self):
        chamadas = []

        def fake_format(_client, transcript, _pista, instrucao):
            chamadas.append((transcript, instrucao))
            return "PRIMEIRA VERSÃO" if len(chamadas) == 1 else "SEGUNDA VERSÃO"

        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", side_effect=fake_format
            ), patch.object(
                voicenote,
                "ask_transformation_instruction",
                side_effect=["destacar o prazo", ""],
            ), patch.object(voicenote, "copy_to_clipboard"):
                resultado = voicenote.offer_formatting(
                    object(), "TRANSCRIÇÃO ORIGINAL", output_path
                )

        self.assertEqual(len(chamadas), 2)
        self.assertEqual(chamadas[0], ("TRANSCRIÇÃO ORIGINAL", ""))
        self.assertEqual(chamadas[1], ("TRANSCRIÇÃO ORIGINAL", "destacar o prazo"))
        self.assertEqual(resultado, voicenote.TRANSFORMATION_APPLIED)

    # --- prova 5 -------------------------------------------------------
    # ENTER no retransformar segue sem 2ª chamada.
    def test_enter_on_retransform_ends_without_second_call(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", return_value="RESULTADO ÚNICO"
            ) as format_mock, patch.object(
                voicenote, "ask_transformation_instruction", return_value=""
            ), patch.object(voicenote, "copy_to_clipboard"):
                resultado = voicenote.offer_formatting(
                    object(), "LITERAL ORIGINAL", output_path
                )

        self.assertEqual(format_mock.call_count, 1)
        self.assertEqual(resultado, voicenote.TRANSFORMATION_APPLIED)

    # --- prova 6 -------------------------------------------------------
    # retransformar 2x: o .md fica com UMA versão, não três.
    def test_retransform_twice_appends_single_block(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", side_effect=["V1", "V2", "V3"]
            ), patch.object(
                voicenote,
                "ask_transformation_instruction",
                side_effect=["ajuste 1", "ajuste 2", ""],
            ), patch.object(voicenote, "copy_to_clipboard"):
                voicenote.offer_formatting(object(), "LITERAL ORIGINAL", output_path)

            saved = output_path.read_text(encoding="utf-8")
            self.assertEqual(saved.count("## TEXTO TRANSFORMADO"), 1)
            self.assertEqual(saved.count("*Comunicar ·"), 1)
            self.assertIn("V3", saved)
            self.assertNotIn("V1", saved)
            self.assertNotIn("V2", saved)

    # --- prova 7 -------------------------------------------------------
    # transformação vazia ou erro do provedor: literal intacto, mensagem
    # honesta, sem desculpa sobre a fala.
    def test_empty_result_ends_without_retry_and_keeps_literal(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=DOCUMENTAR
            ), patch.object(voicenote, "format_transcript", return_value=""), patch.object(
                voicenote, "ask_transformation_instruction"
            ) as ask_instruction, contextlib.redirect_stdout(output):
                resultado = voicenote.offer_formatting(
                    object(), "LITERAL ORIGINAL", output_path
                )

            self.assertFalse(ask_instruction.called)
            self.assertEqual(resultado, voicenote.TRANSFORMATION_SHORT)
            saved = output_path.read_text(encoding="utf-8")
            self.assertEqual(saved, "LITERAL ORIGINAL\n")
            screen = output.getvalue()
            self.assertIn("devolveu vazio", screen)
            self.assertNotIn("curta ou vaga", screen)

    def test_provider_error_ends_without_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", side_effect=RuntimeError("provider down")
            ), patch.object(voicenote, "ask_transformation_instruction") as ask_instruction, contextlib.redirect_stdout(
                output
            ):
                resultado = voicenote.offer_formatting(
                    object(), "LITERAL ORIGINAL", output_path
                )

            self.assertFalse(ask_instruction.called)
            self.assertEqual(resultado, voicenote.TRANSFORMATION_ERROR)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "LITERAL ORIGINAL\n")
            screen = output.getvalue()
            self.assertIn("Não consegui transformar", screen)
            self.assertNotIn("curta ou vaga", screen)

    def test_noop_ends_without_retry_or_duplicate_literal(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", return_value="LITERAL ORIGINAL"
            ), patch.object(voicenote, "ask_transformation_instruction") as ask_instruction, contextlib.redirect_stdout(
                output
            ):
                resultado = voicenote.offer_formatting(
                    object(), "LITERAL ORIGINAL", output_path
                )

            self.assertFalse(ask_instruction.called)
            self.assertEqual(resultado, voicenote.TRANSFORMATION_NOOP)
            self.assertEqual(output_path.read_text(encoding="utf-8"), "LITERAL ORIGINAL\n")
            self.assertIn("não mudou o texto", output.getvalue())

    def test_success_shows_result_and_preserves_literal(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", return_value="RESULTADO TRANSFORMADO"
            ), patch.object(
                voicenote, "ask_transformation_instruction", return_value=""
            ), patch.object(voicenote, "copy_to_clipboard"):
                voicenote.offer_formatting(object(), "LITERAL ORIGINAL", output_path)

            saved = output_path.read_text(encoding="utf-8")
            self.assertIn("LITERAL ORIGINAL", saved)
            self.assertIn("RESULTADO TRANSFORMADO", saved)

    def test_title_is_generic_texto_transformado(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote, "format_transcript", return_value="RESULTADO TRANSFORMADO"
            ), patch.object(
                voicenote, "ask_transformation_instruction", return_value=""
            ), patch.object(voicenote, "copy_to_clipboard"), contextlib.redirect_stdout(output):
                voicenote.offer_formatting(object(), "LITERAL ORIGINAL", output_path)

        screen = output.getvalue()
        self.assertIn("TEXTO TRANSFORMADO", screen)
        self.assertNotIn("SÓ LIMPO", screen)
        self.assertNotIn("COMUNICAR\n", screen)

    # --- prova 8 -------------------------------------------------------
    # grep no código: o portão e a desculpa não existem mais.
    def test_gate_and_excuse_are_gone_from_source(self):
        source = Path(voicenote.__file__).read_text(encoding="utf-8")
        self.assertNotIn("DECISION_PROMPT", source)
        self.assertNotIn("CLEANUP_PROMPT", source)
        self.assertNotIn("curta ou vaga", source)


if __name__ == "__main__":
    unittest.main()
