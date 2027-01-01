# Monitor de Combustíveis: especificação do produto

> Documento de referência do projeto. O `CLAUDE.md` traz as regras de trabalho; este arquivo traz **o que** construir.

## 1. Visão geral

O sistema pega os preços de combustíveis publicados pela ANP, organiza tudo em um banco de dados e mostra em um painel onde está caro, onde está barato e quando o etanol compensa.

**Para quem:** motoristas e entregadores, pequenas transportadoras e o portfólio do autor.

**Fluxo:** site da ANP (CSV) → Python (download e carga) → DuckDB (banco) → SQL (limpeza e análise) → Parquet → Power BI (painel).

### Limites que o painel e o README precisam dizer

- A ANP pesquisa uma **amostra** de postos, e a amostra muda de uma semana para outra. Parte da variação pode vir da troca de postos.
- Os dados **não são em tempo real**.
- Preço acima da média **não prova abuso**.
- As médias daqui são **simples, por posto**. A ANP pondera as dela por volume vendido, então os números podem divergir dos oficiais.

### Versões

| Versão | Conteúdo |
|---|---|
| V1 | São Paulo, 12 meses, banco, SQL e painel |
| V2 | Atualização automática, alertas, mais estados |
| V3 | Previsão de preços (opcional, sem issues por enquanto) |

## 2. Stack

| Camada | Escolha |
|---|---|
| Linguagem | Python 3.13, instalado pelo uv (`.python-version`) |
| Dependências | uv, com `uv.lock` versionado |
| Banco | DuckDB **2.0.1**, versão exata, em `data/db/monitor.duckdb` |
| Transformação | Arquivos `.sql` executados pelo Python |
| Qualidade | ruff e pytest, com pytest-xdist para a suíte em paralelo |
| CI | GitHub Actions |
| Painel | Power BI Desktop, projeto salvo como PBIP |

Custo zero. Sem Docker na V1: o DuckDB não precisa de servidor.

**Por que Parquet entre o DuckDB e o Power BI:** o Power BI lê Parquet sem instalar nada. O conector do DuckDB é de terceiros e exige liberar extensões sem validação. Além disso, um banco criado no DuckDB 2.0 não abre em versões anteriores, o que quebraria com um driver antigo.

## 3. Fonte de dados

Página: <https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/serie-historica-de-precos-de-combustiveis>

- V1 usa os arquivos **mensais** de dez/2025 a nov/2026, em dois grupos: gasolina/etanol e diesel/GNV. São 24 arquivos.
- Os URLs **não seguem um padrão** (há arquivo sem `.csv` e nome com erro de digitação). Por isso ficam literais em `config/fontes.toml`.
- Os arquivos cobrem o país todo. Os CSVs ficam inteiros em `data/raw/`, e só as linhas dos estados configurados entram no banco.

### Formato observado

