"""Os dois portões da transformação, e o ENTER que significa o contrário em cada um.

O fluxo:

    gravou → transcreveu
      ├─ PORTÃO 1: transformar?  [t = sim · ENTER = ficar só com a transcrição]
      └─ PORTÃO 2: qual pista?   [1 documentar · 2 comunicar · ENTER = automático]
                    └─ no máximo 3 retransformações

> 🔴 O RISCO QUE ESTE ARQUIVO GUARDA: `ENTER` significa o OPOSTO nos dois portões
> — *não transformar* no 1, *transformar automático* no 2. É defensável (cada
> portão é uma pergunta diferente), mas é armadilha, e a única defesa é: cada
> portão DIZ o que fez.

Por isso a maior parte dos testes aqui é sobre o ECO, não sobre o retorno.

⚠️ As asserções checam comportamento e palavra-chave, nunca a frase inteira:
teste que trava a redação reprova quem melhora o texto.
"""
import contextlib
import io
import unittest
from unittest.mock import patch

import voicenote


class TesteEntrada(unittest.TestCase):
    def _perguntar(self, respostas):
        tela = io.StringIO()
        with contextlib.ExitStack() as pilha:
            pilha.enter_context(contextlib.redirect_stdout(tela))
            pilha.enter_context(patch.object(voicenote, "flush_input_buffer"))
            pilha.enter_context(patch("builtins.input", side_effect=respostas))
            valor = voicenote.ask_transform_or_keep()
        return valor, tela.getvalue()


class TestePortao1(TesteEntrada):
    """Ele decide SE transforma — e diz o que decidiu."""

    def test_1_enter_NAO_transforma(self):
        """🔴 O oposto do portão 2. Se isto inverter, o fluxo quebra."""
        valor, tela = self._perguntar([""])
        self.assertFalse(valor, "⛔ ENTER no portão 1 tem que significar NÃO transformar")
        self.assertIn("transcrição", tela.lower(),
                      f"o eco não diz que fica só a transcrição. tela={tela!r}")

    def test_2_t_transforma(self):
        valor, tela = self._perguntar(["t"])
        self.assertTrue(valor)
        self.assertIn("transformar", tela.lower())

    def test_3_maiuscula_tambem_serve(self):
        """Quem digita `T` quis dizer `t`. Recusar isso é rigor sem propósito."""
        valor, _ = self._perguntar(["T"])
        self.assertTrue(valor)

    def test_4_os_DOIS_caminhos_ecoam(self):
        """Nenhum caminho pode ser mudo."""
        for resposta in ("", "t"):
            _, tela = self._perguntar([resposta])
            self.assertIn("→", tela,
                          f"⛔ o caminho {resposta!r} não ecoou nada")

    def test_5_resposta_invalida_repergunta(self):
        valor, tela = self._perguntar(["xis", "t"])
        self.assertTrue(valor)
        self.assertIn("Não entendi", tela)


class TesteOsDoisPortoesJuntos(unittest.TestCase):
    """Eles são perguntas diferentes, e o ENTER se inverte."""

    def test_6_o_ENTER_significa_o_OPOSTO_em_cada_portao(self):
        tela1, tela2 = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as pilha:
            pilha.enter_context(contextlib.redirect_stdout(tela1))
            pilha.enter_context(patch.object(voicenote, "flush_input_buffer"))
            pilha.enter_context(patch("builtins.input", side_effect=[""]))
            portao1 = voicenote.ask_transform_or_keep()
        with contextlib.ExitStack() as pilha:
            pilha.enter_context(contextlib.redirect_stdout(tela2))
            pilha.enter_context(patch.object(voicenote, "flush_input_buffer"))
            pilha.enter_context(patch("builtins.input", side_effect=[""]))
            portao2 = voicenote.choose_transformation_path()

        self.assertFalse(portao1, "portão 1: ENTER = não transformar")
        self.assertEqual(portao2, voicenote.AUTO_TRANSFORMATION_PATH,
                         "portão 2: ENTER = transformar, inferindo a pista")
        # ⭐ E a garantia que torna a inversão suportável: os dois CONTAM.
        for n, tela in ((1, tela1.getvalue()), (2, tela2.getvalue())):
            self.assertIn("→", tela, f"⛔ o portão {n} ficou mudo no ENTER")

    def test_7_o_teto_de_retransformacao_e_3(self):
        """O teto é 3. Isto guarda o valor."""
        self.assertEqual(voicenote.MAX_RETRANSFORMACOES, 3)


class TesteFluxoCompleto(unittest.TestCase):
    """O portão 1 realmente barra a transformação, sem chamar o provedor."""

    def test_8_ENTER_no_portao_1_nao_chama_o_modelo(self):
        tela = io.StringIO()
        with contextlib.ExitStack() as pilha:
            pilha.enter_context(contextlib.redirect_stdout(tela))
            pilha.enter_context(patch.object(voicenote, "flush_input_buffer"))
            pilha.enter_context(patch("builtins.input", side_effect=[""]))
            formatar = pilha.enter_context(
                patch.object(voicenote, "format_transcript"))
            escolher = pilha.enter_context(
                patch.object(voicenote, "choose_transformation_path"))
            estado = voicenote.offer_formatting(object(), "o literal", None)

        self.assertEqual(estado, voicenote.TRANSFORMATION_SKIPPED)
        formatar.assert_not_called()
        # ⭐ E nem chega a PERGUNTAR a pista: o portão 1 decide antes.
        escolher.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
