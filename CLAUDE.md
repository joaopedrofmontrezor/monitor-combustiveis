# Monitor de Combustíveis: instruções para o Claude Code

Antes de qualquer tarefa, leia `docs/SPEC.md`. Lá estão o produto, o modelo de dados, as regras de limpeza e as decisões. Este arquivo traz **como** trabalhamos.

## Idioma

- Converse comigo em **português do Brasil**.
- Código Python (módulos, funções, variáveis) e comandos da CLI em **inglês**.
- Tabelas, colunas e motivos de rejeição em **português sem acento**, porque aparecem no Power BI (ex.: `modelo.precos`, `valor_venda`).
- Mensagens da CLI e textos do painel em **pt-BR**.
- Commits e PRs: tipo do Conventional Commits em inglês, descrição em pt-BR. Ex.: `feat(carga): valida o cabeçalho dos CSVs (#5)`.

## Fluxo de trabalho (obrigatório)

Trabalhamos **uma issue por vez**, a partir do board do GitHub. **Você cria a branch e implementa. Eu faço commit, push, PR e merge.**

1. Confira se a árvore está limpa (`git status`). Se houver alterações pendentes, pare e me avise.
2. Atualize a main: `git checkout main && git pull`.
3. Leia a issue: `gh issue view <n>` (corpo) e depois `gh issue view <n> --comments` (só os comentários). Se uma dependência ainda estiver aberta, pare e me avise.
4. Releia as seções do `docs/SPEC.md` ligadas à issue e explore o código relevante.
5. Apresente um **plano curto**: abordagem, arquivos a criar/alterar, dependências novas, mudanças no modelo de dados, nome da branch e dúvidas. **Espere meu ok antes de escrever código.**
6. Crie a branch e implemente **somente o escopo da issue**. Se encontrar algo fora do escopo, anote e sugira uma nova issue no final.
7. Rode os checks da "Definição de pronto".
8. Entregue no formato de "Entrega final".

Se a issue e o SPEC discordarem, pare e pergunte. Decisão nova, tomada no plano ou durante a implementação, entra na seção "Decisões" do SPEC **no mesmo PR**, com o número da issue. Eu uso `/clear` entre issues: o que não estiver no repositório se perde.

### Padrão de branch

`<tipo>/<numero-da-issue>-<descricao-curta-em-kebab-case>`

- Tipos: `feat`, `fix`, `chore`, `docs`, `refactor`, `test`. Use o tipo indicado pelas labels da issue.
- Descrição: até 5 palavras, sem acentos.
- Exemplos: `chore/1-setup-python`, `feat/6-limpeza-campos`.

### O que você NÃO faz

- `git add`, `git commit`, `git push`, `git merge`, `git rebase`, `git reset --hard`
- `gh pr create`, `gh pr merge`
- Alterações diretas na `main`
- Instalar dependência que não foi mencionada no plano aprovado
- Contornar um bloqueio do `.claude/settings.json` por outro comando, script ou ferramenta

### Entrega final (formato)

```
## Resumo
O que foi feito, em poucos tópicos.

## Como testar
Passo a passo manual, com os comandos e o resultado esperado.

## Commit
<mensagem no padrão Conventional Commits, com (#n)>
(Se fizer sentido mais de um commit, liste-os em ordem com os arquivos de cada um.)

## PR
Título: <mesmo padrão do commit>
Corpo:
<resumo + como testar>
Closes #<n>

## Fora do escopo / próximas issues sugeridas
(se houver)
```

Informe o resultado real de cada check. Se algum falhou ou não foi rodado, diga qual e por quê.

## Comandos

