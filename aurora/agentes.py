from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import BaseTool, FunctionTool, ToolContext
from google.genai import types

from aurora.regulamento import INDICE_REGULAMENTO, consultar_regulamento
from aurora.reservas import cancelar_reserva, consultar_reservas, reservar_area
from aurora.visitantes import autorizar_visitante, consultar_visitantes

RESULTADO_REGULAMENTO = "temp:resultado_regulamento"


def limitar_chamadas_de_regulamento(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> LlmResponse | None:
    """Executa apenas uma consulta de regulamento por resposta do modelo."""
    if llm_response.content:
        for parte in llm_response.content.parts or []:
            if parte.function_call and parte.function_call.name in {
                "especialista_regulamento", "consultar_regulamento"
            }:
                return llm_response.model_copy(update={
                    "content": llm_response.content.model_copy(update={"parts": [parte]})
                })
    return None


def encerrar_consulta(
    tool: BaseTool, args: dict, tool_context: ToolContext, tool_response: dict
) -> None:
    # O agente principal lê o resultado nesta mesma execução.
    tool_context.state[RESULTADO_REGULAMENTO] = tool_response
    tool_context.actions.skip_summarization = True


def responder_consulta(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> LlmResponse | None:
    ultima_mensagem = llm_request.contents[-1] if llm_request.contents else None
    if not ultima_mensagem or not any(
        parte.function_response and parte.function_response.name == "especialista_regulamento"
        for parte in ultima_mensagem.parts or []
    ):
        return None

    resultado = callback_context.state.get(RESULTADO_REGULAMENTO)
    texto = "Não encontrei um trecho do regulamento que responda à sua pergunta."
    if resultado and resultado["status"] == "encontrado":
        texto = f"**{resultado['artigo']} · {resultado['capitulo']}**\n\n{resultado['trecho']}"
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=texto)]))


def criar_agente(modelo: str) -> Agent:
    reservas = Agent(
        name="especialista_reservas",
        model=modelo,
        description="Cria, cancela e consulta reservas de áreas comuns.",
        instruction=(
            "Para reservar, chame reservar_area com o ID da área e a data AAAA-MM-DD. "
            "Para cancelar, chame cancelar_reserva com o ID da área e a data AAAA-MM-DD. "
            "Use quadra para a quadra poliesportiva, salao-de-festas para o salão "
            "de festas e churrasqueira para a churrasqueira. "
            "Se faltar a área ou a data no pedido de reserva ou cancelamento, pergunte ao morador. "
            "Para listar reservas ativas, chame consultar_reservas sem pedir área ou data. "
            "Mostre a área, a data e o código de cada reserva retornada. "
            "Se a lista estiver vazia, informe que o apartamento não tem reservas ativas. "
            "A consulta é limitada ao apartamento da sessão, mesmo se a conversa mencionar outro. "
            "Relate o resultado da ferramenta em português. Só confirme uma reserva "
            "se o status for reservada. Para data_ocupada, informe que a data está "
            "ocupada. Para confirmacao_negada, informe "
            "que a reserva não foi criada. Só informe que cancelou se o status for cancelada. "
            "Para reserva_nao_encontrada, informe que não há reserva ativa do apartamento "
            "da sessão para a área e a data. A ferramenta obtém o apartamento da sessão. "
            "Quando o morador fizer uma pergunta "
            "sobre regras do condomínio, transfira para assistente_aurora. "
            "Para pedidos sobre visitantes, transfira para especialista_visitantes."
        ),
        tools=[
            FunctionTool(reservar_area),
            FunctionTool(cancelar_reserva),
            FunctionTool(consultar_reservas),
        ],
    )

    visitantes = Agent(
        name="especialista_visitantes",
        model=modelo,
        mode="chat",
        description="Autoriza a entrada de visitantes e consulta as visitas autorizadas.",
        instruction=(
            "Converse em português e use o histórico da conversa para reunir "
            "o nome do visitante e a data da visita. Se faltar algum desses dados, "
            "pergunte apenas o que falta. Quando tiver ambos, chame autorizar_visitante "
            "com o nome e a data em AAAA-MM-DD, mesmo se o morador disser que já aprovou. "
            "Só informe que a entrada foi autorizada se a ferramenta retornar autorizada. "
            "Se retornar confirmacao_negada, informe que a autorização foi recusada. "
            "Para listar visitas autorizadas, chame consultar_visitantes. "
            "As ferramentas usam o apartamento da sessão, mesmo se a conversa mencionar outro. "
            "Para criar, cancelar ou listar reservas, transfira para especialista_reservas. "
            "Para perguntas sobre regras do condomínio, transfira para assistente_aurora."
        ),
        tools=[FunctionTool(autorizar_visitante), FunctionTool(consultar_visitantes)],
    )

    regulamento = Agent(
        name="especialista_regulamento",
        model=modelo,
        mode="single_turn",
        description="Consulta regras do regulamento interno do condomínio.",
        instruction=(
            "Escolha o capítulo pelo índice e chame consultar_regulamento com "
            "termos específicos. Para horários, considere termos como funciona, "
            "períodos e o dia da semana informado. Faça uma única chamada à "
            "ferramenta, que entrega o trecho ao agente principal.\n\n"
            f"Índice dos capítulos:\n{INDICE_REGULAMENTO}"
        ),
        tools=[FunctionTool(consultar_regulamento)],
        after_model_callback=limitar_chamadas_de_regulamento,
        after_tool_callback=encerrar_consulta,
    )

    return Agent(
        name="assistente_aurora",
        model=modelo,
        instruction=(
            "Você atende os moradores do Residencial Aurora em português. "
            "Transfira pedidos para criar, cancelar ou listar reservas para especialista_reservas. "
            "Transfira pedidos de autorização de entrada para especialista_visitantes, "
            "mesmo que o morador ainda não tenha informado o nome ou a data. "
            "Transfira também pedidos para listar visitas autorizadas. "
            "Para perguntas sobre regras do condomínio, chame a ferramenta "
            "especialista_regulamento com a pergunta e use o resultado para "
            "responder ao morador."
        ),
        sub_agents=[reservas, visitantes, regulamento],
        after_model_callback=limitar_chamadas_de_regulamento,
        before_model_callback=responder_consulta,
    )
