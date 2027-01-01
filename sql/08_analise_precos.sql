-- Preços por semana e produto, no estado e na cidade: SPEC, seções 6 e 7.

-- Primeiro passo da média: um preço por posto na semana. As duas tabelas partem daqui, e assim a
-- média do estado é entre postos, não entre cidades.
-- Com as 3 casas de valor_venda, a mediana de 6,199 e 6,200 sairia 6,199. Por isso são 6 casas.
CREATE OR REPLACE TEMP VIEW medias_postos AS
SELECT
    precos.semana_inicio,
    precos.produto_id,
    precos.cnpj,
    municipios.uf,
    municipios.municipio_id,
    CAST(avg(precos.valor_venda) AS DECIMAL(10, 6)) AS preco
FROM modelo.precos AS precos
INNER JOIN modelo.postos AS postos ON precos.cnpj = postos.cnpj
INNER JOIN modelo.municipios AS municipios ON postos.municipio_id = municipios.municipio_id
GROUP BY
    precos.semana_inicio, precos.produto_id, precos.cnpj, municipios.uf, municipios.municipio_id;

CREATE OR REPLACE TABLE analise.precos_estado (
    semana_inicio DATE,
    uf VARCHAR,
    produto_id INTEGER,
    preco_medio DOUBLE NOT NULL,
    preco_mediano DECIMAL(10, 6) NOT NULL,
    preco_minimo DECIMAL(10, 6) NOT NULL,
    preco_maximo DECIMAL(10, 6) NOT NULL,
    quantidade_postos BIGINT NOT NULL,
    -- Fração, apesar do nome: 0.05 é 5%.
    variacao_pct DOUBLE,
    PRIMARY KEY (semana_inicio, uf, produto_id)
);

-- A semana anterior é buscada pela data. Com lag(), uma semana ausente seria pulada, e a
-- comparação seria com uma mais antiga.
INSERT INTO analise.precos_estado
WITH resumo AS (
    SELECT
        semana_inicio,
        uf,
        produto_id,
        avg(preco) AS preco_medio,
        median(preco) AS preco_mediano,
        min(preco) AS preco_minimo,
        max(preco) AS preco_maximo,
        count(*) AS quantidade_postos
    FROM medias_postos
    GROUP BY semana_inicio, uf, produto_id
)

SELECT
    atual.*,
    CASE
        WHEN semana.completa AND semana_anterior.completa
            THEN atual.preco_medio / anterior.preco_medio - 1
    END
FROM resumo AS atual
INNER JOIN analise.semanas AS semana ON atual.semana_inicio = semana.semana_inicio
LEFT JOIN resumo AS anterior
    ON anterior.semana_inicio = atual.semana_inicio - 7
    AND atual.uf = anterior.uf
    AND atual.produto_id = anterior.produto_id
LEFT JOIN analise.semanas AS semana_anterior
    ON anterior.semana_inicio = semana_anterior.semana_inicio;

CREATE OR REPLACE TABLE analise.precos_cidade (
    semana_inicio DATE,
    municipio_id INTEGER,
    produto_id INTEGER,
    preco_medio DOUBLE NOT NULL,
    preco_mediano DECIMAL(10, 6) NOT NULL,
    preco_minimo DECIMAL(10, 6) NOT NULL,
    preco_maximo DECIMAL(10, 6) NOT NULL,
    quantidade_postos BIGINT NOT NULL,
    -- Fração, apesar do nome: 0.05 é 5%.
    variacao_pct DOUBLE,
    entra_no_ranking BOOLEAN NOT NULL,
    PRIMARY KEY (semana_inicio, municipio_id, produto_id)
);

INSERT INTO analise.precos_cidade
WITH resumo AS (
    SELECT
        semana_inicio,
        municipio_id,
        produto_id,
        avg(preco) AS preco_medio,
        median(preco) AS preco_mediano,
        min(preco) AS preco_minimo,
        max(preco) AS preco_maximo,
        count(*) AS quantidade_postos
    FROM medias_postos
    GROUP BY semana_inicio, municipio_id, produto_id
)

SELECT
    atual.*,
    CASE
        WHEN semana.completa AND semana_anterior.completa
            THEN atual.preco_medio / anterior.preco_medio - 1
    END,
    semana.completa AND atual.quantidade_postos >= $ranking_minimo_postos
FROM resumo AS atual
INNER JOIN analise.semanas AS semana ON atual.semana_inicio = semana.semana_inicio
LEFT JOIN resumo AS anterior
    ON anterior.semana_inicio = atual.semana_inicio - 7
    AND atual.municipio_id = anterior.municipio_id
    AND atual.produto_id = anterior.produto_id
LEFT JOIN analise.semanas AS semana_anterior
    ON anterior.semana_inicio = semana_anterior.semana_inicio;
