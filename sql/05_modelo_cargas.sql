-- Relatório de carga: quantas linhas de cada arquivo tiveram cada destino.
--
-- Cada número é contado na tabela de destino. Se todos saíssem de staging.classificadas, a conta
-- fecharia mesmo com linhas perdidas no caminho até o modelo.

CREATE OR REPLACE TABLE modelo.cargas (
    arquivo_origem VARCHAR PRIMARY KEY,
    linhas_uf BIGINT NOT NULL,
    fora_do_escopo BIGINT NOT NULL,
    rejeitadas BIGINT NOT NULL,
    duplicadas BIGINT NOT NULL,
    aceitas BIGINT NOT NULL
);

INSERT INTO modelo.cargas
WITH carregadas AS (
    SELECT arquivo_origem, count(*) AS total
    FROM raw.coletas
    GROUP BY arquivo_origem
),

separadas AS (
    SELECT
        arquivo_origem,
        count_if(fora_do_escopo) AS fora_do_escopo,
        count_if(duplicada) AS duplicadas
    FROM staging.classificadas
    GROUP BY arquivo_origem
),

rejeitadas AS (
    SELECT arquivo_origem, count(*) AS total
    FROM modelo.rejeitados
    GROUP BY arquivo_origem
),

aceitas AS (
    SELECT arquivo_origem, count(*) AS total
    FROM modelo.precos
    GROUP BY arquivo_origem
)

SELECT
    carregadas.arquivo_origem,
    carregadas.total,
    coalesce(separadas.fora_do_escopo, 0),
    coalesce(rejeitadas.total, 0),
    coalesce(separadas.duplicadas, 0),
    coalesce(aceitas.total, 0)
FROM carregadas
LEFT JOIN separadas ON carregadas.arquivo_origem = separadas.arquivo_origem
LEFT JOIN rejeitadas ON carregadas.arquivo_origem = rejeitadas.arquivo_origem
LEFT JOIN aceitas ON carregadas.arquivo_origem = aceitas.arquivo_origem;
