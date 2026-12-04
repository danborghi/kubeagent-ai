# Como verificar o KubeAgent

Execute os comandos na raiz após `uv sync --locked`.

| Verificação | Comando | O que observar |
|---|---|---|
| Suíte determinística | `uv run --locked pytest -q` | Políticas, contratos e regressões. O único smoke externo exige opt-in. |
| Avaliador | `uv run --locked pytest -q tests/evaluations` | Cobertura das 16 variantes, atribuição das citações, remoção da evidência decisiva e instrução hostil. |
| Estilo | `uv run --locked ruff check src tests` e `uv run --locked ruff format --check src tests` | Lint e formatação. |

**Diferença entre teste e medição.** Um teste de regressão verifica, por exemplo, que uma citação atribuída ao pod errado reprova. O experimento mede quantos diagnósticos realmente são aceitos. A suíte pode passar mesmo quando a acurácia do modelo é baixa.

Para inspecionar um caso diretamente no PowerShell, troque o ID no exemplo. A opção `--json` inclui as evidências observadas e os resultados das chamadas. A interface lista os cenários disponíveis em `--help`.

```powershell
.\.venv\Scripts\python.exe -m kubeagent.cli "Por que o pod checkout não sobe?" --cenario d04 --json
```

O arquivo opcional `transport.json` da fixture descreve uma resposta da leitura do pod. Ela passa pelo mesmo orçamento e middleware que a leitura bem-sucedida. Assim os casos 403, 404 e timeout chegam ao agente como erros da ferramenta. Somente o avaliador lê o gabarito.
