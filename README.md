# KubeAgent AI

**Por que o pod `checkout` não sobe?** Estou construindo um agente de diagnóstico para Kubernetes que consiga responder a essa pergunta, mostrar a evidência que sustenta sua conclusão e reconhecer quando faltam dados.

Venho de TypeScript e NestJS e estou usando este projeto para estudar **Python, agentes de IA e a API funcional do LangGraph**. Quero entender o ciclo por dentro: como um modelo escolhe uma ferramenta, como o código decide se a chamada pode ser executada e como o resultado muda a próxima decisão.

## O que já funciona

A **Fase 1** roda localmente com duas fotografias fictícias do mesmo pod. Quem executa o exemplo escolhe a ferramenta. Um dispatcher em Python valida os argumentos, confere o alvo, registra cada tentativa e aplica um limite por investigação. Para experimentar, basta um ambiente Python com as dependências do projeto.

| Mesma pergunta, dois incidentes | O que aparece no pod | Onde encontrar a evidência |
|---|---|---|
| [Cenário A](fixtures/incidents/a01) | O container aguarda em `ImagePullBackOff`. | `ler_eventos` encontra `manifest unknown` para a imagem solicitada. A consulta filtra pelo UID porque há um evento antigo de outro pod também chamado `checkout`. |
| [Cenário B](fixtures/incidents/b02) | A fase do pod é `Running`, mas o container reinicia em `CrashLoopBackOff`. | `ler_logs(previous=True)` recupera a mensagem de inicialização que identifica a variável `APP_MODE` ausente. |

## Percurso de estudo

| Etapa | Pergunta que quero responder | Estado |
|---|---|---|
| Python e ferramentas | Como validar dados com Pydantic, trocar a fonte por meio de um `Protocol` e testar o middleware? | Implementada, com testes offline |
| Integração com LLM | Como expor as três ferramentas, correlacionar a resposta e validar citações? | Fase 2 com demonstração offline e adaptador Anthropic |
| Ciclo com LangGraph | Como permitir novas consultas e governar as condições de parada em Python? | Fase 3 com CLI e duas investigações simuladas |
| Middleware e falhas | Como repetir uma leitura transitória, reutilizar dados e auditar cada tentativa? | Fase 4 com relógio e transporte simulados |
| Avaliação do agente | Como medir se o diagnóstico tem evidência e se o agente sabe quando parar? | Fase 5 com 9 cenários, 16 variantes e linha de base offline |
| Docker | A CLI chega ao mesmo diagnóstico em Linux, como usuário sem privilégios e sem rede? | Fase 6 com Dockerfile e teste de equivalência. Execução no Engine pendente |
| Kubernetes | Como executar essa investigação em um Job, usando a API real com permissões de leitura no namespace do laboratório? | Planejada |

O [planejamento técnico](docs/PLANEJAMENTO.md) detalha a arquitetura, os cenários e os critérios de aceite de cada fase. Consulte o [guia de testes](docs/TESTING.md) e a [avaliação da Fase 5](docs/EVALUATION.md) para reproduzir as medições.

### Reproduzir no PowerShell

