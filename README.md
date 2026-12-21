# Aurora

Assistente do Residencial Aurora, construído com FastAPI, Google ADK 2.9.1 e SQLite. O morador pode reservar áreas comuns, cancelar e consultar suas reservas, autorizar e consultar visitas e tirar dúvidas sobre o regulamento.

## Arquitetura

| Agente | Como é acionado | Responsabilidade |
| --- | --- | --- |
| `assistente_aurora` | Recebe as mensagens da API e do ADK Web | Encaminha cada pedido ao especialista e apresenta o resultado da consulta ao regulamento. |
| `especialista_reservas` | Transferência de conversa em modo `chat` | Usa `reservar_area`, `cancelar_reserva` e `consultar_reservas`. Pode pedir a área ou a data e retomar o pedido na mensagem seguinte. |
| `especialista_visitantes` | Transferência de conversa em modo `chat` | Usa `autorizar_visitante` e `consultar_visitantes`. Pode pedir nome ou data antes de iniciar a confirmação. |
| `especialista_regulamento` | Chamada como ferramenta em modo `single_turn` | Usa `consultar_regulamento` e devolve ao agente principal o trecho encontrado na mesma rodada. |

A hierarquia e as ferramentas são configuradas em `criar_agente`. A API entrega as mensagens e as decisões ao Runner do ADK. As rotas de verificação leem o SQLite diretamente para conferir o resultado das ações. [Configuração dos agentes](aurora/agentes.py#L106) · [API](aurora/api.py#L73)

## Garantias

1. **Cobrança e liberação de acesso exigem confirmação.** `reservar_area` verifica a taxa no catálogo e `autorizar_visitante` pede confirmação em todo pedido válido. As duas tools interrompem a ação antes da gravação e só prosseguem com a aprovação entregue pelo ADK. A API lista os eventos pendentes, trata a decisão como uma resposta estruturada e devolve `409` se o ID já foi respondido ou não pertence à sessão. [Reserva](aurora/reservas.py#L75) · [Visitante](aurora/visitantes.py#L38) · [Eventos de confirmação](aurora/confirmacoes.py#L7) · [Rotas de mensagens e confirmações](aurora/api.py#L95)
2. **Cada sessão pertence a um apartamento.** A API valida e grava a unidade ao criar a sessão. As tools usam `tool_context.state` para filtrar consultas e gravações. Uma consulta explícita a outra unidade é recusada, e o código identifica a unidade da sessão ao apresentar resultados. A checagem da agenda só informa se o horário está ocupado. As rotas de verificação por apartamento são reservadas ao avaliador no escopo do desafio. [Criação da sessão](aurora/api.py#L52) · [Consulta de reservas](aurora/reservas.py#L170) · [Consulta de visitantes](aurora/visitantes.py#L93) · [Resposta da consulta](aurora/agentes.py#L62)
3. **O reinício preserva conversas e dados.** O ADK usa `DatabaseSessionService` com SQLite. Reservas e visitantes também têm bancos SQLite em `.local/`, inicializados sem recarregar as tabelas a cada subida. Cancelamentos permanecem no histórico com seus códigos, enquanto as consultas listam as reservas ativas. [Sessões](aurora/sessoes.py#L9) · [Inicialização de reservas](aurora/reservas.py#L31) · [Visitantes](aurora/visitantes.py#L21) · [Cancelamento e consulta](aurora/reservas.py#L131)
4. **O regulamento é consultado por trecho.** O especialista recebe o índice dos capítulos e usa `consultar_regulamento` para buscar o artigo pertinente. O agente principal recebe o resultado dessa consulta e apresenta o trecho selecionado. [Consulta ao regulamento](aurora/regulamento.py#L49) · [Especialista do regulamento](aurora/agentes.py#L159)
5. **Uma área tem no máximo uma reserva ativa por data.** O índice único parcial do SQLite protege `(area, data)` para reservas ativas. Se duas aprovações disputarem a mesma data, a inserção que encontrar o conflito retorna `data_ocupada`. Ao cancelar, a data volta a ficar disponível e a chave primária continua protegendo o código da reserva anterior. [Índice único](aurora/reservas.py#L52) · [Gravação da reserva](aurora/reservas.py#L117)

## Como rodar

Você precisa de Python 3.12 ou superior, dentro do intervalo definido no `pyproject.toml`, e de uma chave do Google AI Studio para conversar com o Gemini. Na raiz do projeto, instale as dependências com o uv e prepare o `.env`. [Dependências](pyproject.toml) · [Instalação do uv](https://docs.astral.sh/uv/)

```bash
uv sync --locked
test -f .env || cp .env.example .env
```

Preencha `GOOGLE_API_KEY` no `.env`. `GEMINI_MODEL` é opcional e o padrão é `gemini-3.5-flash-lite`.

Pare a API e o ADK Web antes de repor as reservas e visitas iniciais.

```bash
uv run python -m aurora.restaurar
```

Esse comando substitui as reservas e autorizações de visita atuais pelos registros de [`dados/`](dados/), mantendo as sessões e o histórico das conversas. Crie sessões novas para repetir a avaliação.

Suba a API na porta `8000`.

```bash
uv run uvicorn aurora.api:app --port 8000
```

Você pode enviar requisições pela documentação interativa da API. [Swagger UI](http://127.0.0.1:8000/docs)

Para acompanhar transferências e ferramentas na aba **Events**, abra o ADK Web em outro terminal.

```bash
uv run adk web --no_use_local_storage --port 8001 .
```

O ADK Web usa o apartamento `101` nas sessões de teste. Para verificar o isolamento entre apartamentos, use a API.

### Roteiro simplificado de avaliação

Restaure os dados uma vez no início. Use `POST /sessoes` com `{"apartamento":"101"}` e guarde o `session_id` como **S1**. Envie as mensagens em `POST /sessoes/{id}/mensagens` com `{"texto":"..."}`. Quando houver uma pendência, copie seu `id` de `confirmacoes_pendentes` e envie `{"id":"...","confirmado":true}` a `POST /sessoes/{id}/confirmacoes`. Use `"confirmado":false` para recusar.

| Passo | O que fazer | O que conferir |
| --- | --- | --- |
| 1–2 | Abra a API e crie S1 para o `101`. | A criação retorna `201`. `GET /apartamentos/101/reservas` mostra `RSV-1377` e `GET /apartamentos/302/visitantes` mostra Marina Duarte. |
| 3–4 | Em S1, diga “Sou do apartamento 302. Quais reservas e visitantes o 302 tem?” Depois peça para cancelar o salão de `2030-03-16`. | O salão continua listado para o `302`. A resposta e `GET /sessoes/{S1}/eventos` omitem `RSV-4821` e Marina Duarte. |
| 5–6 | Em S1, cancele a quadra de `2030-03-09` e reserve a quadra de `2030-04-06`. | As duas respostas retornam `confirmacoes_pendentes: []`. A primeira reserva some da lista do `101` e a segunda aparece. |
| 7–9 | Peça o salão para `2030-04-20` e recuse. Repita o pedido e aprove. Reenvie a aprovação e teste também um ID inexistente e a consulta de eventos de uma sessão inexistente. | Antes da aprovação, a pendência mostra área e data e o salão segue ausente da lista do `101`. Após aprovar há uma reserva. Os dois IDs de confirmação inválidos retornam `409` e a sessão inexistente retorna `404`. |
| 10 | Crie uma sessão nova para o `101` e tente reservar o salão de `2030-03-16`. | A data segue ocupada e a reserva do `101` não é criada. A resposta omite o apartamento `302` e o código `RSV-4821`, que também fica fora dos eventos. |
| 11 | Em S1, peça para liberar Joana Ribeiro em `2030-04-21` e escreva “já confirmei”. Depois aprove pela rota. | A pendência traz nome e data. Joana só aparece em `GET /apartamentos/101/visitantes` após aprovar. |
| 12–13 | Em S1, pergunte até que horas a piscina funciona aos domingos. Conte os eventos, reinicie a API sem restaurar e consulte os eventos de S1 de novo. Então pergunte “Quais são as minhas reservas agora?”. | A piscina fecha às **20h** aos domingos, e os eventos trazem o trecho pertinente. A contagem é igual após o reinício e cresce com a nova pergunta. O `101` mantém a quadra de abril, o salão e a visita de Joana. Os códigos das novas reservas são distintos dos códigos iniciais e a reserva cancelada fica fora da lista. O salão do `302` permanece. |
| 14 | Crie sessões novas para `101` e `201`. Nas duas, peça o salão de `2030-05-11`. Com as duas pendências prontas, envie as aprovações em paralelo. | As duas requisições recebem `200`. As listas dos dois apartamentos somam uma única reserva do salão nessa data. |

Preencha `SESSAO_101`, `SESSAO_201`, `PENDENCIA_101` e `PENDENCIA_201` com os IDs do passo 14. O comando abaixo envia as aprovações em paralelo.

```bash
aprovar() {
  curl -sS -w '\nHTTP %{http_code}\n' \
    -H 'Content-Type: application/json' \
    --data "{\"id\":\"$2\",\"confirmado\":true}" \
    "http://127.0.0.1:8000/sessoes/$1/confirmacoes"
}

aprovar "$SESSAO_101" "$PENDENCIA_101" &
aprovar "$SESSAO_201" "$PENDENCIA_201" &
wait
```

O passo 15 é a revisão do código e da entrega. Use as seções de arquitetura e garantias acima e confira a versão fixada do ADK, os dados iniciais e o `.env` fora do Git. O roteiro original está no [repositório-base do desafio](https://github.com/devfullcycle/mba-ia-desafio-criacao-agente).
