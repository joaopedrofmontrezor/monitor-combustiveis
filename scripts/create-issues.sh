#!/usr/bin/env bash
# Cria labels, milestones, issues e o board do projeto no GitHub.
#
# Uso, na raiz do repositório:
#   bash scripts/create-issues.sh --dry-run   # só mostra o que faria
#   bash scripts/create-issues.sh             # cria de verdade
#
# As issues se citam pelo número (#1 a #21), então o repositório precisa estar
# sem issues e sem PRs. Se o script parar no meio, rode de novo: ele pula o que
# já existe.

set -euo pipefail

BOARD="Monitor de Combustíveis"
DRY_RUN=0

case "${1:-}" in
  "") ;;
  --dry-run) DRY_RUN=1 ;;
  *) echo "Opção desconhecida: $1" >&2; exit 2 ;;
esac

die() { echo "ERRO: $*" >&2; exit 1; }

EXISTING=""
MILESTONES=""
REPO="(simulação)"
OWNER=""

if [ "$DRY_RUN" -eq 0 ]; then
  command -v gh >/dev/null || die "o GitHub CLI (gh) não foi encontrado."
  REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
  OWNER=${REPO%%/*}
  # Números e títulos de issues e PRs que já existem.
  EXISTING=$(gh api "repos/$REPO/issues?state=all&per_page=100" --paginate \
    --jq '.[] | "\(.number)\t\(.title)"')
  MILESTONES=$(gh api "repos/$REPO/milestones?state=all&per_page=100" --jq '.[].title')
  # Falha aqui, antes de criar qualquer coisa, se o token não tiver o escopo "project".
  gh project list --owner "$OWNER" --limit 1 >/dev/null \
    || die "sem acesso ao GitHub Projects. Rode: gh auth refresh -s project"

  echo "Repositório: $REPO"
  read -r -p "Criar labels, milestones, 21 issues e o board? [s/N] " answer
  [ "$answer" = "s" ] || [ "$answer" = "S" ] || die "cancelado."
fi

label() { # nome, cor, descrição
  if [ "$DRY_RUN" -eq 1 ]; then echo "label      $1"; return; fi
  gh label create "$1" --repo "$REPO" --color "$2" --description "$3" --force >/dev/null
  echo "label      $1"
}

milestone() { # título, descrição
  if [ "$DRY_RUN" -eq 1 ]; then echo "milestone  $1"; return; fi
  if grep -Fxq -- "$1" <<<"$MILESTONES"; then echo "milestone  $1 (já existe)"; return; fi
  gh api "repos/$REPO/milestones" -f title="$1" -f description="$2" >/dev/null
  echo "milestone  $1"
}

issue() { # número esperado, título, labels, milestone; corpo pela entrada padrão
  local number=$1 title=$2 labels=$3 ms=$4 body current url
  body=$(cat)

  if [ "$DRY_RUN" -eq 1 ]; then echo "issue #$number  $title  [$labels] ($ms)"; return; fi

  current=$(awk -F'\t' -v n="$number" '$1 == n { print $2 }' <<<"$EXISTING")
  if [ -n "$current" ]; then
    [ "$current" = "$title" ] \
      || die "o número #$number já é usado por \"$current\". O repositório precisa estar sem issues e PRs."
    echo "issue #$number  (já existe)"
    return
  fi

  url=$(gh issue create --repo "$REPO" --title "$title" --label "$labels" \
    --milestone "$ms" --body-file - <<<"$body")
  [ "${url##*/}" = "$number" ] \
    || die "\"$title\" virou #${url##*/}, mas deveria ser #$number. Os números citados nas issues ficariam errados."
  echo "issue #$number  $title"
}

# ---------------------------------------------------------------- labels
label feat     1D76DB "Funcionalidade nova"
label fix      D73A4A "Correção de erro"
label chore    6E7781 "Configuração e manutenção"
label docs     0075CA "Documentação"
label refactor 8250DF "Mudança interna sem alterar comportamento"
label test     BFD4F2 "Testes"
label infra    5319E7 "Ambiente, CI e repositório"
label dados    0E8A16 "Download, carga, limpeza e modelo"
label analise  FBCA04 "SQL de análise"
label painel   E99695 "Power BI"
label v2       C5DEF5 "Depois da V1"

