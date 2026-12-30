-- Linhas recusadas pelas regras L3 a L12, com o texto original da ANP e o motivo.

CREATE SCHEMA IF NOT EXISTS modelo;

CREATE OR REPLACE TABLE modelo.rejeitados AS
SELECT
    original.*,
    classificada.motivo
FROM raw.coletas AS original
INNER JOIN staging.classificadas AS classificada
    ON original.arquivo_origem = classificada.arquivo_origem
    AND original.linha = classificada.linha
WHERE classificada.motivo IS NOT NULL;
