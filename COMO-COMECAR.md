# Como começar

Faça os passos 1 a 5 uma vez. Depois, repita o ciclo do passo 6 em cada issue. Os comandos são para o **Git Bash**.

## 1. Extrair o kit

```bash
mkdir -p /d/Arquivos/Documents/dev && cd /d/Arquivos/Documents/dev
unzip ~/Downloads/monitor-combustiveis-kit.zip
cd monitor-combustiveis
ls -A
```

O `ls` precisa mostrar `.claude`, `.gitattributes` e `CLAUDE.md`. Se o zip foi baixado em outra pasta, ajuste o caminho.

## 2. Criar o repositório público

```bash
git init -b main
git add .
git status
```

Confira a lista: são 11 arquivos, nenhum de `data/`. Depois:

```bash
git commit -m "chore: adiciona o kit inicial do projeto"
gh repo create monitor-combustiveis --public --source . --push
```

Este é o único commit direto na `main`.

## 3. Criar as issues e o board

Faça isto **antes de abrir qualquer issue ou PR**, porque as issues se citam pelo número.

```bash
bash scripts/create-issues.sh --dry-run
bash scripts/create-issues.sh
```

O primeiro comando só mostra o que seria criado. O segundo pede confirmação. Se ele parar no meio, rode de novo.

No board, abra **⋯ > Workflows** e confira se "Item closed" está ativo. É ele que move a issue para Done.

## 4. Abrir no Antigravity

1. Abra a pasta `D:\Arquivos\Documents\dev\monitor-combustiveis`.
2. Abra o Claude Code e digite `/issue`. O comando precisa aparecer na lista.
3. Digite `/permissions` e confira se `git commit` e `git push` estão em **Deny**.

O comando `claude` não existir no Git Bash não atrapalha, se você usa o Claude Code pela extensão. O `uv` baixa o Python 3.13 sozinho e não mexe no seu 3.12.

## 5. Proteger a main (depois do merge da issue #2)

O check só aparece na lista depois de rodar uma vez. No GitHub, vá em **Settings > Rules > Rulesets > New branch ruleset**:

- Nome `main`, Enforcement status **Active**
- Target branches: **Include default branch**
- Marque **Restrict deletions** e **Block force pushes**
- Marque **Require a pull request before merging**, com **0** aprovações
- Marque **Require status checks to pass** e adicione `CI`

## 6. Ciclo de cada issue

1. No Claude Code, rode `/clear` e depois `/issue N`.
2. Copie o **plano** e cole no chat do revisor. Ele devolve a resposta pronta.
3. Cole a resposta no Claude Code e espere a **Entrega final**.
4. Cole a entrega no chat do revisor. Ele revisa e passa o roteiro de teste.
5. Teste. Se algo falhar, mande o erro ao revisor.
6. Com tudo certo, faça commit, push e PR:

```bash
git status
git add <arquivos da entrega>
git commit -m "<mensagem da entrega>"
git push -u origin HEAD
gh pr create --title "<título>" --body "<corpo com Closes #N>"
```

7. Espere o CI ficar verde e faça o merge:

```bash
gh pr checks --watch
gh pr merge --squash --delete-branch
git checkout main && git pull
```

O revisor não vê sua máquina. Para ele conferir o código, mande o link do PR ou o resultado de `git diff`.

## Lembretes

- PRs também consomem números. Uma issue criada depois **não** será a #22. Use o número que o GitHub mostrar.
- Comece pela **#1**. A ordem segue as dependências escritas em cada issue.
- Os CSVs ficam só na sua máquina. Se `data/` aparecer no `git status`, pare.
- Feche o Power BI Desktop antes de deixar o Claude Code mexer em `powerbi/`.
