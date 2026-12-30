# AgenticIDE Octopus

Uma sala de controle local e somente leitura para os seus agentes de código.

O AgenticIDE Octopus mostra, numa aba do navegador:

- um **quadro Kanban** do trabalho pedido aos agentes (pedido, rodando, precisa de você, em revisão, pronto, feito);
- uma **lista de sessões** com as sessões de agente que existem na sua máquina e o estado de cada uma.

Além disso, um **maestro** determinístico sugere qual motor deve construir cada ticket e qual deve revisar, e
recusa chamar um ticket de "pronto" enquanto um revisor de outra família de modelo não aprovar exatamente o commit
que foi construído.

> English: see [README.md](README.md). A documentação completa está em inglês.

## O que a v0.1 faz e o que não faz

| A v0.1 faz | A v0.1 não faz |
|---|---|
| Mostra o quadro a partir de tickets em JSON | Rodar, retomar ou parar qualquer agente |
| Lista sessões por adaptadores opcionais | Merge, push, deploy ou envio de mensagens |
| Sugere construtor e revisor por regras regex | Chamar LLM ou API remota |
| Exige revisão cruzada antes de "pronto" | Aceitar POST, PUT, DELETE ou qualquer escrita por HTTP |
| Escuta só em 127.0.0.1 | Escutar na sua rede |

O que executaria trabalho (ações no Kanban, orquestração) está no [roadmap](docs/roadmap.md) e só vem depois de
um daemon aprovador separado, com assinatura de dispositivo. Não está nesta versão.

## Requisitos

Python 3.11 ou mais novo. Só a biblioteca padrão: sem pacotes de terceiros, sem build, sem CDN.

## Começo rápido

```sh
# a partir do seu clone deste repositório
cd agenticide-octopus

# Cria o diretório de estado com dados de demonstração sintéticos
python3 -m maestro init --demo

# Abre o quadro
python3 -m maestro serve
# depois acesse http://127.0.0.1:8787/
```

Para testar sem mexer no seu diretório de estado real:

```sh
MAESTRO_HOME="$(mktemp -d)" python3 -m maestro init --demo
```

## Uso do dia a dia

```sh
python3 -m maestro new "Corrigir arredondamento do total da fatura" --project loja-demo
python3 -m maestro list                      # mostra o id do ticket novo
python3 -m maestro suggest "Fix rounding in invoice totals"   # critical: codex constrói, claude revisa
python3 -m maestro move <id> start --by codex
python3 -m maestro move <id> request_review --sha 1a2b3c4
python3 -m maestro move <id> approve --by claude --sha 1a2b3c4
python3 -m maestro move <id> merge
python3 -m maestro doctor
```

Eventos de revisão: `start`, `ask`, `request_review`, `request_changes`, `approve`, `merge`, `reopen`. Um card só
aparece em **pronto** quando `reviewed_by` está preenchido, é diferente de `built_by`, é de outra família de modelo
e `reviewed_sha` é igual a `sha` (não vazio). Caso contrário, ele fica em **em revisão** com o motivo no card.
A CLI aplica a mesma regra: `approve` sem `--sha` ou sem revisor válido e `merge` sem revisão válida são recusados. A checagem é
declarativa (sistema de honra): o maestro confia nos nomes de motor digitados.

## Configuração

O estado fica fora do código, em `MAESTRO_HOME` (padrão `~/.local/share/agenticide-octopus`, criado com modo 0700):
`config.json`, `routing.json` opcional (substitui a tabela de roteamento padrão) e `tickets/<id>.json`.

Os adaptadores de sessão vêm **desligados**. Para ligar, liste pelo nome em `config.json`:

```json
{"adapters": ["claude_code", "codex"], "port": 8787}
```

Guias (em inglês): [Claude Code](docs/configure-claude.md), [Codex](docs/configure-codex.md),
[escrever um adaptador](docs/write-an-adapter.md).

## Segurança

O servidor escuta só em 127.0.0.1, confere o cabeçalho `Host` contra DNS rebinding, envia CSP estrita
(`default-src 'self'`), não envia CORS, só responde GET e HEAD e renderiza tudo com `textContent`. Arquivos lidos
são tratados como entrada não confiável. Detalhes e como reportar vulnerabilidade em particular:
[SECURITY.md](SECURITY.md).

## Desenvolvimento

```sh
python3 -m unittest discover -s tests
```

Veja [CONTRIBUTING.md](CONTRIBUTING.md): só biblioteca padrão, teste para toda mudança, só dados sintéticos.

## Licença

[Apache License 2.0](LICENSE).