# ------------------------------------------------------------ milestones
M1="M1 - Base"
M2="M2 - Dados"
M3="M3 - Análises"
M4="M4 - Painel"
M5="M5 - Publicação"
M6="V2"
milestone "$M1" "Projeto Python, CI e configuração"
milestone "$M2" "Download, carga, limpeza e modelo"
milestone "$M3" "Análises em SQL, exportação e validação com dados reais"
milestone "$M4" "Páginas do Power BI"
milestone "$M5" "README e portfólio"
milestone "$M6" "Atualização automática, alertas e mais estados"

# ---------------------------------------------------------------- issues
issue 1 "Configurar o projeto Python com uv, ruff e pytest" "chore,infra" "$M1" <<'EOF'
## Objetivo
Ter um projeto Python que instala e testa com um comando, igual na minha máquina e no CI.

## Tarefas
- [ ] `pyproject.toml` com o pacote `monitor` em `src/monitor/` e Python 3.13 (`.python-version`)
- [ ] `duckdb==2.0.1` como dependência; ruff e pytest como dependências de desenvolvimento
- [ ] `uv.lock` versionado
- [ ] Comando `monitor` com os subcomandos `download`, `load`, `transform`, `export` e `run`, ainda sem implementação
- [ ] Um teste da CLI

## Critérios de aceite
- `uv sync` funciona a partir de um clone limpo
- `uv run monitor --help` lista os cinco subcomandos em português
- Subcomando ainda não implementado avisa e termina com código diferente de zero
- `uv run ruff check .`, `uv run ruff format --check .` e `uv run pytest` passam

## Dependências
Nenhuma.

SPEC: seção 2.
EOF

issue 2 "Rodar os checks no GitHub Actions" "chore,infra" "$M1" <<'EOF'
## Objetivo
Nenhum PR entra na main com lint, formatação ou teste quebrado.

## Tarefas
- [ ] `.github/workflows/ci.yml` em PRs e em push na main
- [ ] Job com o nome exato `CI`, que será o check obrigatório
- [ ] Passos: `uv sync --locked`, `ruff check`, `ruff format --check` e `pytest`
- [ ] `permissions: contents: read`, `timeout-minutes` e cancelamento da execução anterior do mesmo PR
- [ ] Conferir a versão estável atual de cada action (a `setup-uv` pode não ter tag só com o número principal)

## Critérios de aceite
- O check `CI` aparece e passa no PR desta issue
- O workflow não usa segredos e não acessa a ANP

## Depois do merge (eu faço)
- Criar o ruleset da main, seguindo o `COMO-COMECAR.md`

## Dependências
#1

SPEC: seção 2.
EOF

issue 3 "Ler e validar a configuração" "feat,infra" "$M1" <<'EOF'
## Objetivo
Carregar `config/fontes.toml` e `config/parametros.toml` com erros claros, para um valor errado não virar resultado errado.

## Tarefas
- [ ] Módulo de configuração com objetos tipados e imutáveis
- [ ] Lista dos arquivos esperados: mês, grupo, URL e nome local (`<mes>_<grupo>.csv`)
- [ ] Validações: UF existente, mês válido, todos os meses entre `inicio` e `fim` presentes nos dois grupos, URL https do domínio `www.gov.br`, limites em ordem crescente e mínimos maiores que zero
- [ ] Limites decimais lidos como `Decimal`

## Critérios de aceite
- A configuração do repositório gera exatamente 24 arquivos
- Mês faltando em um grupo gera erro que cita o mês e o grupo
- Há teste para cada validação

## Dependências
#1

SPEC: seções 3 e 7.
EOF

issue 4 "Baixar os CSVs da ANP" "feat,dados" "$M2" <<'EOF'
## Objetivo
`uv run monitor download` deixa os 24 arquivos em `data/raw/`.

