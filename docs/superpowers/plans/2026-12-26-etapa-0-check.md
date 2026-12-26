# Etapa 0, `factory check` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** um comando que confere, na máquina de trabalho, se o Grok informa o custo, quais modelos aceita, quanto foi gasto em 30 dias e se um repo Java gera índice.

**Architecture:** um arquivo Python sem dependências, com uma função por checagem. Cada checagem devolve um estado (`ok`, `aviso`, `falha`), um resumo que pode ser compartilhado e um detalhe que só aparece na máquina.

**Tech Stack:** Python 3.10+ (biblioteca padrão), Grok Build CLI, codeburn 0.9.29, scip-java 0.14.2, Maven.

**Spec:** documento de desenho privado, etapa 0: "Saída do `grok -p`, modelos aceitos, gasto atual e índice de um repo em Java 25. Passa quando o custo aparece na saída e o índice é gerado."

## Global Constraints

- Nada é escrito no repo analisado: a compilação roda em um clone temporário.
- Tudo fica em `~/.factory/`.
- O resumo compartilhável não tem caminho, nome de projeto, comando nem código.
- Subagentes desligados na chamada ao Grok.
- Custo ausente significa "não informado", nunca zero.

## Review Focus

1. Login por conta, em que o Grok não informa custo: avisar e mostrar os tokens.
2. scip-java termina com código 0 e sem índice: falha.
3. Índice gerado que cobre só parte dos arquivos: aviso com a contagem.
4. Ferramenta ausente ou travada: falha só naquela checagem, e as outras seguem.
5. Repo com mudanças não commitadas: continua intacto, e o resumo avisa que elas não entraram.

---

### Task 1: ler as saídas

**Files:** Create `factory.py`, `test_factory.py`

**Interfaces:** Produces
- `read_stream(lines: Iterable[str]) -> dict` com `cost`, `tokens`, `per_response`, `error`
- `read_spend(export: dict) -> dict` com `cost`, `models`, `activity`
- `indexed_files(data: bytes) -> set[str]`

- [x] Testes: custo presente; custo ausente vira `None`; `cost_is_partial` vira `None`; linha que não é JSON é ignorada; `read_spend` não devolve `projects`, `sessions`, `records` nem `shellCommands`; índice truncado levanta `ValueError`.
- [x] Implementar. O `.scip` é protobuf: documentos no campo 2, caminho no campo 1.
- [x] `python3 -m unittest` passa. Commit.

### Task 2: as checagens e o comando

**Files:** Modify `factory.py`, `test_factory.py`; Create `README.md`

**Interfaces:** Produces `factory.py check [--repo PATH] [--model NAME]... [--mvn-arg ARG]... [--skip NAME]...`, com código de saída 1 se algo falhar.

- [x] Testes com executáveis falsos no `PATH`: os cinco casos de Review Focus.
- [x] Implementar as checagens `grok`, `gasto` e `indice`, e gravar `~/.factory/check/resumo.txt`.
- [x] Rodar com scip-java e codeburn reais em um repo Java 25. O `grok` real só existe na máquina de trabalho.
- [ ] Commit e PR.
