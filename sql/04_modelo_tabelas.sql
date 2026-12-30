-- Municípios, postos, produtos e preços, só com as linhas aceitas: SPEC, seção 4.

-- O DuckDB recusa CREATE OR REPLACE em tabela referenciada por chave estrangeira.
-- Por isso elas são apagadas antes, primeiro as que têm a referência.
DROP TABLE IF EXISTS modelo.precos;
DROP TABLE IF EXISTS modelo.postos;
DROP TABLE IF EXISTS modelo.municipios;
DROP TABLE IF EXISTS modelo.produtos;

CREATE OR REPLACE TEMP VIEW coletas_aceitas AS
SELECT *
FROM staging.classificadas
WHERE NOT fora_do_escopo AND NOT duplicada AND motivo IS NULL;

CREATE TABLE modelo.municipios (
    municipio_id INTEGER PRIMARY KEY,
    uf VARCHAR NOT NULL,
    nome VARCHAR NOT NULL,
    UNIQUE (uf, nome)
);

-- Numerados em ordem de uf e nome: os mesmos dados sempre geram os mesmos ids.
INSERT INTO modelo.municipios
SELECT row_number() OVER (ORDER BY uf, municipio), uf, municipio
FROM (SELECT DISTINCT uf, municipio FROM coletas_aceitas);

CREATE TABLE modelo.postos (
    cnpj VARCHAR PRIMARY KEY,
    nome VARCHAR NOT NULL,
    bandeira VARCHAR NOT NULL,
    logradouro VARCHAR,
    numero VARCHAR,
    complemento VARCHAR,
    bairro VARCHAR,
    cep VARCHAR,
    municipio_id INTEGER NOT NULL REFERENCES modelo.municipios (municipio_id)
);

-- Uma linha inteira por posto, a mais recente. Com arg_max, um campo nulo seria pulado e
-- viria de uma coleta mais antiga.
INSERT INTO modelo.postos
WITH recentes AS (
    SELECT *
    FROM coletas_aceitas
    QUALIFY row_number() OVER (
        PARTITION BY cnpj ORDER BY data_coleta DESC, arquivo_origem DESC, linha DESC
    ) = 1
)

SELECT
    recentes.cnpj,
    recentes.nome,
    recentes.bandeira,
    recentes.logradouro,
    recentes.numero,
    recentes.complemento,
    recentes.bairro,
    recentes.cep,
    municipios.municipio_id
FROM recentes
INNER JOIN modelo.municipios AS municipios
    ON recentes.uf = municipios.uf
    AND recentes.municipio = municipios.nome;

CREATE TABLE modelo.produtos (
    produto_id INTEGER PRIMARY KEY,
    nome VARCHAR NOT NULL UNIQUE,
    unidade VARCHAR NOT NULL
);

INSERT INTO modelo.produtos VALUES
    (1, 'GASOLINA COMUM', 'R$/litro'),
    (2, 'GASOLINA ADITIVADA', 'R$/litro'),
    (3, 'ETANOL', 'R$/litro'),
    (4, 'DIESEL', 'R$/litro'),
    (5, 'DIESEL S10', 'R$/litro');

CREATE TABLE modelo.precos (
    cnpj VARCHAR NOT NULL REFERENCES modelo.postos (cnpj),
    produto_id INTEGER NOT NULL REFERENCES modelo.produtos (produto_id),
    data_coleta DATE NOT NULL,
    semana_inicio DATE NOT NULL,
    bandeira VARCHAR NOT NULL,
    valor_venda DECIMAL(6, 3) NOT NULL,
    arquivo_origem VARCHAR NOT NULL,
    PRIMARY KEY (cnpj, produto_id, data_coleta)
);

INSERT INTO modelo.precos
SELECT
    aceitas.cnpj,
    produtos.produto_id,
    aceitas.data_coleta,
    -- Domingo da semana. O date_trunc começa na segunda, por isso o dia a mais e o dia a menos.
    CAST(date_trunc('week', aceitas.data_coleta + 1) - INTERVAL 1 DAY AS DATE),
    aceitas.bandeira,
    aceitas.valor_venda,
    aceitas.arquivo_origem
FROM coletas_aceitas AS aceitas
INNER JOIN modelo.produtos AS produtos ON aceitas.produto = produtos.nome;
