-- Limpeza e validação dos campos: regras L1 a L10 do SPEC, seção 5.
--
-- Cada linha de raw.coletas gera uma linha aqui, aceita ou não. O texto original
-- continua em raw.coletas, ligado por arquivo_origem e linha.

CREATE SCHEMA IF NOT EXISTS staging;

-- L1. O trim só remove o espaço comum. \s inclui o tab, e \p{Z}, o espaço não separável (U+00A0).
CREATE OR REPLACE TEMP MACRO limpar_texto(texto) AS
    nullif(trim(regexp_replace(upper(texto), '[\s\p{Z}]+', ' ', 'g')), '');

CREATE OR REPLACE TABLE staging.coletas AS
WITH texto AS (
    SELECT
        limpar_texto(estado_sigla) AS uf,
        strip_accents(limpar_texto(municipio)) AS municipio, -- L2
        -- Só a pontuação sai. Letra acentuada fica, para o CNPJ ser recusado, e não encurtado.
        regexp_replace(limpar_texto(cnpj_da_revenda), '[^\p{L}\p{N}]', '', 'g') AS cnpj,
        limpar_texto(revenda) AS nome,
        limpar_texto(nome_da_rua) AS logradouro,
        limpar_texto(numero_rua) AS numero,
        limpar_texto(complemento) AS complemento,
        limpar_texto(bairro) AS bairro,
        limpar_texto(cep) AS cep,
        limpar_texto(produto) AS produto,
        limpar_texto(unidade_de_medida) AS unidade,
        limpar_texto(bandeira) AS bandeira,
        limpar_texto(data_da_coleta) AS data_coleta,
        limpar_texto(valor_de_venda) AS valor_venda,
        arquivo_origem,
        linha
    FROM raw.coletas
),

-- O que não pode ser convertido vira nulo.
convertido AS (
    SELECT
        uf,
        municipio,
        CASE WHEN regexp_full_match(cnpj, '[A-Z0-9]{12}[0-9]{2}') THEN cnpj END AS cnpj, -- L4
        nome,
        logradouro,
        numero,
        complemento,
        bairro,
        cep,
        CASE produto WHEN 'GASOLINA' THEN 'GASOLINA COMUM' ELSE produto END AS produto, -- L3
        unidade,
        coalesce(bandeira, 'NAO INFORMADA') AS bandeira, -- L10
        -- L5. Sem conferir o formato, o DuckDB aceitaria 5/1/2026 e leria 05/01/26 como ano 26.
        CASE
            WHEN regexp_full_match(data_coleta, '[0-9]{2}/[0-9]{2}/[0-9]{4}')
            THEN CAST(try_strptime(data_coleta, '%d/%m/%Y') AS DATE)
        END AS data_coleta,
        -- L6. Até 3 casas decimais: com mais, a conversão arredondaria o preço em silêncio.
        TRY_CAST(
            CASE
                WHEN regexp_full_match(
                    valor_venda, '([0-9]+|[0-9]{1,3}(\.[0-9]{3})+),[0-9]{1,3}'
                )
                THEN replace(replace(valor_venda, '.', ''), ',', '.')
                WHEN regexp_full_match(valor_venda, '[0-9]+(\.[0-9]{1,3})?')
                THEN valor_venda
            END AS DECIMAL(18, 3)
        ) AS valor_venda,
        coalesce(produto IN ('GNV', 'GLP'), false) AS fora_do_escopo, -- L3
        arquivo_origem,
        linha
    FROM texto
)

SELECT
    *,
    -- Vale a primeira regra que falhar. Comparação com nulo não é verdadeira e o CASE seguiria
    -- adiante, por isso todo campo obrigatório é testado com IS NULL.
    CASE
        WHEN fora_do_escopo THEN NULL
        WHEN produto IS NULL OR produto NOT IN (
            'GASOLINA COMUM', 'GASOLINA ADITIVADA', 'ETANOL', 'DIESEL', 'DIESEL S10'
        ) THEN 'produto_desconhecido' -- L3
        WHEN cnpj IS NULL THEN 'cnpj_invalido' -- L4
        WHEN data_coleta IS NULL THEN 'data_invalida' -- L5
        -- L5. O nome do arquivo começa com o mês (AAAA-MM). Sem mês no nome, nenhuma data serve.
        WHEN strftime(data_coleta, '%Y-%m') IS DISTINCT FROM left(arquivo_origem, 7)
        THEN 'data_fora_do_arquivo'
        WHEN valor_venda IS NULL OR valor_venda <= 0 THEN 'valor_invalido' -- L6
        WHEN unidade IS NULL OR replace(unidade, ' ', '') <> 'R$/LITRO'
        THEN 'unidade_invalida' -- L7
        WHEN municipio IS NULL OR nome IS NULL THEN 'campo_obrigatorio_ausente' -- L8
        WHEN valor_venda < $limpeza_valor_minimo OR valor_venda > $limpeza_valor_maximo
        THEN 'valor_implausivel' -- L9
    END AS motivo
FROM convertido;
