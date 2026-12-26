# factory

Analisa e refatora código Java legado com o Grok Build, com prova de que o comportamento não mudou e com limite de gasto por execução.

Em construção. Já existem a etapa 0, que confere se a máquina tem o que a factory precisa, e o grafo entre repos.

## Etapa 0: conferir a máquina

Precisa de Python 3.10, git, Maven ou o `mvnw` do projeto, JDK 17 ou mais novo, Node 22.15 ou mais novo e do comando `grok` já com login. Funciona no Windows, no Linux e no WSL. O macOS ainda não foi testado.

```bash
python3 factory.py check --repo ~/caminho/do/repo
```

No Windows, use `python` no lugar de `python3`. Se o `grok` ou o `agent` só existe no WSL, rode essa checagem por lá, a partir da mesma pasta:

```bat
python factory.py check --repo C:\caminho\do\repo --skip grok
wsl bash -lic "python3 factory.py check --skip gasto --skip indice"
```

| Checagem | O que faz | Passa quando |
|---|---|---|
| `grok` | Lista os modelos e faz uma chamada curta e paga, em uma pasta vazia | A saída traz o custo e o uso de tokens. Sem o `grok`, usa o `agent`, o comando do Cursor, que não informa o custo e por isso sempre dá `aviso` |
| `gasto` | Soma os últimos 30 dias do aplicativo e do comando, por modelo e por tipo de tarefa, com o [codeburn](https://github.com/getagentseal/codeburn) | O relatório traz o uso cobrado |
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
- O codeburn busca preços de modelos na internet. Se você usa o aplicativo do Grok Build, que se chamava Cursor, ele também baixa de cursor.com o seu próprio uso, com o login que o aplicativo guardou. Para impedir isso, defina `CODEBURN_CURSOR_SYNC=0`. Nesse caso, ou se o login não puder ser lido, importe o CSV do seu painel com `npx codeburn@0.9.29 import cursor ARQUIVO.csv`.
- O arquivo `~/.factory/check/resumo.txt` traz versões, modelos, valores e contagens. Ele não traz caminhos, nomes de projeto nem código. Os erros completos aparecem só no terminal.

## Grafo entre repos

Junta os índices de vários projetos em um só banco e liga quem chama a quem responde, por Kafka, REST e gRPC.

```bash
python3 factory.py grafo ~/repos/pedidos ~/repos/cobranca
python3 factory.py impacto Calculo#total
```

No Windows, a pasta temporária não pode ter espaço nem acento no caminho, o que acontece quando o nome de usuário tem. Nesse caso, a factory para e mostra como apontar para outra pasta.

O primeiro comando compila cada projeto em um clone temporário e grava `~/.factory/grafo.db`, em SQLite. Passe sempre todos os repos, porque o grafo é refeito do zero. Se um deles falhar, o grafo anterior fica como estava. Se um repo usa a biblioteca de outro, instale a biblioteca antes com `mvn install`. Se os contratos gRPC ficam em um repo próprio, passe esse repo também, porque é dele que sai o nome do serviço.

O segundo comando mostra quem é afetado por uma mudança, inclusive em outro repo:

```
CobrancaController#cobrar  cobranca .../CobrancaController.java:11  (usa)
  CobrancaApi#cobrar  cobranca .../CobrancaApi.java:14  (define o contrato)
    CobrancaClient#cobrar  pedidos .../CobrancaClient.java:10  (REST POST /api/cobrancas/{})
      PedidoService#fechar  pedidos .../PedidoService.java:16  (usa)
```

| Tipo | Quem chama | Quem responde | Liga quando |
|---|---|---|---|
| Kafka | `KafkaTemplate`, `ProducerRecord` | `@KafkaListener` | O nome do tópico é igual |
| REST | Feign, `@HttpExchange`, `RestClient`, `WebClient`, `RestTemplate` | Anotações do Spring MVC | O verbo e o caminho batem, em repos diferentes |
| gRPC | Os stubs gerados | As classes que estendem o `ImplBase` | O serviço do contrato (`package` e `service` do `.proto`) e o método são os mesmos |

O nome do tópico e da rota pode estar em um texto, em uma constante ou no `application.yml` e `application.properties`. Nomes que só existem no ambiente aparecem em `não resolvido`, e nunca são adivinhados. O comando também lista o que ficou sem destino ou sem origem nesses repos.

O que o grafo ainda não vê:

- Spring Cloud Stream, `@SendTo` e listeners por `topicPattern`.
- O endereço do serviço. Se dois repos têm a mesma rota, a chamada aparece como `ambíguo`. Se só um tem, ele é ligado, mesmo que a chamada vá para outro sistema.
- Valores trocados por perfil (`application-prod.yml`) ou por variável de ambiente. Vale o valor do arquivo principal ou o padrão escrito no código.
- Chamadas por reflexão ou montadas em tempo de execução.

## Testes

```bash
python3 -m unittest
FACTORY_E2E=1 python3 -m unittest test_graph.Examples
```

O segundo comando compila os dois projetos de `exemplos/` e confere cada ligação. Ele precisa de Maven, JDK 21 ou mais novo e internet.
