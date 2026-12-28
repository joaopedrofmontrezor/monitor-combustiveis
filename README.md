# Monitor de Combustíveis

Painel que usa os preços publicados pela ANP para mostrar onde o combustível está caro, onde está barato e quando o etanol compensa.

**Em construção.** A especificação está em [docs/SPEC.md](docs/SPEC.md).

ANP (CSV) → Python → DuckDB → SQL → Parquet → Power BI

## Limites

- A ANP pesquisa uma amostra de postos. Os dados não são em tempo real.
- Preço acima da média não prova abuso.

Fonte: [ANP, série histórica de preços de combustíveis](https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/serie-historica-de-precos-de-combustiveis). Projeto independente, sem vínculo com a ANP.