## Tarefas
- [ ] Baixar cada URL da configuração, com timeout, novas tentativas com espera e User-Agent identificável
- [ ] Gravar em arquivo temporário e renomear só no final
- [ ] Recusar resposta que não seja o CSV esperado (ex.: página HTML), conferindo o começo do cabeçalho
- [ ] Pular o que já existe; `--force` baixa de novo
- [ ] Resumo final: baixados, pulados e com erro

## Critérios de aceite
- Rodar duas vezes seguidas não baixa nada na segunda
- Download interrompido não deixa arquivo pela metade com o nome final
- Uma falha não impede os outros downloads, mas o comando termina com erro e diz quais faltaram
- Os testes não acessam a internet
- Conferido à mão: os 24 arquivos reais baixam, inclusive os dois de abril, que não têm `.csv` no URL

## Dependências
#3

SPEC: seção 3.
EOF

issue 5 "Carregar os CSVs na camada raw" "feat,dados" "$M2" <<'EOF'
## Objetivo
`uv run monitor load` coloca as linhas dos estados configurados em `raw.coletas`, sem interpretar nada.

## Tarefas
- [ ] Criar o banco em `data/db/monitor.duckdb` e a tabela `raw.coletas`
- [ ] Ler com separador `;`, aspas, BOM e todas as colunas como texto
- [ ] Conferir se o cabeçalho tem as 16 colunas esperadas, na ordem
- [ ] Filtrar pela UF e gravar `arquivo_origem` e `linha`
- [ ] Recarregar um arquivo substitui as linhas dele, em uma transação
- [ ] Registrar no SPEC o formato encontrado nos 24 arquivos reais (codificação, cabeçalho, produtos e unidades)

## Critérios de aceite
- Fixture com BOM, CRLF e campo `"LOTE 1; QD A"` é lida sem deslocar colunas
- Rodar duas vezes não duplica linhas
- Cabeçalho diferente gera erro que cita o arquivo e a coluna, e não altera o banco
- Linha malformada gera erro; nunca é ignorada em silêncio
- Arquivo esperado que não foi baixado gera erro com a instrução para baixar

## Dependências
#4

SPEC: seções 3 e 4.
EOF

issue 6 "Limpar e validar os campos" "feat,dados" "$M2" <<'EOF'
## Objetivo
Transformar o texto da ANP em campos confiáveis e separar o que não dá para usar, com o motivo.

## Tarefas
- [ ] Executor que roda os arquivos de `sql/` em ordem, com os parâmetros da configuração
- [ ] `staging.coletas` com as regras L1 a L10
- [ ] Marcar as linhas fora do escopo (GNV e GLP)
- [ ] Um único motivo por linha rejeitada, na ordem do SPEC

## Critérios de aceite
- Há teste para cada regra, com um caso válido e um inválido
- Testados: `7,29`, `4.17`, `1.234,56`, `abc`, vazio, zero e negativo
- Testados: CNPJ com espaço antes, com zero à esquerda, com letras e com 13 caracteres
- `31/02/2026` é rejeitada como `data_invalida`
- `SÃO PAULO` e `SAO  PAULO` viram o mesmo município
- Preço alto, mas dentro da faixa plausível, continua aceito

## Dependências
#5

SPEC: seção 5.
EOF

issue 7 "Tratar duplicados e preços conflitantes" "feat,dados" "$M2" <<'EOF'
## Objetivo
Garantir no máximo um preço por posto, produto e data, sem escolher preço no chute.

## Tarefas
- [ ] Regra L11: linhas repetidas com o mesmo valor
- [ ] Regra L12: mesmo posto, produto e data com valores diferentes
- [ ] Tabela `modelo.rejeitados` com os dados originais e o motivo

## Critérios de aceite
- Três linhas iguais resultam em uma aceita e duas duplicadas
- Valores `5,99`, `5,99` e `6,09` na mesma chave resultam em três rejeitadas como `preco_conflitante`
- A repetição é detectada também entre arquivos diferentes
- `7,2` e `7,20` são o mesmo valor
- O resultado não depende da ordem de leitura dos arquivos

## Dependências
#6

SPEC: seções 4 e 5.
EOF

