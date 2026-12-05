"""O prompt de locutores não pode ficar mudo.

O defeito que este arquivo guarda: `ask_speaker_count()` retornava `None` em
silêncio no ENTER, e o upload + espera da diarização não imprimiam nada. A pessoa
apertava ENTER, não via nada, digitava o número — que ia pro vazio, porque a
função já tinha retornado. Resultado: uma transcrição de condição desconhecida
(com ou sem a contagem de locutores?), que não responde nada e PARECE resposta.

O que se testa — comportamento, não texto exato:
1. ENTER ecoa que vai inferir, e devolve `None`;
2. número ecoa que virou restrição dura, e devolve o número;
3. a espera de rede anuncia que está rodando;
4. o arquivo salvo grava a condição;
5. tela e arquivo dizem a MESMA frase (uma fonte, dois lugares).

⚠️ As asserções procuram as palavras-chave da decisão (`INFERIR`, `DURA`, a
contagem), nunca a frase inteira — teste que trava a redação reprova quem
melhora o texto.
"""
import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import voicenote


class TesteEcoDaEscolha(unittest.TestCase):
    """O prompt tem que dizer o que fez. Os dois caminhos."""

    def _perguntar(self, respostas):
        tela = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(tela))
            stack.enter_context(patch.object(voicenote, "flush_input_buffer"))
            stack.enter_context(patch("builtins.input", side_effect=respostas))
            valor = voicenote.ask_speaker_count()
        return valor, tela.getvalue()

    def test_1_enter_ECOA_que_vai_inferir(self):
        valor, tela = self._perguntar([""])
        self.assertIsNone(valor, "ENTER deve continuar significando 'não sei'")
        self.assertNotEqual(tela.strip(), "", "⛔ ENTER ficou MUDO")
        self.assertIn("INFERIR", tela.upper(),
                      f"o eco não diz que vai inferir. tela={tela!r}")

    def test_2_numero_ECOA_que_e_restricao_dura(self):
        valor, tela = self._perguntar(["3"])
        self.assertEqual(valor, 3)
        self.assertIn("3", tela, "o eco não confirma o número recebido")
        self.assertIn("DURA", tela.upper(),
                      f"o eco não diz que virou restrição dura. tela={tela!r}")

    def test_3_recusa_continua_recusando_e_depois_ecoa(self):
        """O outro lado da régua: o que já funcionava não pode regredir."""
        valor, tela = self._perguntar(["0", "abacaxi", "4"])
        self.assertEqual(valor, 4)
        self.assertIn("Não entendi", tela)
        self.assertIn("DURA", tela.upper())


class TesteEsperaAnunciada(unittest.TestCase):
    """Espera de rede sem sinal é indistinguível de travado."""

    def _diarizar(self, resposta):
        tela = io.StringIO()
        falso = SimpleNamespace(
            transcribe=lambda path, speaker_count=None: SimpleNamespace(
                text="oi", utterances=[]
            )
        )
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(tela))
            stack.enter_context(patch.object(voicenote, "flush_input_buffer"))
            stack.enter_context(patch("builtins.input", side_effect=[resposta]))
            stack.enter_context(patch.object(
                voicenote.diarizar, "read_api_key", return_value="chave-de-teste"))
            stack.enter_context(patch.object(voicenote.diarizar, "load_config",
                                             return_value=object()))
            stack.enter_context(patch.object(voicenote.diarizar,
                                             "load_http_dependency",
                                             return_value=object()))
            stack.enter_context(patch.object(voicenote.diarizar, "AssemblyAIDiarizer",
                                             return_value=falso))
            resultado, contagem = voicenote.diarize_audio(Path("conversa.m4a"))
        return resultado, contagem, tela.getvalue()

    def test_4_anuncia_que_esta_rodando_antes_da_rede(self):
        _, _, tela = self._diarizar("")
        self.assertIn("aguardando", tela.lower(),
                      f"⛔ a espera de rede não avisa nada. tela={tela!r}")

    def test_5_devolve_a_contagem_junto_do_resultado(self):
        """Sem isso, quem salva não sabe em que condição rodou."""
        _, contagem, _ = self._diarizar("2")
        self.assertEqual(contagem, 2)
        _, contagem_enter, _ = self._diarizar("")
        self.assertIsNone(contagem_enter)


class TesteCondicaoGravada(unittest.TestCase):
    """A pergunta de DEPOIS: em que condição esta transcrição rodou?"""

    def _salvar(self, contagem):
        resultado = SimpleNamespace(text="literal", utterances=[])
        with TemporaryDirectory() as pasta:
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(voicenote, "TRANSCRIPTS_DIR",
                                                 Path(pasta)))
                stack.enter_context(patch.object(voicenote.diarizar,
                                                 "render_markdown",
                                                 return_value="# corpo"))
                caminho = voicenote.save_diarized_markdown(
                    Path("conversa.m4a"), resultado, contagem)
            return caminho.read_text(encoding="utf-8")

    def test_6_arquivo_grava_a_inferencia(self):
        salvo = self._salvar(None)
        self.assertIn("corpo", salvo, "perdeu o conteúdo ao acrescentar o rodapé")
        self.assertIn("INFERIR", salvo.upper(),
                      "⛔ o arquivo não diz que a contagem foi inferida")

    def test_7_arquivo_grava_o_numero_declarado(self):
        salvo = self._salvar(4)
        self.assertIn("4", salvo)
        self.assertIn("DURA", salvo.upper())

    def test_8_tela_e_arquivo_dizem_a_MESMA_frase(self):
        """Duas redações do mesmo fato é como uma delas envelhece calada."""
        for contagem in (None, 3):
            frase = voicenote.describe_speaker_path(contagem)
            self.assertIn(frase, self._salvar(contagem),
                          "o arquivo não usa a frase canônica do caminho")


if __name__ == "__main__":
    unittest.main(verbosity=2)
