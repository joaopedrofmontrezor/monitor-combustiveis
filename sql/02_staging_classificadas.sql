-- Duplicados e preços conflitantes: regras L11 e L12 do SPEC, seção 5.
--
-- Cada linha de staging.coletas gera uma linha aqui, em um único estado: fora do escopo,
-- rejeitada (com motivo), duplicada ou aceita.

CREATE OR REPLACE TABLE staging.classificadas AS
WITH coletas AS (
    SELECT
        *,
        NOT fora_do_escopo AND motivo IS NULL AS valida
    FROM staging.coletas
),

-- "valida" faz parte do grupo para que uma linha já recusada nunca afete uma válida.
agrupado AS (
    SELECT
        *,
        row_number() OVER (grupo ORDER BY arquivo_origem, linha) AS posicao,
        min(valor_venda) OVER grupo <> max(valor_venda) OVER grupo AS conflito
    FROM coletas
    WINDOW grupo AS (PARTITION BY valida, cnpj, produto, data_coleta)
)

SELECT
    * EXCLUDE (motivo, valida, posicao, conflito),
    -- Nas linhas não válidas, "conflito" pode ser nulo, mas falso AND nulo é falso.
    valida AND NOT conflito AND posicao > 1 AS duplicada, -- L11
    CASE WHEN valida AND conflito THEN 'preco_conflitante' ELSE motivo END AS motivo -- L12
FROM agrupado;

-- modelo.rejeitados busca o texto original por estas colunas. Se elas se repetissem, a junção
-- multiplicaria linhas: com a chave, o comando falha antes disso.
ALTER TABLE staging.classificadas ADD PRIMARY KEY (arquivo_origem, linha);