issue 8 "Montar o modelo final e o relatório de carga" "feat,dados" "$M2" <<'EOF'
## Objetivo
Ter `municipios`, `postos`, `produtos` e `precos` prontos para consulta, com a prova de que nenhuma linha sumiu.

## Tarefas
- [ ] Criar as tabelas do schema `modelo`, com chaves e restrições
- [ ] Atributos do posto vindos da coleta mais recente, com o desempate do SPEC
- [ ] Coluna `semana_inicio`, de domingo a sábado
- [ ] Tabela `modelo.cargas` e resumo no terminal: totais por arquivo e rejeitados por motivo
- [ ] `uv run monitor transform` roda tudo

## Critérios de aceite
- `linhas_uf = fora_do_escopo + rejeitadas + duplicadas + aceitas` em cada arquivo; se não fechar, o comando falha
- 13/12/2026 (domingo) e 19/12/2026 (sábado) caem na mesma semana; 20/12/2026 cai na seguinte
- Posto que trocou de bandeira mantém a antiga nos preços antigos
- Rodar duas vezes dá o mesmo resultado
- Erro no meio não deixa o modelo pela metade

## Dependências
#7

SPEC: seções 4 e 6.
EOF

issue 9 "Calcular preços semanais por estado e cidade" "feat,analise" "$M3" <<'EOF'
## Objetivo
Responder quanto custa cada combustível, quanto variou e quais cidades são mais caras ou mais baratas.

## Tarefas
- [ ] `analise.semanas`, com `completa` e `mistura_gasolina`
- [ ] `analise.precos_estado`
- [ ] `analise.precos_cidade`, com `entra_no_ranking`

## Critérios de aceite
- Posto pesquisado duas vezes na semana pesa uma vez só na média
- A média do estado é entre postos, não entre cidades, com teste em que as duas contas divergem
- Sem a semana anterior, a variação é nula
- Cidade com 2 postos não entra no ranking; com 3, entra
- Semana incompleta não entra no ranking
- Os valores esperados dos testes foram calculados à mão

## Dependências
#8

SPEC: seções 6 e 7.
EOF

issue 10 "Comparar etanol e gasolina" "feat,analise" "$M3" <<'EOF'
## Objetivo
Mostrar em que cidades o etanol compensa, com uma faixa intermediária honesta.

## Tarefas
- [ ] `analise.etanol_gasolina`, por cidade e semana
- [ ] Usar só a gasolina comum
- [ ] Faixas com os limites da configuração

## Critérios de aceite
- Relação de exatamente 0,70 é `COMPENSA`; exatamente 0,75 é `DEPENDE DO CARRO`
- 0,7001 é `DEPENDE DO CARRO`: a classificação não usa o valor arredondado
- Cidade com menos de 3 postos em um dos produtos não recebe faixa
- Mudar o limite na configuração muda o resultado, sem mexer no SQL

## Dependências
#9

SPEC: seção 7.
EOF

issue 11 "Encontrar postos e bandeiras acima da média da cidade" "feat,analise" "$M3" <<'EOF'
## Objetivo
Apontar postos com preço muito acima da média da própria cidade e comparar as bandeiras de forma justa.

## Tarefas
- [ ] `analise.postos_vs_cidade`
- [ ] `analise.bandeiras`

## Critérios de aceite
- Diferença de exatamente 5% conta como muito acima; 4,99% não
- Cidade com 4 postos tem comparação nula; com 5, tem comparação
- A bandeira usada é a do período, não a atual do posto
- Há teste em que uma bandeira presente só em cidade cara não aparece como cara por isso

## Dependências
#9

SPEC: seção 7.
EOF

issue 12 "Exportar para Parquet e rodar tudo com um comando" "feat,dados" "$M3" <<'EOF'
## Objetivo
`uv run monitor run` vai do site da ANP aos arquivos que o painel lê.

## Tarefas
- [ ] `uv run monitor export`, com um Parquet por tabela
- [ ] Parquet `metadados`: período, data da carga e parâmetros usados
- [ ] Troca dos arquivos só depois que todos foram gravados
- [ ] `uv run monitor run` encadeia as quatro etapas e para na primeira que falhar