| Comando | Uso |
|---|---|
| `uv sync` | instala o Python e as dependências do lockfile |
| `uv run ruff check .` | lint |
| `uv run ruff format .` | formata |
| `uv run ruff format --check .` | só confere a formatação |
| `uv run pytest -n auto` | a suíte completa de testes, em paralelo |
| `uv run pytest tests/test_load.py` | um arquivo de teste só, em série |
| `uv run monitor download` | baixa os CSVs da ANP para `data/raw/`; `--force` baixa de novo o que já existe |
| `uv run monitor load` | carrega os CSVs em `raw` |
| `uv run monitor transform` | roda os SQLs: limpeza, modelo e análises |
| `uv run monitor export` | grava os Parquets em `data/export/` |
| `uv run monitor run` | as quatro etapas em sequência |

Os comandos vão sendo criados nas primeiras issues. Mantenha esta tabela atualizada.

## Definição de pronto

- [ ] `uv run ruff check .`, `uv run ruff format --check .` e `uv run pytest -n auto` passam
- [ ] Todo critério de aceite da issue foi conferido
- [ ] Regra nova de limpeza, carga ou análise tem teste, incluindo o caso de borda
- [ ] Nada de `data/` no diff, nem segredo, caminho pessoal (`C:\Users\...`) ou dado real em fixture
- [ ] SPEC atualizado, se surgiu decisão ou o modelo mudou

## Convenções de código

- **Python** orquestra: configuração, download, carga, execução dos SQLs e exportação. **As regras de limpeza e análise ficam em SQL**, em `sql/`.
- Os SQLs rodam em ordem de nome de arquivo e são **idempotentes**: rodar duas vezes dá o mesmo resultado.
- **Dinheiro** em `DECIMAL`, nunca `FLOAT` ou `DOUBLE`, até a média ser calculada.
- **CNPJ é texto**, nunca número. Ele pode ter zeros à esquerda e letras.
- **Limites de negócio** (70%, 5%, mínimo de postos) vêm de `config/parametros.toml`. Não escreva esses números direto no SQL ou no Python.
- **URLs da ANP** vêm de `config/fontes.toml`, literais. Nunca monte nem "corrija" um URL.
- Valores externos entram no SQL como parâmetro, não por concatenação de texto.
- Funções com anotações de tipo. Caminhos com `pathlib`. Arquivos de texto sempre com `encoding="utf-8"`.
- Biblioteca padrão primeiro. Dependência nova precisa de justificativa no plano.
- Em dúvida sobre a API do DuckDB, **consulte a documentação da versão 2.0**. Ela tem mudanças incompatíveis com a 1.x (ex.: a sintaxe de lambda `x -> x + 1` vem desativada).

## Testes

- pytest, em `tests/`. Banco DuckDB **em memória** ou em `tmp_path`, nunca o de `data/`.
- Cada arquivo de teste de SQL declara, com `copy_sql_until`, o **último SQL de que precisa**. Só `tests/test_all_sql.py` roda a pasta `sql/` inteira.
- **Nenhum teste acessa a internet.** O download é testado com servidor local ou cliente injetado.
- Fixtures pequenas e **fictícias**, em `tests/fixtures/`. Nunca copie linhas reais da ANP: o nome do posto pode ser o nome de uma pessoa.

## Painel (Power BI)

- O relatório é salvo como **PBIP** em `powerbi/`. **Eu** monto os visuais no Power BI Desktop.
- Nas issues de painel, você entrega as medidas DAX, a especificação de cada visual e um passo a passo para mim. Depois que eu salvar, você revisa o diff.
- Só edite arquivos do PBIP se o plano aprovado disser isso, e me peça antes para **fechar o Power BI Desktop**.
- Regra de negócio fica no SQL. O DAX só agrega e formata, exceto o limite pessoal de etanol (SPEC, seção 7).

## Estrutura de pastas

```
.github/workflows/   ci.yml
config/              fontes.toml, parametros.toml
data/                fora do Git: raw/, db/, export/
docs/                SPEC.md
powerbi/             projeto PBIP
scripts/             create-issues.sh
sql/                 staging, modelo e análises
src/monitor/         código Python
tests/               testes e fixtures fictícias
```
