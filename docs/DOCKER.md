# Fase 6 · A mesma investigação em Linux

O teste desta fase mantém a pergunta, o modelo simulado e os dados iguais. O que muda é onde a CLI executa. Nos dois ambientes, as ferramentas passam pelo mesmo middleware.

## Construir e executar

Abra o Docker Desktop em modo de containers Linux. No PowerShell, dentro do repositório, confira se o Engine responde com `linux`.

```powershell
docker info --format '{{.OSType}}'
docker build -t kubeagent-ai:fase6 .
docker run --rm kubeagent-ai:fase6 --help
```

O primeiro build precisa de internet para baixar as imagens e os pacotes. Depois, cada investigação abaixo usa apenas a imagem local, o modelo simulado e os arquivos fictícios incluídos.

```powershell
$pergunta = 'Por que o pod checkout não sobe?'
docker run --rm --pull=never --network none --read-only --tmpfs /tmp kubeagent-ai:fase6 $pergunta --cenario a01 --trace
docker run --rm --pull=never --network none --read-only --tmpfs /tmp kubeagent-ai:fase6 $pergunta --cenario b02 --trace
```

| Caso | Caminho esperado | Evidência esperada |
|---|---|---|
| `a01` | `consultar_pod` → `ler_eventos` | O registro responde `manifest unknown` para a imagem solicitada. |
| `b02` | `consultar_pod` → `ler_logs` com `previous=True` | A execução anterior registra `Startup failed: required APP_MODE missing`. |

## Como a imagem é construída

O [Dockerfile](../Dockerfile) usa a mesma base Python 3.14.10 nos estágios de build e execução. O digest fixa o conteúdo da imagem base e o da ferramenta uv. O uv verifica o lock, instala as dependências de runtime em `/opt/venv` e empacota o projeto em modo não editável. Como a instalação das dependências antecede a cópia de `src/`, editar o agente permite reutilizar essa camada.

O estágio final recebe o ambiente Python instalado e os seis JSONs públicos de `a01` e `b02`. O [filtro do contexto](../.dockerignore) só admite os arquivos de build, os módulos Python do agente e esses seis JSONs. Assim, o Docker pode construir o projeto mesmo quando o checkout local contém um `.env`, uma `.venv` ou os gabaritos de avaliação. A CLI usa UID e GID 10001 e pode gravar arquivos temporários em `/tmp` quando o sistema de arquivos está em modo somente leitura.

## Conferir o aceite

Com o ambiente Python local sincronizado e a imagem construída, execute o teste dedicado e inspecione o histórico das camadas.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -s tests/docker_smoke.py
docker image history --no-trunc kubeagent-ai:fase6
```

O teste imprime o tamanho em MiB informado pelo Engine. Ele verifica a versão do Python, o UID e o GID efetivos e a lista de arquivos em `/app`. Para cada cenário, compara alvo, causa, citações, evidências, ferramentas e contagem de leituras com a CLI local. Cada investigação gera seus próprios horários e identificador. Revise também as instruções de cada camada para conferir quais diretórios foram copiados.

**Exercício.** Imagine um Dockerfile que copie `.env` e apague o arquivo em um `RUN` posterior. Em qual camada o conteúdo ainda pode ser recuperado? Compare com o que acontece quando `.dockerignore` impede que o arquivo entre no contexto. Para um teste futuro com modelo hospedado, a chave pode ser fornecida na execução via `-e ANTHROPIC_API_KEY` a partir do ambiente do operador.

Mais detalhes no [guia do Docker Desktop para Windows](https://docs.docker.com/desktop/setup/install/windows-install/), na [documentação do contexto de build](https://docs.docker.com/build/concepts/context/) e no [guia de Docker do uv](https://docs.astral.sh/uv/guides/integration/docker/).
