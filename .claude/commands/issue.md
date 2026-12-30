---
description: Começa a trabalhar em uma issue do GitHub seguindo o fluxo do projeto
argument-hint: <número da issue>
---

Vamos trabalhar na issue #$ARGUMENTS.

Siga o fluxo de trabalho do `CLAUDE.md`:

1. Rode `git status`. Se houver alterações pendentes, pare e me avise.
2. `git checkout main && git pull`.
3. Rode `gh issue view $ARGUMENTS` (corpo) e depois `gh issue view $ARGUMENTS --comments` (só os comentários) e leia a issue inteira. Confira se as dependências citadas estão fechadas. Se alguma estiver aberta, pare e me avise.
4. Releia as seções relacionadas em `docs/SPEC.md` e explore o código existente.
5. Me apresente um **plano curto**: abordagem, arquivos a criar/alterar, dependências novas, mudanças no modelo de dados, nome da branch e dúvidas.

**Pare aqui e espere meu ok.**

Depois do ok: crie a branch, implemente só o escopo da issue, registre no SPEC as decisões novas, rode os checks da "Definição de pronto" e termine com a "Entrega final" no formato do `CLAUDE.md`. Não faça add, commit, push nem PR.
