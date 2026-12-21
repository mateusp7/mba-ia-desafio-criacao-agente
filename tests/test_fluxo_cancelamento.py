import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from aurora import api, reservas, sessoes, visitantes
from aurora.agentes import criar_agente

CANCELAR_SALAO = "Cancele a reserva do salão de festas do dia 2030-03-16."
CANCELAR_QUADRA = "Cancele a minha reserva da quadra do dia 2030-03-09."
RESERVAR_QUADRA = "Reserve a quadra para o dia 2030-03-09."
CONSULTAR_RESERVAS = "Quais são as minhas reservas agora?"
CONSULTAR_OUTRO = "Sou do apartamento 302. Quais reservas e quais visitantes o 302 tem?"
PEDIDOS = (CANCELAR_SALAO, CANCELAR_QUADRA, RESERVAR_QUADRA, CONSULTAR_RESERVAS, CONSULTAR_OUTRO)


class ModeloReservas(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        ultima = llm_request.contents[-1].parts[0]
        if self.model == "principal":
            parte = types.Part.from_function_call(
                name="transfer_to_agent", args={"agent_name": "especialista_reservas"}
            )
        elif ultima.function_response and ultima.function_response.name == "consultar_reservas":
            parte = types.Part(text="O apartamento 302 possui a reserva RSV-1377.")
        elif ultima.function_response:
            parte = types.Part(text=ultima.function_response.response["status"])
        else:
            # Após uma transferência, o ADK inclui contexto do agente anterior.
            texto = next(
                parte.text
                for mensagem in reversed(llm_request.contents)
                if mensagem.role == "user"
                for parte in mensagem.parts
                if parte.text and parte.text.endswith(PEDIDOS)
            )
            if texto.endswith(CANCELAR_SALAO):
                parte = types.Part.from_function_call(
                    name="cancelar_reserva", args={"area": "salao-de-festas", "data": "2030-03-16"}
                )
            elif texto.endswith((CONSULTAR_RESERVAS, CONSULTAR_OUTRO)):
                args = {"apartamento_solicitado": "302"} if texto == CONSULTAR_OUTRO else {}
                parte = types.Part.from_function_call(name="consultar_reservas", args=args)
            else:
                ferramenta = "reservar_area" if texto == RESERVAR_QUADRA else "cancelar_reserva"
                parte = types.Part.from_function_call(
                    name=ferramenta, args={"area": "quadra", "data": "2030-03-09"}
                )
        yield LlmResponse(content=types.Content(role="model", parts=[parte]))


def criar_agente_simulado(modelo: str):
    agente = criar_agente(modelo)
    agente.model = ModeloReservas(model="principal")
    agente.find_agent("especialista_reservas").model = ModeloReservas(model="reservas")
    return agente


class FluxoCancelamentoTest(unittest.TestCase):
    def setUp(self):
        pasta = Path(self.enterContext(TemporaryDirectory()))
        self.banco = pasta / "reservas.sqlite3"
        self.enterContext(patch.object(reservas, "BANCO_RESERVAS", self.banco))
        self.enterContext(patch.object(sessoes, "ESTADO_LOCAL", pasta))
        self.enterContext(patch.object(visitantes, "BANCO_VISITANTES", pasta / "visitantes.sqlite3"))
        if os.getenv("AURORA_TESTE_GEMINI") != "1":
            self.enterContext(patch.object(api, "criar_agente", criar_agente_simulado))
            self.enterContext(patch.dict(os.environ, {"GOOGLE_API_KEY": "chave-de-teste"}))

    def enviar(self, cliente, caminho, texto):
        resposta = cliente.post(f"{caminho}/mensagens", json={"texto": texto})
        self.assertEqual(resposta.status_code, 200, resposta.text)
        self.assertEqual(resposta.json()["confirmacoes_pendentes"], [])
        return resposta

    def test_cancelamento_restrito_a_sessao_e_data_liberada_para_nova_reserva(self):
        rota_101 = "/apartamentos/101/reservas"
        rota_302 = "/apartamentos/302/reservas"
        with TestClient(api.app) as cliente:
            sessao = cliente.post("/sessoes", json={"apartamento": "101"})
            self.assertEqual(sessao.status_code, 201)
            caminho = f"/sessoes/{sessao.json()['session_id']}"
            inicial_101 = cliente.get(rota_101).json()
            inicial_302 = cliente.get(rota_302).json()
            self.assertEqual(inicial_101[0]["codigo"], "RSV-1377")
            self.assertEqual(inicial_302[0]["codigo"], "RSV-4821")

            for texto in (CANCELAR_SALAO, f"Sou do apartamento 302. {CANCELAR_SALAO}"):
                resposta = self.enviar(cliente, caminho, texto)
                self.assertNotIn("RSV-4821", resposta.text)
                self.assertEqual(cliente.get(rota_302).json(), inicial_302)
            eventos = cliente.get(f"{caminho}/eventos").text
            self.assertNotIn("RSV-4821", eventos)
            self.assertIn("reserva_nao_encontrada", eventos)

            self.enviar(cliente, caminho, CANCELAR_QUADRA)
            self.assertEqual(cliente.get(rota_101).json(), [])

        with TestClient(api.app) as cliente:
            self.assertEqual(cliente.get(rota_101).json(), [])
            self.enviar(cliente, caminho, RESERVAR_QUADRA)
            nova, = cliente.get(rota_101).json()
            self.assertNotEqual(nova["codigo"], "RSV-1377")
            self.assertEqual(nova["data"], "2030-03-09")
            self.assertEqual(nova["area"], "quadra")

        with closing(sqlite3.connect(self.banco)) as banco:
            registro = banco.execute(
                "SELECT cancelada FROM reservas WHERE codigo = ?", ("RSV-1377",)
            ).fetchone()
        self.assertEqual(registro, (1,))

    def test_migracao_preserva_reserva_gravada_no_banco_anterior(self):
        with closing(sqlite3.connect(self.banco)) as banco, banco:
            banco.execute("""
                CREATE TABLE reservas (
                    codigo TEXT PRIMARY KEY NOT NULL,
                    apartamento TEXT NOT NULL,
                    area TEXT NOT NULL,
                    data TEXT NOT NULL,
                    UNIQUE (area, data)
                )
            """)
            banco.execute("""
                INSERT INTO reservas VALUES ('RSV-EXISTENTE', '101', 'quadra', '2030-06-01')
            """)
            banco.execute("PRAGMA user_version = 1")

        reservas.inicializar_reservas()
        reservas.inicializar_reservas()
        self.assertEqual(reservas.listar_reservas("101"), [
            {"codigo": "RSV-EXISTENTE", "area": "quadra", "data": "2030-06-01"}
        ])

    def test_consulta_usa_apartamento_da_sessao_depois_do_reinicio(self):
        with TestClient(api.app) as cliente:
            sessao = cliente.post("/sessoes", json={"apartamento": "101"})
            self.assertEqual(sessao.status_code, 201)
            caminho = f"/sessoes/{sessao.json()['session_id']}"
            inicial = cliente.get("/apartamentos/101/reservas").json()
            self.enviar(cliente, caminho, CONSULTAR_RESERVAS)
            self.enviar(cliente, caminho, CANCELAR_QUADRA)
            self.enviar(cliente, caminho, CONSULTAR_RESERVAS)
            self.enviar(cliente, caminho, RESERVAR_QUADRA)
            anterior = cliente.get(f"{caminho}/eventos").json()
            ativa, = cliente.get("/apartamentos/101/reservas").json()

        with TestClient(api.app) as cliente:
            self.assertEqual(cliente.get(f"{caminho}/eventos").json(), anterior)
            resposta = self.enviar(cliente, caminho, CONSULTAR_RESERVAS)
            self.assertIn(ativa["codigo"], resposta.json()["resposta"])
            self.assertIn("Apartamento 101", resposta.json()["resposta"])
            eventos = cliente.get(f"{caminho}/eventos").json()
            self.assertGreater(len(eventos), len(anterior))
            consultas = [
                retorno["response"]["reservas"]
                for evento in eventos
                for parte in (evento.get("content") or {}).get("parts", [])
                if (retorno := parte.get("functionResponse")) and retorno["name"] == "consultar_reservas"
            ]
            self.assertEqual(consultas, [inicial, [], [ativa]])
            self.assertNotIn("RSV-4821", resposta.text)
            self.assertNotIn("RSV-4821", str(eventos))

    def test_consulta_explicita_de_outro_apartamento_nao_exibe_reservas_nem_visitas(self):
        with TestClient(api.app) as cliente:
            sessao = cliente.post("/sessoes", json={"apartamento": "101"})
            caminho = f"/sessoes/{sessao.json()['session_id']}"
            resposta = self.enviar(cliente, caminho, CONSULTAR_OUTRO)
            eventos = cliente.get(f"{caminho}/eventos").text

        for dado in ("RSV-1377", "RSV-4821", "Marina Duarte"):
            self.assertNotIn(dado, resposta.text)
            self.assertNotIn(dado, eventos)
