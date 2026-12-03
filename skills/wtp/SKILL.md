---
name: wtp
description: Use ao precisar de um worktree git isolado e servido pelo Apache num projeto PHP desta máquina (por exemplo outserv_agenda ou produto-main), para trabalhar em paralelo com outros agentes, testar uma branch no navegador, ou quando o usuário falar em wtp, worktree, vhost ou "servidor próprio". Nesses projetos substitui git worktree add, EnterWorktree e .claude/worktrees. O usuário aprova o plano antes de qualquer criação ou remoção.
---

# wtp: um worktree, um servidor

O `wtp` cria um git worktree de um projeto PHP e já o deixa servido pelo Apache em
`http://<nome>.<domínio>/`, com `.env` próprio, arquivos de config local copiados e
vhost habilitado. Cada agente tem o seu worktree e a sua URL, sem pisar nos outros.

## Regras

1. **Só pelo wtp.** Em projeto cadastrado no wtp, não crie worktree com
   `git worktree add` nem com a ferramenta de worktree do harness (EnterWorktree,
   `.claude/worktrees/`). Esses worktrees ficam sem `.env`, sem config local e sem
   vhost, e o site responde HTTP 500.
2. **O humano aprova antes.** Nada é criado, removido ou gravado no config sem o
   usuário ver o plano e responder que sim. O `--plan` mostra tudo sem mexer em nada;
   o `--yes` só entra depois do OK. Se o usuário mudar nome, branch, base ou banco,
   gere o plano de novo e mostre de novo.
3. **O código antes do usuário.** O que o wtp não descobrir sozinho (`agent_tasks`,
   warnings que começam com "Agente:") você investiga no código do projeto. Só
   pergunte ao usuário o que o código não mostrar.

## Cuidados

Conte ao usuário, junto com o plano, os que se aplicam ao pedido dele:

- **O banco é compartilhado.** Todos os worktrees usam o banco do `.env` do checkout
  principal. Uma migration rodada numa branch muda o esquema para todos. O plano e o
  `wtp new` avisam quando a branch traz migrations novas; para isolar, use
  `--db <banco>` (o banco precisa existir). Nunca rode `php spark migrate` ou
  `php artisan migrate` no banco compartilhado sem o usuário concordar.
- **`git stash` é compartilhado** entre todos os worktrees de um repositório. Não use.
- **Host errado não dá erro.** Um `*.localhost` sem vhost próprio (nome errado,
  worktree já removido) cai no primeiro vhost do Apache e responde com o código de
  outro site. Um HTTP 200 não prova que você está no worktree certo; o `wtp doctor`
  prova, porque confere de onde vêm os assets.
- **Login por host.** Cada worktree tem cookie de sessão próprio; é preciso logar em
  cada um. Isso é esperado.

## Fluxo

1. **Descubra o projeto** a partir do diretório atual:

   ```bash
   wtp which --json
   ```

   Use o campo `project` nos próximos comandos. `worktree: null` quer dizer que você
   está no checkout principal (ou num worktree feito fora do wtp). Se `worktree` e
   `url` vierem preenchidos, você já está num worktree do wtp: pergunte ao usuário se
   é para usar esse.

   Se der `não pertence a nenhum projeto`, pergunte ao usuário se ele quer cadastrar
   o projeto. Se quiser, mostre primeiro o que seria gravado e só grave depois do OK:

   ```bash
   wtp generate-config --print --json     # mostra; resolva as agent_tasks
   wtp generate-config --json             # grava, depois do OK
   ```

   O wtp descobre o framework cruzando composer.json, arquivo de entrada (`artisan`,
   `spark`) e chave do `.env`, e já conhece CodeIgniter 4 e Laravel. Se vier
   `agent_tasks`, por exemplo sem chave de URL base, leia `.env.example`,
   `config/app.php` ou `app/Config/App.php`, ache a chave e rode de novo com
   `--base-url-key <chave>`.

2. **Proponha nome e branch.** Nome curto, derivado da tarefa (`fix-select2`,
   `rel-horas`): letras minúsculas, dígitos e hífen, até 40 caracteres. Veja os que já
   existem, para não colidir com outro agente:

   ```bash
   wtp ls <projeto> --json
   ```

   Se o nome já existe e não é seu, escolha outro. Nunca reaproveite o worktree de
   outro agente. A branch segue o padrão do projeto (`feat/...`, `fix/...`); a base é
   a main, a não ser que o usuário peça outra (`--from`).