Com [uv](https://docs.astral.sh/uv/getting-started/installation/) disponível no PATH (versão usada: 0.13.12):

```powershell
git clone https://github.com/danborghi/kubeagent-ai.git
cd kubeagent-ai
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check src tests
uv run --locked ruff format --check src tests
```

O arquivo `.python-version` seleciona Python 3.14.10. A pasta `.venv` isola as dependências do projeto e `uv.lock` registra a resolução usada para reproduzir o ambiente. Os testes desta fase dispensam chave de LLM, Docker e cluster Kubernetes.

### Fase 6 · Rodar o agente em Docker

Na raiz do repositório, com o Docker Desktop em modo Linux, construa a imagem e investigue o cenário de reinicialização do container.

```powershell
docker build -t kubeagent-ai:fase6 .
docker run --rm --network none --read-only --tmpfs /tmp kubeagent-ai:fase6 "Por que o pod checkout não sobe?" --cenario b02
```

Procure a mensagem `Startup failed: required APP_MODE missing` citada pelo agente. Troque `b02` por `a01` para observar a leitura dos eventos. O [guia de Docker](docs/DOCKER.md) mostra como medir a imagem e comparar as duas investigações com a CLI local.

### Fase 4 · Ler o trace de uma investigação

Na raiz do projeto, este comando mostra o diagnóstico no terminal e emite um registro JSON por chamada de ferramenta em stderr:

```powershell
.\.venv\Scripts\python.exe -m kubeagent.cli "Por que o pod checkout não sobe?" --cenario b02 --trace
```

Observe `source_reads`. Nesse cenário, `consultar_pod` faz uma leitura da fonte e `ler_logs` faz duas: a primeira confirma o pod e seleciona o container, a segunda obtém os logs. Os JSONs são carregados na preparação do laboratório. Esses contadores medem **operações de transporte simuladas** sobre a fotografia em memória. O provider real poderá usar a mesma função `reader.fetch` para cada requisição, incluindo páginas e verificações de identidade.

O [middleware](src/kubeagent/middleware.py) reserva uma tentativa lógica, valida ferramenta, argumentos e alvo antes de procurar a observação no cache da investigação. Um pedido idêntico reutiliza o sucesso anterior e conserva o horário original. Erros não entram no cache. Esse reaproveitamento vale para a fotografia em investigação. Uma leitura nova que revele outro UID invalida o cache e encerra as consultas.

Para reproduzir uma falha transitória e uma recusa, execute o teste de trace:

```powershell
.\.venv\Scripts\python.exe -m pytest -q "tests/unit/test_middleware_policy.py::test_retry_cache_and_denial_produce_distinct_traces[503]" --log-cli-level=INFO
```

| Pedido | Resultado no trace | Leituras da fonte | Retries |
|---|---|---:|---:|
| c1 · consulta inicial | `ok` após 503 e nova tentativa | 2 | 1 |
| c2 · mesmos argumentos | `ok`, com `cached=true` | 0 | 0 |
| c3 · outro namespace | `target_denied` | 0 | 0 |

**Exercício.** Antes de executar, troque mentalmente o 503 por 403. Quantas vezes o transporte deveria ser chamado? Confira a resposta em `test_bounded_failures`. O relógio simulado avança dois segundos no teste de 503, sem espera real.

A [política](src/kubeagent/config.py) permite até 12 leituras por investigação. Cada ferramenta pode repetir uma leitura uma vez em 429 ou 503, se o orçamento e o prazo comportarem o `Retry-After`. O transporte recebe o menor entre 10 s e o tempo restante. O middleware descarta respostas tardias. O cancelamento efetivo de uma operação bloqueante depende de o cliente de transporte aplicar o timeout recebido.

O trace inclui IDs, duração, código de resultado e bytes da observação entregue. Logs e eventos passam por redação de padrões conhecidos antes do modelo e do relatório. Os limites são 8 KiB por observação serializada e 16 KiB de observações entregues durante a investigação, inclusive reenvios do cache. Os limites dizem respeito às observações, não à contagem de tokens das mensagens. Cortes aparecem em `truncation` ou `partial`. Credenciais sem rótulo ou em formatos desconhecidos podem escapar do filtro: use dados fictícios.

### Fase 3 · Comparar duas investigações

Na raiz, após sincronizar o ambiente, mantenha a pergunta idêntica e troque apenas a fonte de dados:

```powershell
$pergunta = 'Por que o pod checkout não sobe?'
.\.venv\Scripts\python.exe -m kubeagent.cli $pergunta --cenario a01
.\.venv\Scripts\python.exe -m kubeagent.cli $pergunta --cenario b02
```

Acrescente `--json` para ver os IDs de evidência, argumentos aceitos, UID do pod, horários, número de chamadas ao modelo e motivo de parada. A CLI usa o modelo didático por padrão. Ele simula decisões para esses dois incidentes a partir do histórico recebido. O teste offline verifica a orquestração. Para experimentar decisões de um LLM, use `--modelo anthropic` com a variável `ANTHROPIC_API_KEY` configurada e dados fictícios. Essa opção pode gerar cobrança.

O [laço de investigação](src/kubeagent/agent/loop.py) usa `@entrypoint` para iniciar uma execução e `@task` para consultar o modelo e executar leituras pelo dispatcher. O laço recebe a proposta do modelo, devolve a observação em uma `ToolMessage` correlacionada e volta a perguntar. O caminho escolhido fica visível no relatório. A aplicação reserva a última chamada de modelo para a síntese, bloqueia novas leituras ao atingir o orçamento e preserva os dados coletados em caso de erro. O prazo é verificado entre operações síncronas. Uma chamada já iniciada pode terminar depois dele.

**Exercício.** Nos dois relatórios JSON, localize `E1`. Qual dado sobre a execução anterior do container ajuda a entender a diferença entre as consultas seguintes? Depois confira se o trecho citado em `E2` sustenta o diagnóstico.

### Fase 2 · Executar uma rodada com modelo

Na raiz, com o ambiente sincronizado, execute no PowerShell:

```powershell
.\.venv\Scripts\python.exe -m kubeagent.llm.demo
```

O modelo simulado tem um roteiro fixo para a pergunta sobre os logs anteriores do pod `checkout`. Observe a ferramenta escolhida, o `tool_call_id` que liga a resposta à proposta e a referência `E1` usada na síntese. O log da fixture deve conter `Startup failed: required APP_MODE missing`.

O [adaptador hospedado](src/kubeagent/llm/hosted.py) usa três chamadas ao mesmo modelo: extração do alvo com JSON Schema, decisão com o catálogo de ferramentas e síntese com JSON Schema. Mesmo quando o LLM propõe uma ferramenta, o dispatcher é quem confere o alvo e executa a leitura. O [teste de integração](tests/integration/test_llm_turn.py) inspeciona o corpo das três requisições com transporte HTTP simulado.

Para experimentar a API Anthropic, configure `ANTHROPIC_API_KEY` no ambiente do processo e execute `.\.venv\Scripts\python.exe -m kubeagent.llm.demo --modelo anthropic`. Essa opção usa a fixture pública `b02` e pode gerar cobrança. O arquivo `.env.example` documenta o nome da variável. Para habilitar também o teste real, defina `KUBEAGENT_LIVE=1` no ambiente antes de rodar pytest.

**Exercício.** No teste `test_plausible_schema_with_unsupported_citation_fails`, mantenha a referência `E1` e troque o trecho citado por `OOMKilled`. O JSON continua bem formado. Identifique qual verificação o rejeita. Depois considere uma descrição errada acompanhada de um trecho verdadeiro: a verificação literal ainda passa, e a interpretação exige avaliação semântica.

### Fase 1 · Fazer uma leitura manual

Abra o interpretador com `.\.venv\Scripts\python.exe` e execute a partir da raiz:

```python
from pathlib import Path
from kubeagent.middleware import ToolDispatcher
from kubeagent.providers.mock import MockKubernetesProvider
from kubeagent.schemas import PodInput

alvo = PodInput(pod_name="checkout", namespace="kubeagent-lab")
fonte = MockKubernetesProvider(Path("fixtures/incidents/b02"))
investigacao = ToolDispatcher(fonte, alvo)
resultado = investigacao.dispatch("ler_logs", alvo.model_dump() | {"previous": True})
print(resultado.model_dump_json(indent=2))
print(investigacao.records)
```

O último registro dessa execução anterior deve conter `Startup failed: required APP_MODE missing`. Para observar a outra falha, crie um novo dispatcher com o diretório `a01` e consulte `ler_eventos`. A mensagem `manifest unknown` pertence ao UID atual. Há um evento de outro pod com o mesmo nome para testar a associação correta.

### Roteiro de leitura

1. Em `src/kubeagent/schemas.py`, compare `PodInput` e `PodSnapshot`. O primeiro valida argumentos. O segundo representa a projeção tipada dos campos que usamos na fotografia do pod. Compare a phase do pod com o estado de cada container em `fixtures/incidents/b02/pod.json`.
2. Em `src/kubeagent/providers/__init__.py`, leia `KubernetesProvider` como uma interface estrutural TypeScript. Um objeto satisfaz esse contrato ao oferecer os métodos esperados. O mock carrega projeções normalizadas de dados fictícios, filtra eventos por identidade e diferencia gravação vazia de gravação ausente. O caminho da fixture é escolhido por quem monta o laboratório.
3. Em `src/kubeagent/tools.py`, observe a injeção por parâmetro. Cada ferramenta recebe um provider e argumentos tipados. A ferramenta não precisa descobrir de qual arquivo veio o dado.
4. Em `src/kubeagent/middleware.py`, acompanhe uma chamada do catálogo até o provider. O dispatcher atua como um interceptor NestJS. Cada investigação tem seu próprio orçamento. Ele reserva a tentativa antes da execução e registra inclusive as recusas, sem copiar argumentos ou conteúdo dos logs para a auditoria.
5. Em `tests/unit/test_read_tools.py`, encontre o teste da sexta proposta. O contador do objeto espião mede as leituras que chegaram ao provider. O trace registra também a proposta recusada. Esse teste verifica o efeito da política.

### Exercício de compreensão

Antes de executar, preveja os valores de `available` e `entries` de `ler_logs` para a execução atual do container nos casos `a01` e `b02`. Faça as duas leituras e explique por que listas vazias iguais podem representar observações diferentes. Depois experimente `previous=True` em `b02`. Qual trecho permite explicar o encerramento?
