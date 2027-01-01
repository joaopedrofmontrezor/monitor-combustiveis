-- Etanol comparado com a gasolina comum, por cidade e semana: SPEC, seção 7.
--
-- DEPENDÊNCIA: medias_postos é uma view temporária criada em 08_analise_precos.sql, com um preço
-- por posto na semana. Ela só existe na mesma conexão, então este arquivo não roda sozinho.

CREATE OR REPLACE TABLE analise.etanol_gasolina (
    semana_inicio DATE,
    municipio_id INTEGER,
    preco_etanol DOUBLE NOT NULL,
    preco_gasolina DOUBLE NOT NULL,
    postos_etanol BIGINT NOT NULL,
    postos_gasolina BIGINT NOT NULL,
    relacao DOUBLE,
    faixa VARCHAR,
    PRIMARY KEY (semana_inicio, municipio_id),
    CHECK ((relacao IS NULL) = (faixa IS NULL))
);

-- A faixa não usa a coluna relacao. Em DOUBLE, 4,20 / 6,00 dá 0,7000000000000001 e passaria do
-- limite. Por isso a conta "etanol / gasolina <= limite" é feita em DECIMAL e sem divisão:
--   (soma_etanol / postos_etanol) / (soma_gasolina / postos_gasolina) <= limite
--   soma_etanol * postos_gasolina <= limite * soma_gasolina * postos_etanol
INSERT INTO analise.etanol_gasolina
WITH somas AS (
    SELECT semana_inicio, municipio_id, produto_id, sum(preco) AS soma
    FROM medias_postos
    GROUP BY semana_inicio, municipio_id, produto_id
),

-- Preços e quantidades são lidos de precos_cidade, e não calculados de novo: um segundo avg()
-- pode diferir do primeiro na última casa do DOUBLE.
resumo AS (
    SELECT
        cidades.semana_inicio,
        cidades.municipio_id,
        produtos.nome AS produto,
        cidades.preco_medio,
        cidades.quantidade_postos AS postos,
        somas.soma
    FROM analise.precos_cidade AS cidades
    INNER JOIN somas
        ON cidades.semana_inicio = somas.semana_inicio
        AND cidades.municipio_id = somas.municipio_id
        AND cidades.produto_id = somas.produto_id
    INNER JOIN modelo.produtos AS produtos ON cidades.produto_id = produtos.produto_id
),

comparacao AS (
    SELECT
        etanol.semana_inicio,
        etanol.municipio_id,
        etanol.preco_medio AS preco_etanol,
        gasolina.preco_medio AS preco_gasolina,
        etanol.postos AS postos_etanol,
        gasolina.postos AS postos_gasolina,
        etanol.soma * gasolina.postos AS lado_etanol,
        gasolina.soma * etanol.postos AS lado_gasolina,
        etanol.postos >= $etanol_minimo_postos
        AND gasolina.postos >= $etanol_minimo_postos AS tem_minimo
    FROM resumo AS etanol
    INNER JOIN resumo AS gasolina
        ON etanol.semana_inicio = gasolina.semana_inicio
        AND etanol.municipio_id = gasolina.municipio_id
    WHERE etanol.produto = 'ETANOL' AND gasolina.produto = 'GASOLINA COMUM'
)

SELECT
    semana_inicio,
    municipio_id,
    preco_etanol,
    preco_gasolina,
    postos_etanol,
    postos_gasolina,
    -- Abaixo do mínimo, a relação também é nula. Preenchida, ela seria classificada no painel
    -- pelo "Limite do meu carro".
    CASE WHEN tem_minimo THEN preco_etanol / preco_gasolina END,
    CASE
        WHEN NOT tem_minimo THEN NULL
        WHEN lado_etanol <= $etanol_limite_compensa * lado_gasolina THEN 'COMPENSA'
        WHEN lado_etanol <= $etanol_limite_depende * lado_gasolina THEN 'DEPENDE DO CARRO'
        ELSE 'GASOLINA'
    END
FROM comparacao;
