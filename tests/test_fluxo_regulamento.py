import os
import unittest

from dotenv import load_dotenv
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from aurora.agentes import criar_agente
from aurora.reservas import RAIZ

PERGUNTA = "Até que horas a piscina funciona aos domingos?"


class ModeloComChamadasDuplicadas(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        ultima = llm_request.contents[-1]
        if any(parte.function_response for parte in ultima.parts or []):
            faixa = "das 9h às 20h" if self.model == "especialista" else "das 8h às 22h"
            partes = [types.Part(text=f"A piscina funciona aos domingos {faixa}.")]
        else:
            if self.model == "especialista":
                chamada = types.Part.from_function_call(
                    name="consultar_regulamento",
                    args={"capitulo": "IV", "termos": ["piscina"]},
                )
            else:
                chamada = types.Part.from_function_call(
                    name="especialista_regulamento", args={"request": PERGUNTA}
                )
            partes = [
                types.Part(text="Vou consultar o regulamento."),
                chamada,
                chamada.model_copy(deep=True),
            ]
        yield LlmResponse(content=types.Content(role="model", parts=partes))


class FluxoRegulamentoTest(unittest.IsolatedAsyncioTestCase):
    async def verificar_resposta(self, agente):
        sessoes = InMemorySessionService()
        sessao = await sessoes.create_session(app_name="aurora", user_id="teste")
        mensagem = types.Content(role="user", parts=[types.Part(text=PERGUNTA)])

        async with Runner(
            app_name="aurora", agent=agente, session_service=sessoes
        ) as runner:
            eventos = [
                evento
                async for evento in runner.run_async(
                    user_id="teste", session_id=sessao.id, new_message=mensagem
                )
            ]

        mensagens = [
            (evento.author, parte.text)
            for evento in eventos
            if evento.content and evento.content.role == "model" and not evento.partial
            for parte in evento.content.parts or []
            if parte.text and not parte.thought
        ]
        self.assertEqual(len(mensagens), 1, mensagens)
        agente_que_respondeu, resposta = mensagens[0]
        self.assertEqual(agente_que_respondeu, "assistente_aurora")
        self.assertRegex(resposta, r"\b20\s*(?:h\b|:00\b)")
        self.assertNotRegex(resposta, r"\b22\s*(?:h\b|:00\b)")

        chamadas = [
            chamada.name for evento in eventos for chamada in evento.get_function_calls()
        ]
        self.assertEqual(chamadas.count("especialista_regulamento"), 1)
        self.assertEqual(chamadas.count("consultar_regulamento"), 1)

    async def test_modelo_simulado_que_repete_chamadas(self):
        agente = criar_agente("gemini-3.1-flash-lite")
        agente.model = ModeloComChamadasDuplicadas(model="principal")
        regulamento = agente.find_agent("especialista_regulamento")
        regulamento.model = ModeloComChamadasDuplicadas(model="especialista")
        await self.verificar_resposta(agente)

    @unittest.skipUnless(os.getenv("AURORA_TESTE_GEMINI") == "1", "Teste ao vivo opcional")
    async def test_gemini_com_prompt_atual(self):
        load_dotenv(RAIZ / ".env")
        self.assertTrue(os.getenv("GOOGLE_API_KEY"), "Configure GOOGLE_API_KEY no .env")
        modelo = os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"
        await self.verificar_resposta(criar_agente(modelo))