## Critérios de aceite
- Teste de ponta a ponta com fixtures fictícias, sem internet
- Tipos preservados: datas como data, valores como decimal, CNPJ como texto
- Falha simulada na exportação mantém os arquivos anteriores
- Arquivo aberto no Power BI gera mensagem clara, não um traceback

## Dependências
#10, #11

SPEC: seção 8.
EOF

issue 13 "Validar as regras com os dados reais" "docs,dados,analise" "$M3" <<'EOF'
## Objetivo
Confirmar que os números fazem sentido antes de desenhar o painel e fechar os limites provisórios.

## Tarefas
- [ ] Rodar com os 24 arquivos e registrar os totais por etapa
- [ ] Revisar os rejeitados por motivo e propor ajuste se alguma regra estiver errada
- [ ] Medir quantas cidades atendem aos mínimos de 3 e de 5 postos
- [ ] Medir quantos postos ficam muito acima com 3%, 5%, 8% e 10%
- [ ] Comparar uma semana com o resumo oficial da ANP e explicar as diferenças
- [ ] Registrar o resultado e a decisão final em `docs/VALIDACAO.md` e no SPEC

## Critérios de aceite
- Cada limite provisório do SPEC foi confirmado ou alterado, com os números que justificam
- O documento só tem dados agregados, sem nome, CNPJ ou endereço de posto

## Dependências
#12

SPEC: seções 5, 7 e 12.
EOF

issue 14 "Criar o projeto Power BI e a página Visão geral" "feat,painel" "$M4" <<'EOF'
## Objetivo
Ter o painel conectado aos Parquets, com a primeira página pronta e versionada em texto.

## Tarefas
- [ ] Passo a passo para eu criar o PBIP em `powerbi/`
- [ ] Parâmetro `PastaExport` e consultas aos Parquets
- [ ] Relacionamentos e medidas DAX
- [ ] Tema com cores e fontes para as quatro páginas
- [ ] Página: preço médio por produto, variação semanal, histórico e marca da troca de E30 para E32
- [ ] Rodapé com semana de referência, fonte e avisos

## Critérios de aceite
- Atualizar o relatório funciona depois de um `monitor run`
- Os números da página batem com uma consulta no DuckDB
- O diff não tem `cache.abf`, `localSettings.json` nem caminho com `C:\Users`
- A semana de referência é a última completa

## Dependências
#13

SPEC: seção 9.
EOF

issue 15 "Criar a página Cidades" "feat,painel" "$M4" <<'EOF'
## Objetivo
Mostrar as cidades mais caras e mais baratas para cada combustível.

## Tarefas
- [ ] Ranking das mais caras e das mais baratas, com filtro de produto
- [ ] Quantidade de postos ao lado de cada média
- [ ] Histórico da cidade selecionada, comparado ao estado

## Critérios de aceite
- Só aparecem cidades com `entra_no_ranking`
- A página explica o mínimo de postos
- Os cinco primeiros de um produto batem com uma consulta no DuckDB

## Dependências
#14

SPEC: seção 9.
EOF

issue 16 "Criar a página Etanol x gasolina" "feat,painel" "$M4" <<'EOF'
## Objetivo
Ajudar o motorista a decidir o que abastecer na cidade dele.

## Tarefas
- [ ] Cidades por faixa, com a relação e a quantidade de postos
- [ ] Histórico da relação no estado e na cidade selecionada
- [ ] Controle "Limite do meu carro", de 65% a 80%, com padrão de 70%
- [ ] Texto curto explicando as três faixas

## Critérios de aceite
- Mudar o limite do carro muda a recomendação pessoal, mas não a coluna `faixa`
- As faixas se distinguem também por texto ou ícone, não só pela cor
- As contagens por faixa batem com uma consulta no DuckDB

## Dependências
#14

SPEC: seções 7 e 9.
EOF

issue 17 "Criar a página Postos e bandeiras" "feat,painel" "$M4" <<'EOF'
## Objetivo
Mostrar os postos muito acima da média da própria cidade e como as bandeiras se comparam.