Conferido nos 24 arquivos de dez/2025 a nov/2026 (#5). Somados, eles têm 867.777 linhas, das quais 241.756 são de SP.

- Separador `;`, texto entre aspas quando contém `;`, UTF-8 com BOM e fim de linha CRLF. Nenhuma linha malformada e nenhum campo com quebra de linha.
- Data `DD/MM/AAAA` e valor com vírgula decimal, em todas as linhas.
- Os 24 arquivos têm o mesmo cabeçalho, com 16 colunas, nesta ordem: `Regiao - Sigla`, `Estado - Sigla`, `Municipio`, `Revenda`, `CNPJ da Revenda`, `Nome da Rua`, `Numero Rua`, `Complemento`, `Bairro`, `Cep`, `Produto`, `Data da Coleta`, `Valor de Venda`, `Valor de Compra`, `Unidade de Medida`, `Bandeira`.
- Produtos no grupo gasolina/etanol: `GASOLINA`, `GASOLINA ADITIVADA` e `ETANOL`. No grupo diesel/GNV: `DIESEL`, `DIESEL S10` e `GNV`. **Não há GLP** nesses arquivos.
- Unidades: `R$ / litro` nos combustíveis líquidos e `R$ / m³` no GNV.
- As 27 UFs aparecem em todos os arquivos, sempre com a sigla em maiúsculas e sem espaços.
- `Valor de Compra` só tem dados até agosto de 2020. Está vazio nos 24 arquivos e não é usado.
- Já vistos: espaço antes do CNPJ, espaços duplicados e o mesmo bairro com duas grafias.

## 4. Modelo de dados

O banco tem quatro schemas. Todos podem ser recriados a partir de `data/raw/`. As tabelas de `analise` estão na seção 7.

| Schema | Conteúdo |
|---|---|
| `raw` | linhas da ANP como vieram, tudo em texto |
| `staging` | linhas com tipos corrigidos e motivo de rejeição |
| `modelo` | tabelas finais |
| `analise` | tabelas prontas para o painel |

### `raw.coletas`
As 16 colunas como `VARCHAR`, na ordem do arquivo: `regiao_sigla`, `estado_sigla`, `municipio`, `revenda`, `cnpj_da_revenda`, `nome_da_rua`, `numero_rua`, `complemento`, `bairro`, `cep`, `produto`, `data_da_coleta`, `valor_de_venda`, `valor_de_compra`, `unidade_de_medida` e `bandeira`. Campo vazio é nulo.

| Coluna | Tipo | Notas |
|---|---|---|
| arquivo_origem | VARCHAR | nome do arquivo em `data/raw/` |
| linha | BIGINT | posição do registro no arquivo, com todas as UFs. O primeiro depois do cabeçalho é 1 |

Só entram as linhas das UFs configuradas.

### `staging.coletas`
Uma linha para cada linha de `raw.coletas`, com as regras L1 a L10 da seção 5 aplicadas. O texto original continua em `raw.coletas`, ligado por `arquivo_origem` e `linha`.

| Coluna | Tipo | Notas |
|---|---|---|
| uf, municipio, nome, logradouro, numero, complemento, bairro, cep, produto, unidade | VARCHAR | texto limpo. Vazio é nulo |
| cnpj | VARCHAR | 14 caracteres, sem pontuação. Nulo se for inválido |
| bandeira | VARCHAR | nunca nula (L10) |
| data_coleta | DATE | nula se não puder ser convertida |
| valor_venda | DECIMAL(18,3) | nulo se não puder ser convertido. Mais largo que em `modelo.precos`, para ler o valor antes de julgar a faixa |
| fora_do_escopo | BOOLEAN | verdadeiro em GNV e GLP |
| arquivo_origem, linha | VARCHAR, BIGINT | os mesmos de `raw.coletas` |
| motivo | VARCHAR | primeira regra que falhou. Nulo se a linha é válida ou está fora do escopo |

### `staging.classificadas`
`staging.coletas` julga cada linha sozinha (L1 a L10), e `staging.classificadas` traz as mesmas linhas já comparadas entre si, com o resultado final (L1 a L12). As tabelas do schema `modelo` partem de `staging.classificadas`.

Tem as colunas de `staging.coletas`, com duas diferenças:

| Coluna | Tipo | Notas |
|---|---|---|
| duplicada | BOOLEAN | verdadeira nas repetições de L11, menos na linha que fica. Nunca nula |
| motivo | VARCHAR | inclui `preco_conflitante` (L12) |

Chave: (`arquivo_origem`, `linha`).

Cada linha está em **um** estado: fora do escopo, rejeitada (com `motivo`), duplicada ou aceita. Aceita é a que não está em nenhum dos outros três.

### `modelo.municipios`
| Coluna | Tipo | Notas |
|---|---|---|
| municipio_id | INTEGER pk | |
| uf | VARCHAR | |
| nome | VARCHAR | normalizado (L1 e L2) |

Único: (`uf`, `nome`).

### `modelo.postos`
| Coluna | Tipo | Notas |
|---|---|---|
| cnpj | VARCHAR pk | 14 caracteres, sem pontuação |
| nome | VARCHAR | |
| bandeira | VARCHAR | a mais recente |
| logradouro, numero, complemento, bairro, cep | VARCHAR | podem ser nulos |
| municipio_id | INTEGER fk | |

Só entram postos com pelo menos uma linha aceita. Os atributos vêm todos da mesma linha, a da **coleta mais recente** aceita do posto. Empate: maior `arquivo_origem`, depois maior `linha`. Um atributo nulo nessa linha fica nulo.

### `modelo.produtos`
| Coluna | Tipo | Notas |
|---|---|---|
| produto_id | INTEGER pk | |
| nome | VARCHAR único | |
| unidade | VARCHAR | `R$/litro` |

Conteúdo fixo na V1: `GASOLINA COMUM`, `GASOLINA ADITIVADA`, `ETANOL`, `DIESEL`, `DIESEL S10`.

### `modelo.precos`
| Coluna | Tipo | Notas |
|---|---|---|
| cnpj | VARCHAR fk | |
| produto_id | INTEGER fk | |
| data_coleta | DATE | |
| semana_inicio | DATE | domingo da semana (seção 6) |
| bandeira | VARCHAR | a do dia da coleta: o posto pode trocar de marca |
| valor_venda | DECIMAL(6,3) | |
| arquivo_origem | VARCHAR | |

Chave: (`cnpj`, `produto_id`, `data_coleta`).

### `modelo.rejeitados`
Todas as colunas de `raw.coletas`, com o texto original, mais `motivo`. Linha duplicada ou fora do escopo não entra. Cada linha tem **um** motivo: o da primeira regra que falhou, na ordem da seção 5.

### `modelo.cargas`
Uma linha por arquivo: `arquivo_origem`, `linhas_uf`, `fora_do_escopo`, `rejeitadas`, `duplicadas`, `aceitas`. Arquivo sem nenhuma linha das UFs configuradas não aparece.

**Conta que sempre fecha:** `linhas_uf = fora_do_escopo + rejeitadas + duplicadas + aceitas`. Se não fechar, o comando termina com erro, e o banco fica como estava. O comando também confere que a soma de `aceitas` é o total de `modelo.precos` e que nenhum arquivo de `raw.coletas` ficou de fora.

## 5. Regras de limpeza

As regras rodam nesta ordem.

| # | Regra | Se falhar |
|---|---|---|
| L1 | Texto: tira espaços das pontas, junta espaços repetidos, passa para maiúsculas. Vazio vira nulo | |
| L2 | Município: também sem acentos, para `SÃO PAULO` e `SAO PAULO` serem o mesmo | |
| L3 | Produto: `GASOLINA` vira `GASOLINA COMUM`. GNV e GLP saem como **fora do escopo**, não como rejeitados | `produto_desconhecido` |
| L4 | CNPJ: remove tudo que não for letra ou número. Precisa ter 12 letras ou números seguidos de 2 números | `cnpj_invalido` |
| L5 | Data em `DD/MM/AAAA` e existente no calendário | `data_invalida` |
| | Complemento da L5: data dentro do mês do arquivo, que é o começo de `arquivo_origem` (`AAAA-MM`) | `data_fora_do_arquivo` |
| L6 | Valor: com vírgula, os pontos são de milhar e a vírgula é o decimal. Sem vírgula, o ponto é o decimal. Precisa ser maior que zero | `valor_invalido` |
| L7 | Unidade igual a `R$ / litro`, ignorando espaços e maiúsculas | `unidade_invalida` |
| L8 | Município e nome do posto preenchidos | `campo_obrigatorio_ausente` |
| L9 | Valor dentro da faixa plausível de `parametros.toml` | `valor_implausivel` |
| L10 | Bandeira nula vira `NAO INFORMADA`. `BRANCA` é posto sem marca e continua como está | |
| L11 | Mesmo posto, produto e data, com **o mesmo valor**: fica uma linha, as outras contam como duplicadas | |
| L12 | Mesmo posto, produto e data, com **valores diferentes**: todas as linhas do grupo são rejeitadas | `preco_conflitante` |

Observações:

- O CNPJ aceita **letras** porque a Receita passou a emitir CNPJ alfanumérico em 2026. Os dígitos verificadores não são conferidos na V1.
- O complemento da L5 pega ano ou mês digitado errado: `05/01/2062` existe no calendário e criaria uma semana falsa no painel.
- L9 pega erro de digitação (ex.: `72,90`). Preço alto e plausível **nunca** é removido: ele é justamente o que o painel procura.
- Em L11, a linha que fica é a de menor `arquivo_origem` e depois menor `linha`.
- Em L12, não dá para saber qual preço é o certo, e escolher um seria inventar.
- Bairros com grafias diferentes não são unificados na V1.

## 6. Semana e médias

- A semana vai de **domingo a sábado**, como na divulgação da ANP. Atenção: `date_trunc('week', …)` do DuckDB começa na **segunda**.
- `semana_inicio` = `CAST(date_trunc('week', data_coleta + 1) - INTERVAL 1 DAY AS DATE)`.
- Semana **completa** é a que tem os 7 dias dentro do período carregado: os meses do domingo e do sábado dela estão em `modelo.cargas`. "Semana atual" no painel é a última completa. As incompletas ficam marcadas e fora de rankings e variações.
- **Média em dois passos:** primeiro a média de cada posto na semana, depois a média entre os postos. Assim, posto pesquisado duas vezes não pesa em dobro.
- A média do **estado** é a média entre todos os postos do estado, não a média das médias das cidades.
- Toda média é mostrada com a **quantidade de postos**.
- Mediana, mínimo e máximo também usam a média de cada posto na semana, não cada coleta.
- Variação semanal: compara com a semana imediatamente anterior. Ela é nula, não zero, se a semana anterior não existir para aquele recorte ou se uma das duas for incompleta. Preço igual dá zero.

## 7. Análises

Os números ficam em `config/parametros.toml`.

### `analise.semanas`
Uma linha por semana que tenha preço.

| Coluna | Tipo | Notas |
|---|---|---|
| semana_inicio | DATE pk | domingo |
| completa | BOOLEAN | seção 6 |
| mistura_gasolina | VARCHAR | a predominante: `E30` até 31/07/2026 e `E32` a partir de 01/08/2026 |

Na semana da troca, vale a mistura do maior número de dias: a de 26/07/2026 é `E30`.

**O E32 é temporário.** A data da troca está fixa em `sql/07_analise_semanas.sql` e precisa ser revista sempre que entrarem meses novos.

### `analise.precos_estado` e `analise.precos_cidade`
Uma linha por semana, produto e estado ou cidade.

| Coluna | Tipo | Notas |
|---|---|---|
| semana_inicio | DATE | |
| uf ou municipio_id | VARCHAR ou INTEGER | `uf` em `precos_estado`, `municipio_id` em `precos_cidade` |
| produto_id | INTEGER | |
| preco_medio | DOUBLE | média entre os postos, sem arredondar |
| preco_mediano, preco_minimo, preco_maximo | DECIMAL(10,6) | |
| quantidade_postos | BIGINT | |
| variacao_pct | DOUBLE | **fração**, apesar do nome: `0.05` é 5%. Pode ser nula (seção 6) |
| entra_no_ranking | BOOLEAN | só em `precos_cidade`: pelo menos **3** postos e semana completa |

Chaves: (`semana_inicio`, `uf`, `produto_id`) e (`semana_inicio`, `municipio_id`, `produto_id`).

No Power BI, `variacao_pct` só recebe o **formato** de porcentagem, que já multiplica por 100 na exibição. Não multiplique de novo no DAX.

Cidade com menos postos que o mínimo continua em `precos_cidade`, com `entra_no_ranking` falso.

### `analise.etanol_gasolina`
Uma linha por cidade e semana que tenha etanol e gasolina **comum** em `analise.precos_cidade`. A gasolina aditivada não entra.

| Coluna | Tipo | Notas |
|---|---|---|
| semana_inicio, municipio_id | DATE, INTEGER | chave |
| preco_etanol, preco_gasolina | DOUBLE | os `preco_medio` de `precos_cidade` |
| postos_etanol, postos_gasolina | BIGINT | as `quantidade_postos` de `precos_cidade` |
| relacao | DOUBLE | etanol ÷ gasolina, sem arredondar. Pode ser nula |
| faixa | VARCHAR | pode ser nula |

`relacao` e `faixa` exigem pelo menos **3** postos em cada produto. Com menos, as duas são nulas, e os preços e as quantidades continuam na linha. Semana incompleta também recebe faixa: o painel filtra por `analise.semanas.completa`.

| Relação | Faixa |
|---|---|
| até 0,70 | `COMPENSA` |
| acima de 0,70 até 0,75 | `DEPENDE DO CARRO` |
| acima de 0,75 | `GASOLINA` |

A regra popular é 70%. Testes do Instituto Mauá, com gasolina de 27% de etanol, acharam equilíbrio entre 70,7% e 75,4% conforme o carro. A gasolina tem 32% desde agosto de 2026, em caráter temporário. Por isso existe a faixa do meio.

A comparação não usa valor arredondado nem a coluna `relacao`: ela é feita em `DECIMAL`, sem divisão. O painel também tem um controle **"Limite do meu carro"** (padrão 70%), calculado em DAX. Ele não muda a coluna `faixa`.

No DAX, some uma tolerância de **0,000000001** ao limite: `relacao <= limite + 0.000000001`. `relacao` é `DOUBLE`, e uma relação de exatamente 70% pode estar gravada como 0,7000000000000001. Sem a tolerância, o painel discordaria de `faixa`.

### `analise.postos_vs_cidade`
Por posto, produto e semana: média do posto, média da cidade, `diferenca_pct` e `muito_acima` (diferença de **5%** ou mais, com pelo menos **5** postos na cidade). Com menos postos, a comparação é nula.

### `analise.bandeiras`
Por semana, produto e bandeira: quantidade de postos, média da `diferenca_pct` e percentual de postos muito acima. Comparar com a própria cidade evita punir a marca que está em cidades mais caras.

## 8. Exportação

`uv run monitor export` grava um Parquet por tabela em `data/export/`: `municipios`, `postos`, `produtos` e as tabelas de `analise`, mais `metadados` (período, data da carga e parâmetros usados).

Os arquivos são escritos em uma pasta temporária e trocados no final. Uma exportação que falhou não deixa o painel com metade dos dados.

## 9. Painel

Projeto PBIP em `powerbi/`. A pasta dos Parquets é um **parâmetro** do Power Query (`PastaExport`, padrão `D:\Arquivos\Documents\dev\monitor-combustiveis\data\export\`).

| Página | Conteúdo |
|---|---|
| Visão geral | preço médio por produto, variação semanal, histórico com a troca de E30 para E32 marcada |
| Cidades | ranking das mais caras e mais baratas por produto, com quantidade de postos |
| Etanol x gasolina | cidades por faixa, histórico da relação e "Limite do meu carro" |
| Postos e bandeiras | postos muito acima da média da própria cidade e comparação entre bandeiras |

Toda página mostra a semana de referência, a fonte (ANP) e os avisos da seção 1.

## 10. Privacidade e segurança

O repositório é **público**.

- `data/` fica fora do Git: CSVs, banco e Parquets. O `cache.abf` do PBIP também, porque contém os dados.
- Fixtures são fictícias. O nome de um posto pode ser o nome de uma pessoa.
- Prints e GIFs do README **não mostram nome, CNPJ nem endereço** de posto.
- Nenhum caminho com nome de usuário nos arquivos. O projeto mora em `D:\Arquivos\Documents\dev\monitor-combustiveis`.
- Segredos nunca vão para arquivo do repositório. A V1 não precisa de nenhum.

## 11. Fora do escopo da V1

GNV e gás de cozinha, preço de compra, mapa, publicação no serviço do Power BI, aplicativo, alertas, atualização automática e previsão.

## 12. Decisões

Formato: decisão e motivo. (seção; ver #issue)

### Iniciais (Fase 1, dez/2026)
- V1 com **São Paulo** e os arquivos de **dez/2025 a nov/2026**. O período pega a gasolina antes e depois dos 32% de etanol. (§3)
- Nomes de tabelas e colunas em português, código em inglês. (§4)
- Power BI lê Parquet, não o DuckDB direto. (§2)
- URLs da ANP listados à mão, porque não seguem padrão. (§3)
- Preço conflitante é rejeitado; preço alto e plausível fica. (§5)
- Semana de domingo a sábado, igual à ANP. (§6)
- Etanol em três faixas, não só o corte de 70%. (§7)
- O limite de 5% e os mínimos de postos são **provisórios** até a issue #13 conferir com os dados reais. (§7)
- Painel publicado como prints, GIF e PBIP. O serviço do Power BI não aceita e-mail pessoal. (§9)

### Base do projeto (dez/2026)
- CLI com `argparse`, da biblioteca padrão: são poucos subcomandos e não vale uma dependência a mais. (§2; ver #1)
- Build com `uv_build`, o backend do próprio uv, com versão mínima e máxima no `pyproject.toml`. (§2; ver #1)
- Códigos de saída da CLI: `1` para falha ou comando não implementado, `2` para uso incorreto. (§2; ver #1)
- CI em um único job chamado `CI`, o nome exigido no ruleset da main. Roda em todo PR, sem filtro de caminhos, porque um check obrigatório que não roda trava o PR. (§2; ver #2)
- CI só em Linux: é mais rápido e mantém um único check. Os testes no Windows são feitos na máquina do autor antes de cada PR. (§2; ver #2)
- Actions fixadas pelo hash do commit, com a versão em comentário: uma tag pode ser movida, o hash não. A atualização é manual. (§2; ver #2)
- uv fixado em **0.10.9** no CI, a versão usada no desenvolvimento, para o CI não mudar de comportamento sozinho. (§2; ver #2)

### Configuração (dez/2026)
- Configuração inválida interrompe o comando antes de qualquer etapa. A mensagem cita o arquivo e a chave, e chave desconhecida também é erro, para um nome digitado errado não ser ignorado. (§3 e §7; ver #3)
- Mês fora do período `inicio`–`fim` é erro. Para usar um período menor, comente os meses de fora em `fontes.toml`. (§3; ver #3)
- URL repetido é erro: o mesmo link em dois meses faria um deles sumir do painel sem aviso. (§3; ver #3)
- O URL é `url_base` seguido do trecho literal de `fontes.toml`, sem correção. Só são aceitos URLs `https` com hostname igual a `www.gov.br`. (§3; ver #3)
- Percentuais são escritos como fração: `limite_compensa` e `limite_depende` maiores que 0 e no máximo 1, `diferenca_muito_acima` maior que 0 e menor que 1. Assim, `70` no lugar de `0.70` gera erro. (§7; ver #3)
- Decimais da configuração viram `Decimal` com ou sem aspas, sem passar por `float`. (§7; ver #3)

### Download (dez/2026)
- `urllib`, da biblioteca padrão, com um arquivo por vez: são poucos arquivos e não vale uma dependência a mais. (§3; ver #4)
- Timeout de 30 s sem resposta e até 3 tentativas, com espera de 2 s e 4 s. Só falha passageira é repetida: rede, timeout, HTTP 429, HTTP 5xx e arquivo incompleto. Certificado TLS inválido falha na hora. (§3; ver #4)
- Arquivo que já existe é pulado só pelo nome, sem consultar a ANP. Se ela corrigir um mês já publicado, a mudança só chega com `--force`. Se o `--force` falhar, o arquivo antigo continua no lugar. (§3; ver #4)
- O download grava em `<nome>.csv.part`, que só recebe o nome final depois de validado e é apagado em caso de erro ou Ctrl+C. Um `.part` nunca é aproveitado: só `.csv` conta como arquivo baixado. (§3; ver #4)
- A validação confere o tamanho, quando o servidor informa, e o começo do cabeçalho. O cabeçalho completo é conferido na carga. (§3; ver #4 e #5)
- A resposta final, depois de redirecionamentos, também precisa ser `https` em `www.gov.br`. (§3; ver #4)
- O User-Agent é o nome e a versão do pacote, sem link para o repositório. (§3; ver #4)

### Carga (dez/2026)
- Uma transação para a carga inteira: se um arquivo falhar, o banco fica como estava, sem misturar meses novos e antigos. (§4; ver #5)
- Cada `load` refaz `raw.coletas` por completo. Um mês ou uma UF retirados da configuração também saem do banco. (§4; ver #5)
- Presença, codificação e cabeçalho de todos os arquivos são conferidos antes de abrir o banco. (§3; ver #5)
- `linha` é calculada com o arquivo inteiro, antes do filtro de UF, com `row_number() OVER ()`. A documentação do DuckDB 2.0 garante a ordem do arquivo no `read_csv`, com `preserve_insertion_order` ligado, e em janelas com `OVER ()` vazio. Na prática, essa janela faz cada arquivo ser lido em sequência. (§4; ver #5)
- Campo vazio vira nulo já em `raw`, que é o padrão do DuckDB. A regra L1 faria o mesmo. (§4 e §5; ver #5)
- O filtro de UF ignora espaços e maiúsculas só na comparação; o valor gravado é o original. UF vazia ou fora das 27 siglas é erro, porque o filtro descartaria a linha em silêncio. (§4; ver #5)
- UF configurada sem nenhuma linha em um arquivo gera aviso, não erro. (§3; ver #5)
- `read_csv` sem `parallel=false`: no DuckDB 2.0.1, essa opção descarta em silêncio as linhas a partir de uma aspa não fechada. No modo padrão, o mesmo arquivo gera erro. (§3; ver #5)
- `ignore_errors`, `null_padding` e `strict_mode` ficam escritos na chamada, mesmo iguais ao padrão, para uma linha malformada nunca ser pulada ou completada. (§3; ver #5)
- Dois casos que o DuckDB aceita também são erro: campo com quebra de linha, porque uma aspa aberta por engano junta duas linhas em uma, e 17º campo vazio, porque um `;` sem aspas desloca as colunas quando a bandeira está vazia. (§3; ver #5)

### Limpeza (dez/2026)
- Todos os SQLs rodam em uma transação: se um falhar, o banco fica como estava. (§4; ver #6)
- Os limites entram no SQL como parâmetros nomeados com a seção e a chave de `parametros.toml`, como `$limpeza_valor_minimo`, porque `minimo_postos` existe em três seções. Cada instrução recebe só os que usa, já que o DuckDB recusa os que sobram. (§5 e §7; ver #6)
- Parâmetro preparado não funciona em `CREATE VIEW` no DuckDB 2.0.1. Resultado que depende de um limite precisa ser tabela. (§4; ver #6)
- Erro de SQL mostra o arquivo, o número da instrução e a mensagem original do DuckDB, em inglês: sem ela não dá para corrigir o SQL. (§5; ver #6)
- Sem o banco ou sem `raw.coletas`, o `transform` manda rodar o `load` e não cria um banco vazio. (§4; ver #6)
- L1 também trata tab e espaço não separável (U+00A0) como espaço, e vale para todos os campos. (§5; ver #6)
- L4: letra acentuada não é removida como pontuação. Ela torna o CNPJ inválido, em vez de encurtá-lo. (§5; ver #6)
- L5 exige dois dígitos no dia e no mês e quatro no ano. O DuckDB aceitaria `5/1/2026` e leria `05/01/26` como ano 26. (§5; ver #6)
- L6 aceita até 3 casas decimais. Com mais, o valor é `valor_invalido`, porque a conversão arredondaria o preço em silêncio. Ponto de milhar fora do lugar, sinal e notação científica também são inválidos. (§5; ver #6)
- L9 inclui os extremos: `1,00` e `20,00` são aceitos. (§5; ver #6)
- GNV e GLP contam só como fora do escopo, mesmo com outro campo inválido: a L3 vem antes das outras. (§5; ver #6)
- Campo nulo ou vazio é testado com `IS NULL` antes de cada comparação. Comparação com nulo não é verdadeira, e a linha passaria como válida. (§5; ver #6)

### Duplicados e conflitos (dez/2026)
- L11 e L12 ficam em uma tabela própria, `staging.classificadas`, e `staging.coletas` continua só com L1 a L10. (§4; ver #7)
- Só as linhas válidas em L1 a L10 são comparadas. Se o mesmo posto tem `72,90` e `7,29` no mesmo dia, a primeira sai como `valor_implausivel` e a segunda é aceita, sem conflito. (§5; ver #7)
- Só o preço separa duplicata de conflito. Linhas com o mesmo preço e bandeira ou endereço diferentes são duplicadas, e valem os dados da linha que fica. (§5; ver #7)
- Em um grupo com conflito, nenhuma linha é marcada como duplicada, nem as de mesmo valor. (§5; ver #7)
- (`arquivo_origem`, `linha`) é chave primária em `staging.classificadas`. Se o par se repetisse, a junção com `raw.coletas` multiplicaria linhas em `modelo.rejeitados`. Com a chave, o `transform` falha antes disso. (§4; ver #7)

### Modelo e relatório de carga (dez/2026)
- Data fora do mês do arquivo é rejeitada com `data_fora_do_arquivo`, como complemento da L5 e antes da L6. Arquivo sem o mês no começo do nome tem todas as datas recusadas, para nenhuma passar sem conferência. (§5; ver #8)
- Só as linhas aceitas formam o modelo. Posto sem nenhuma linha aceita fica fora de `modelo.postos`, porque não teria preço para mostrar. As linhas recusadas dele continuam em `modelo.rejeitados`. (§4; ver #8)
- Arquivo sem linhas das UFs configuradas fica fora de `modelo.cargas`: ele não deixa rastro em `raw.coletas`, e o `load` já avisa. (§4; ver #8)
- `municipio_id` segue a ordem de `uf` e `nome`. Os mesmos dados geram os mesmos ids, mas um município novo pode mudar os seguintes. O id só vale dentro de uma mesma execução do `transform`. (§4; ver #8)
- As tabelas com chave estrangeira são apagadas e criadas de novo, primeiro as que têm a referência: o DuckDB 2.0.1 recusa `CREATE OR REPLACE` em tabela referenciada. (§4; ver #8)
- Em `modelo.cargas`, cada número é contado na tabela de destino: `linhas_uf` em `raw.coletas`, `rejeitadas` em `modelo.rejeitados`, `aceitas` em `modelo.precos` e os outros dois em `staging.classificadas`. Contados todos na mesma tabela, eles fechariam mesmo com linhas perdidas no caminho. (§4; ver #8)
- A conferência fica em SQL, em um arquivo próprio, e usa `error()` para cancelar a transação. A mensagem cita cada arquivo com diferença e os cinco números. (§4; ver #8)
- O resumo do terminal é lido depois da gravação. Se só ele falhar, o comando termina com erro e avisa que o modelo foi gravado. (§4; ver #8)

### Preços semanais (jan/2027)
- `completa` é decidida pelos meses carregados, não pela menor e maior data de coleta. Quase não há coleta no fim de semana, e um mês que termina no sábado pareceria incompleto. (§6; ver #9)
- A variação é nula também quando a semana ou a anterior é incompleta. A anterior é buscada pela data, e não por `lag()`, que pularia uma semana ausente. (§6; ver #9)
- `variacao_pct` guarda fração, como os percentuais de `parametros.toml`: `0.05` é 5%. Não há coluna de variação em reais. (§7; ver #9)
- A data do E32 fica fixa no SQL, porque é um fato e não um limite ajustável. Como a mistura é temporária, a data precisa ser revista quando entrarem meses novos. (§7; ver #9)
- A mistura da semana é a da quarta-feira: é o 4º dos 7 dias e está sempre no lado com mais dias. (§7; ver #9)
- A média de cada posto é guardada em `DECIMAL(10,6)`. Com as 3 casas de `valor_venda`, o DuckDB 2.0.1 corta a mediana de 6,199 e 6,200 para 6,199. (§6; ver #9)
- Cidade com poucos postos não sai de `precos_cidade`, só do ranking. Assim, a soma dos postos das cidades é a do estado. (§7; ver #9)
- As tabelas de `analise` têm chave primária, mas não chave estrangeira para `modelo`: o DuckDB recusa apagar tabela referenciada, e o segundo `transform` falharia. (§7; ver #9)

### Etanol e gasolina (jan/2027)
- A faixa compara `soma_etanol × postos_gasolina` com `limite × soma_gasolina × postos_etanol`, em `DECIMAL`. Com a divisão em `DOUBLE`, 178 de 401 preços com relação de exatamente 0,70 passariam do limite. Nos dados reais, isso mudaria a faixa de uma linha. (§7; ver #10)
- As contas ficam em `DECIMAL(38, x)`, e `x` é 6 mais as casas do limite. Com um limite de 4 casas sobram 28 dígitos inteiros. Se ainda assim não couber, o DuckDB 2.0.1 gera erro, sem passar para `DOUBLE`. (§7; ver #10)
- Preços e quantidades são lidos de `precos_cidade`, e não calculados de novo: um segundo `avg()` dos mesmos valores saiu diferente na última casa do `DOUBLE`. (§7; ver #10)
- As somas vêm de `medias_postos`, a view temporária de `sql/08_analise_precos.sql`. O SQL da comparação não roda sozinho. (§7; ver #10)
- Abaixo do mínimo de postos, `relacao` é nula junto com `faixa`. Preenchida, ela seria classificada pelo "Limite do meu carro". Um `CHECK` na tabela garante que as duas sejam nulas juntas. (§7; ver #10)
- Semana incompleta recebe faixa, porque a comparação é dentro da própria semana. O filtro fica no painel. (§7; ver #10)
- A tolerância do DAX é 0,000000001. O erro do `DOUBLE` é perto de 0,0000000000000001, e a relação real mais próxima de um limite, sem ser igual a ele, está a 0,00002. O valor fica longe dos dois. (§7; ver #10 e #16)

### Tempo dos testes (jan/2027)
- A suíte completa roda em paralelo na máquina do autor, com `uv run pytest -n auto`. O `pytest-xdist` é dependência só de desenvolvimento e responde pela maior parte da redução: de 69 a 90 s para 31 a 50 s, em um processador de 2 núcleos. `uv run pytest` continua em série, para um arquivo só. (§2; ver #32)
- O CI continua em série. (§2; ver #32)
- Cada arquivo de teste de SQL declara o último SQL de que precisa e roda só até ele. Um SQL novo não pesa nos testes das etapas anteriores. Se o nome declarado não existir em `sql/`, o teste falha. (§4; ver #32)
- Um teste de ponta a ponta roda a pasta `sql/` inteira, sem lista escrita à mão, em banco de arquivo e com a configuração de produção. Ele roda duas vezes, compara todas as tabelas e exige que nenhuma esteja vazia. (§4; ver #32)
- Cada teste abre a própria conexão, mesmo custando cerca de 70 ms. Com uma conexão única e um banco anexado por teste, macros e views temporárias sobreviveriam de um teste para outro e poderiam esconder um SQL que não cria o que usa. (§4; ver #32)
- Os bancos em memória dos testes usam as threads padrão do DuckDB. Com `threads=1`, os resultados são iguais e não há ganho medido, nem em série nem em paralelo. (§4; ver #32)
