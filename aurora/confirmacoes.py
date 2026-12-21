from google.adk.sessions import Session
from google.genai import types

CONFIRMACAO_ADK = "adk_request_confirmation"


def listar_confirmacoes_pendentes(sessao: Session) -> list[dict]:
    pendentes = {}
    for evento in sessao.events:
        for chamada in evento.get_function_calls():
            if chamada.name != CONFIRMACAO_ADK or not chamada.id:
                continue
            argumentos = chamada.args or {}
            pendentes[chamada.id] = {
                "id": chamada.id,
                "acao": argumentos["originalFunctionCall"]["name"],
                "detalhes": argumentos["toolConfirmation"]["payload"],
            }
        for resposta in evento.get_function_responses():
            if resposta.name == CONFIRMACAO_ADK:
                pendentes.pop(resposta.id, None)
    return list(pendentes.values())


def criar_resposta_de_confirmacao(id_confirmacao: str, confirmado: bool) -> types.Content:
    return types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=id_confirmacao,
                    name=CONFIRMACAO_ADK,
                    response={"confirmed": confirmado},
                ),
            ),
        ],
    )