## Tarefas
- [ ] Tabela de postos com a diferença em % e em R$
- [ ] Comparação de bandeiras pela diferença em relação à cidade
- [ ] Aviso visível: preço acima da média não prova abuso
- [ ] Modo sem identificação dos postos, para os prints do README

## Critérios de aceite
- Posto sem comparação possível não aparece como "na média"
- Bandeira com poucos postos mostra a quantidade
- Existe uma visão da página sem nome, CNPJ e endereço

## Dependências
#14

SPEC: seções 7, 9 e 10.
EOF

issue 18 "Escrever o README do portfólio" "docs" "$M5" <<'EOF'
## Objetivo
Quem abre o repositório entende o problema, vê o resultado e consegue rodar.

## Tarefas
- [ ] Problema, resultado e prints das quatro páginas, mais um GIF curto
- [ ] Desenho do fluxo e decisões técnicas mais interessantes
- [ ] Achados com números reais e a semana a que se referem
- [ ] Como rodar do zero
- [ ] Limites dos dados e crédito à ANP
- [ ] Escolher a licença do código

## Critérios de aceite
- Um clone limpo roda só com as instruções do README
- Nenhum print mostra nome, CNPJ ou endereço de posto
- Cada número citado pode ser refeito com uma consulta do repositório

## Dependências
#15, #16, #17

SPEC: seções 1 e 10.
EOF

issue 19 "Atualizar os dados automaticamente" "feat,dados,v2" "$M6" <<'EOF'
## Objetivo
Trazer as semanas novas sem editar a configuração à mão.

## A definir no plano
- Usar os arquivos "Quatro últimas semanas" da ANP, que têm URL fixo
- Onde rodar: Agendador de Tarefas do Windows ou GitHub Actions
- Como tratar a mesma semana vinda do arquivo recente e, depois, do mensal

## Critérios de aceite
- Rodar de novo não duplica preços
- Falha na atualização mantém os dados anteriores e avisa
- O SPEC foi atualizado com as decisões

## Dependências
#18
EOF

issue 20 "Avisar sobre variações de preço" "feat,analise,v2" "$M6" <<'EOF'
## Objetivo
Avisar quando o preço de uma cidade mudar muito ou o etanol passar a compensar.

## A definir no plano
- Canal gratuito e onde guardar o segredo, se houver
- Quais variações merecem aviso e o mínimo de postos

## Critérios de aceite
- O mesmo aviso não é enviado duas vezes
- O aviso informa a semana e a quantidade de postos
- Nenhum segredo no repositório

## Dependências
#19
EOF

issue 21 "Incluir mais estados" "feat,dados,painel,v2" "$M6" <<'EOF'
## Objetivo
Permitir comparar estados no mesmo painel.

## Tarefas
- [ ] Aceitar várias UFs na configuração e recarregar o necessário
- [ ] Filtro de estado em todas as páginas
- [ ] Conferir cidades de mesmo nome em estados diferentes

## Critérios de aceite
- Cidades homônimas não se misturam
- Os números de São Paulo não mudam com a entrada de outros estados
- O tempo de carga foi medido e registrado

## Dependências
#18
EOF

# ----------------------------------------------------------------- board
if [ "$DRY_RUN" -eq 1 ]; then
  echo "board      $BOARD"
  echo "Simulação concluída. Nada foi criado."
  exit 0
fi

PROJECT=$(gh project list --owner "$OWNER" --limit 200 --format json \
  --jq "[.projects[] | select(.title == \"$BOARD\") | .number][0] // empty")
if [ -z "$PROJECT" ]; then
  PROJECT=$(gh project create --owner "$OWNER" --title "$BOARD" --format json --jq .number)
  echo "board      $BOARD (criado)"
else
  echo "board      $BOARD (já existe)"
fi
gh project link "$PROJECT" --owner "$OWNER" --repo "$REPO" >/dev/null

for n in $(seq 1 21); do
  gh project item-add "$PROJECT" --owner "$OWNER" \
    --url "https://github.com/$REPO/issues/$n" >/dev/null
  echo "board      issue #$n"
done

echo
echo "Pronto: https://github.com/$REPO/issues"
echo "Board:  https://github.com/users/$OWNER/projects/$PROJECT"