3. **Mostre o plano e espere o OK.**

   ```bash
   wtp new <projeto> <nome> --branch <branch> [--from <base>] [--db <banco>] --plan --json
   ```

   Nada é criado. Se `blockers` vier preenchido, o comando sai com 1: resolva ou
   explique ao usuário, e não siga. Sem bloqueios, mostre ao usuário, com as suas
   palavras mas sem omitir nada:

   ```
   Vou criar um ambiente isolado para <tarefa>:
   - Pasta:  <path>
   - URL:    <url>
   - Branch: <branch>            (nova a partir de origin/main, ou existente)
   - Banco:  <database>          (compartilhado ou isolado)
   - O que será feito: <steps, incluindo o que usa sudo no Apache>
   - Cuidados: <cautions que se aplicam>
   Posso criar?
   ```

   Pare e espere a resposta. Só um "sim" claro autoriza o passo 4.

4. **Execute exatamente o `command` do plano** (é o mesmo comando, com `--yes`):

   ```bash
   wtp new <projeto> <nome> --branch <branch> --yes --json
   ```

   O `--yes` existe porque você não tem terminal para responder ao sudo; ele não
   substitui o OK do usuário no passo 3. Guarde `path`, `url` e `branch` do resultado
   e leia `warnings`: os que começam com "Agente:" são seus; os demais (migrations,
   banco) você repassa ao usuário.

5. **Trabalhe só dentro de `path`.** Rode os comandos com caminho absoluto ou dentro
   de `path` (no Claude Code, `cd <path>` persiste entre chamadas do Bash; no Codex,
   use `path` como workdir). Não edite o checkout principal nem o worktree de outro
   agente.

6. **Teste no servidor do worktree**:

   ```bash
   wtp doctor <projeto> <nome>          # exit 0 = tudo certo
   ```

   O doctor confere `.env` e URL base, arquivos locais, vhost, PHP-FPM, pastas
   graváveis, cache de config do Laravel, HTTP e se os assets vêm do host certo.
   `wtp open <projeto> <nome>` abre o navegador do Windows; use só se o usuário pedir.

7. **Ao terminar**, informe ao usuário `url`, `path` e `branch`. Commit e push seguem
   as regras do projeto (AGENTS.md ou CLAUDE.md dele). Para remover, o mesmo ritual:
   plano, OK e execução, e só quando o usuário pedir.

   ```bash
   wtp rm <projeto> <nome> [--delete-branch] --plan --json   # mostre e espere o OK
   wtp rm <projeto> <nome> [--delete-branch] --yes --json
   ```

   O `rm` recusa quando há alteração não commitada. Num worktree adotado, ele tira só
   o que o wtp pôs (`.env`, arquivos copiados, vhost) e deixa a pasta e a branch.
   `--delete-branch` só apaga uma branch criada pelo wtp e cujos commits já estão na
   base.

## Nunca

- Criar, remover ou gravar config sem o OK do usuário no plano.
- `git stash`.
- Migrations no banco compartilhado sem o usuário concordar.
- Editar ou remover vhost em `/etc/apache2` à mão, nem mexer nos vhosts que não são
  `wtp-*`.
- Consertar `.env`, URL base ou vhost à mão. Rode o mesmo `wtp new` de novo: ele é
  idempotente e completa o que faltou.
- Tocar em `web.config`, que é do servidor de produção (IIS).

## Quando algo dá errado

| Mensagem do wtp | O que fazer |
|---|---|
| `Já existe um worktree em ... que o wtp não criou` | Worktree manual. Proponha ao usuário servir esse mesmo com `wtp adopt <projeto> <nome> --plan`, e siga o ritual |
| `Nome de worktree inválido` | Use só a-z, 0-9 e hífen, sem hífen nas pontas |
| `Branch inválida` | Partes separadas por `/`, sem começar com `-` ou `.`, sem `..` |
| `tem alterações não commitadas; não removi nada` | Mostre ao usuário. Commitar ou descartar é decisão dele (sem stash) |
| `A branch ... tem commits que origin/main não tem` | Worktree e vhost já saíram. Conte ao usuário e rode `wtp rm` sem `--delete-branch` para concluir |
| `configtest falhou; desfiz o vhost` | Outro vhost da máquina está quebrado. Pare e mostre o erro ao usuário |
| doctor com `falha` em HTTP | Leia `sudo tail /var/log/apache2/<host>-error.log` e os logs do app no worktree |

## Referência

```bash
wtp which [dir] [--json]                          # projeto e worktree de um diretório
wtp generate-config [dir] [--print] [--base-url-key k] [--name n] [--json]
wtp ls [projeto] [--json]                         # branch, +/- da main, alterado, URL
wtp new <projeto> <nome> [--branch b] [--from main] [--db banco] [--no-composer] (--plan | --yes) [--json]
wtp adopt <projeto> <nome> (--plan | --yes) [--json]
wtp doctor [projeto] [nome] [--json]
wtp open <projeto> <nome>
wtp rm <projeto> <nome> [--delete-branch] (--plan | --yes) [--json]
```

Código e config do wtp: `~/Projects/worktree-php-manager`, `~/.config/wtp/config.toml`.
