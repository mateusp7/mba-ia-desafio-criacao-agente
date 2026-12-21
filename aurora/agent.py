"""Ponto de entrada local para o ADK Web."""

import os

from dotenv import load_dotenv
from google.adk.agents.callback_context import CallbackContext

from aurora.agentes import criar_agente
from aurora.reservas import RAIZ, inicializar_reservas
from aurora.visitantes import inicializar_visitantes


def preparar_sessao_de_teste(callback_context: CallbackContext) -> None:
    if callback_context.state.get("apartamento") is None:
        callback_context.state["apartamento"] = "101"


load_dotenv(RAIZ / ".env")
inicializar_reservas()
inicializar_visitantes()
root_agent = criar_agente(os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite")
root_agent.before_agent_callback = preparar_sessao_de_teste
