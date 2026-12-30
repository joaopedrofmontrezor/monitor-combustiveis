-- Conferência do relatório de carga. Qualquer diferença gera erro e desfaz a transformação.

-- Todo arquivo carregado está no relatório.
SELECT error('Arquivos fora de modelo.cargas: ' || string_agg(arquivo_origem, ', '))
FROM (
    SELECT DISTINCT arquivo_origem FROM raw.coletas
    EXCEPT
    SELECT arquivo_origem FROM modelo.cargas
    ORDER BY arquivo_origem
)
HAVING count(*) > 0;

-- Em cada arquivo, toda linha tem um destino.
SELECT error('A conta de modelo.cargas não fecha:' || string_agg(
    format(
        E'\n  {}: linhas_uf {}, fora_do_escopo {}, rejeitadas {}, duplicadas {}, aceitas {}',
        arquivo_origem, linhas_uf, fora_do_escopo, rejeitadas, duplicadas, aceitas
    ), '' ORDER BY arquivo_origem
))
FROM modelo.cargas
WHERE linhas_uf <> fora_do_escopo + rejeitadas + duplicadas + aceitas
HAVING count(*) > 0;

-- O total de preços é o total de linhas aceitas.
SELECT error(format(
    'modelo.cargas tem {} linhas aceitas, mas modelo.precos tem {}.', relatorio.total, precos.total
))
FROM (SELECT coalesce(sum(aceitas), 0)::BIGINT AS total FROM modelo.cargas) AS relatorio
CROSS JOIN (SELECT count(*) AS total FROM modelo.precos) AS precos
WHERE relatorio.total <> precos.total;
