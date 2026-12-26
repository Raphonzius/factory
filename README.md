# factory

Analisa e refatora código Java legado com o Grok Build, com prova de que o comportamento não mudou e com limite de gasto por execução.

Em construção. Por enquanto existe a etapa 0, que confere se a máquina tem o que a factory precisa.

## Etapa 0: conferir a máquina

Precisa de Python 3.10, git, Maven ou o `mvnw` do projeto, JDK 17 ou mais novo, Node 22.15 ou mais novo e do comando `grok` já com login. No Windows, rode dentro do WSL, porque o indexador usa scripts bash.

```bash
python3 factory.py check --repo ~/caminho/do/repo
```

| Checagem | O que faz | Passa quando |
|---|---|---|
| `grok` | Lista os modelos e faz uma chamada curta e paga, em uma pasta vazia | A saída traz o custo e o uso de tokens |
| `gasto` | Soma os últimos 30 dias por modelo e por tipo de tarefa, com o [codeburn](https://github.com/getagentseal/codeburn) | O relatório é gerado |
| `indice` | Compila um clone temporário do repo e gera o índice com o [scip-java](https://github.com/scip-code/scip-java) | O índice cobre os arquivos Java |

O `--repo` pode ser uma subpasta do repo git, desde que ela tenha um `pom.xml`. O índice é feito com o mesmo Java que o Maven usa. Se o projeto pede outra versão, escolha com `JAVA_HOME`:

```bash
JAVA_HOME=/caminho/do/jdk-21 python3 factory.py check --repo ~/caminho/do/repo
```

O projeto precisa compilar na máquina. Quando o índice falha, o comando compila de novo sem o scip-java e diz se o problema é do projeto ou do indexador. Projetos Gradle e submódulos do git ainda não funcionam.

Um `aviso` não reprova a etapa, mas pede atenção. Por exemplo, o Grok pode omitir o custo quando o login é por conta, e não por chave de API.

Opções úteis:

- `--model NOME` testa um modelo específico. Pode repetir.
- `--mvn-arg=-Pperfil` passa um argumento ao Maven. Pode repetir.
- `--skip gasto` pula uma checagem.

A compilação roda com as permissões do seu usuário, como um `mvn compile` normal. Use só em repos em que você confia.

### O que sai da máquina

- O seu repo não é alterado, e nenhum código vai para o Grok.
- O script baixa o codeburn do npm e o scip-java do repositório Maven configurado. A compilação baixa as dependências do projeto.
- O codeburn busca preços de modelos na internet. Se você usa o aplicativo do Grok Build, ele também baixa o seu próprio uso com o login do aplicativo. Para impedir isso, defina `CODEBURN_CURSOR_SYNC=0`.
- O arquivo `~/.factory/check/resumo.txt` traz versões, modelos, valores e contagens. Ele não traz caminhos, nomes de projeto nem código. Os erros completos aparecem só no terminal.

## Testes

```bash
python3 -m unittest
```
