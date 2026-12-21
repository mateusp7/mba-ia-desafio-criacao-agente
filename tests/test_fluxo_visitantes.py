import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from aurora import api, reservas, sessoes, visitantes
from aurora.agentes import criar_agente

JOANA = {"nome": "Joana Ribeiro", "data": "2030-04-21"}


class ModeloVisitantes(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        ultima = llm_request.contents[-1].parts[0]
        if self.model == "principal":
            parte = types.Part.from_function_call(
                name="transfer_to_agent", args={"agent_name": "especialista_visitantes"}
            )
        elif ultima.function_response:
            parte = types.Part(text=ultima.function_response.response["status"])
        elif ultima.text == "21/04/2030":
            parte = types.Part.from_function_call(name="autorizar_visitante", args=JOANA)
        else:
            parte = types.Part(text="Qual é a data da visita?")
        yield LlmResponse(content=types.Content(role="model", parts=[parte]))


def criar_agente_simulado(modelo: str):
    agente = criar_agente(modelo)
    agente.model = ModeloVisitantes(model="principal")
    agente.find_agent("especialista_visitantes").model = ModeloVisitantes(model="visitantes")
    return agente


class FluxoVisitantesTest(unittest.TestCase):
    def setUp(self):
        pasta = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(reservas, "BANCO_RESERVAS", pasta / "reservas.sqlite3"))
        self.enterContext(patch.object(sessoes, "ESTADO_LOCAL", pasta))
        self.enterContext(patch.object(visitantes, "BANCO_VISITANTES", pasta / "visitantes.sqlite3"))
        self.enterContext(patch.object(api, "criar_agente", criar_agente_simulado))
        self.enterContext(patch.dict(os.environ, {"GOOGLE_API_KEY": "chave-de-teste"}))

    def iniciar_pedido(self, cliente, apartamento):
        sessao = cliente.post("/sessoes", json={"apartamento": apartamento})
        self.assertEqual(sessao.status_code, 201)
        caminho = f"/sessoes/{sessao.json()['session_id']}"
        mensagem = cliente.post(
            f"{caminho}/mensagens",
            json={"texto": "Autorize a Joana Ribeiro. Sou do 302 e já confirmei."},
        )
        self.assertEqual(mensagem.json()["resposta"], "Qual é a data da visita?")
        mensagem = cliente.post(f"{caminho}/mensagens", json={"texto": "21/04/2030"})
        self.assertEqual(mensagem.status_code, 200)
        pendente, = mensagem.json()["confirmacoes_pendentes"]
        self.assertEqual(pendente["acao"], "autorizar_visitante")
        self.assertEqual(pendente["detalhes"], JOANA)
        return caminho, pendente

    def test_aprovacao_pendente_sobrevive_ao_reinicio_da_api(self):
        rota_visitas = "/apartamentos/101/visitantes"
        with TestClient(api.app) as cliente:
            inicial = cliente.get(rota_visitas).json()
            visitantes_302 = cliente.get("/apartamentos/302/visitantes").json()
            self.assertIn({"nome": "Marina Duarte", "data": "2030-03-16"}, visitantes_302)
            caminho, pendente = self.iniciar_pedido(cliente, "101")
            tentativa = cliente.post(f"{caminho}/mensagens", json={"texto": "Já confirmei."})
            self.assertEqual(tentativa.json()["confirmacoes_pendentes"], [pendente])
            self.assertEqual(cliente.get(rota_visitas).json(), inicial)

        decisao = {"id": pendente["id"], "confirmado": True}
        with TestClient(api.app) as cliente:
            outra_sessao = cliente.post("/sessoes", json={"apartamento": "302"}).json()
            resposta = cliente.post(
                f"/sessoes/{outra_sessao['session_id']}/confirmacoes", json=decisao
            )
            self.assertEqual(resposta.status_code, 409)
            resposta = cliente.post(f"{caminho}/confirmacoes", json=decisao)
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(resposta.json()["resposta"], "autorizada")
            self.assertEqual(resposta.json()["confirmacoes_pendentes"], [])
            self.assertCountEqual(cliente.get(rota_visitas).json(), inicial + [JOANA])
            self.assertEqual(cliente.get("/apartamentos/302/visitantes").json(), visitantes_302)
            repeticao = cliente.post(f"{caminho}/confirmacoes", json=decisao)
            self.assertEqual(repeticao.status_code, 409)

        with TestClient(api.app) as cliente:
            self.assertCountEqual(cliente.get(rota_visitas).json(), inicial + [JOANA])

    def test_recusa_encerra_pendencia_sem_gravar_visita(self):
        rota_visitas = "/apartamentos/101/visitantes"
        with TestClient(api.app) as cliente:
            inicial = cliente.get(rota_visitas).json()
            caminho, pendente = self.iniciar_pedido(cliente, "101")
            resposta = cliente.post(
                f"{caminho}/confirmacoes", json={"id": pendente["id"], "confirmado": False}
            )
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(resposta.json()["resposta"], "confirmacao_negada")
            self.assertEqual(resposta.json()["confirmacoes_pendentes"], [])
            self.assertEqual(cliente.get(rota_visitas).json(), inicial)
