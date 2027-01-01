-- Semanas com preço, com a marca de completa e a mistura da gasolina: SPEC, seções 6 e 7.

CREATE SCHEMA IF NOT EXISTS analise;

-- As tabelas de analise não têm chave estrangeira para modelo: o DuckDB recusaria apagar as
-- tabelas do modelo na próxima execução.
CREATE OR REPLACE TABLE analise.semanas (
    semana_inicio DATE PRIMARY KEY,
    completa BOOLEAN NOT NULL,
    mistura_gasolina VARCHAR NOT NULL
);

INSERT INTO analise.semanas
WITH meses AS (
    SELECT DISTINCT left(arquivo_origem, 7) AS mes
    FROM modelo.cargas
)

SELECT
    semana_inicio,
    -- Uma semana toca no máximo dois meses: o do domingo e o do sábado. As datas de coleta não
    -- servem para isso, porque quase não há coleta no fim de semana.
    strftime(semana_inicio, '%Y-%m') IN (SELECT mes FROM meses)
    AND strftime(semana_inicio + 6, '%Y-%m') IN (SELECT mes FROM meses),
    -- A quarta-feira é o 4º dos 7 dias, então a mistura dela é sempre a do maior número de dias.
    -- ATENÇÃO: o E32 é temporário. Ao incluir meses novos, confira se ele ainda vale.
    CASE WHEN semana_inicio + 3 >= DATE '2026-08-01' THEN 'E32' ELSE 'E30' END
FROM (SELECT DISTINCT semana_inicio FROM modelo.precos);
