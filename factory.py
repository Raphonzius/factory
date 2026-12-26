#!/usr/bin/env python3
"""Software factory: confere a máquina (check) e monta o grafo entre repos (grafo, impacto).

  factory.py check [--repo CAMINHO] [--model NOME]... [--mvn-arg ARG]... [--skip grok|gasto|indice]...
  factory.py grafo CAMINHO... [--mvn-arg ARG]...
  factory.py impacto Classe#metodo
"""
import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path

import graph

HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".factory"))
CODEBURN = "codeburn@0.9.29"
SCIP_JAVA = "0.14.2"
POM = f"""<project><modelVersion>4.0.0</modelVersion>
<groupId>factory</groupId><artifactId>scip</artifactId><version>1</version>
<dependencies><dependency><groupId>org.scip-code</groupId><artifactId>scip-java</artifactId>
<version>{SCIP_JAVA}</version></dependency></dependencies></project>
"""


INSTALL = {"grok": "\n  o aplicativo do Grok Build não traz esse comando; instale com `"
                   + ("irm https://x.ai/cli/unified/install.ps1 | iex` no PowerShell" if os.name == "nt" else
                      "curl -fsSL https://x.ai/cli/unified/install.sh | bash`")
                   + ",\n  abra um terminal novo e entre com `grok login`"}
# o codeburn 0.9.29 separa o comando `grok` do aplicativo, que se chamava Cursor até novembro de 2026
READERS = {"grok": "comando grok", "cursor": "aplicativo", "cursor-agent": "comando do Cursor"}


class Failure(Exception):
    """public pode ser compartilhado; detail pode ter caminho ou nome de projeto."""

    def __init__(self, public, detail=""):
        super().__init__(public)
        self.public, self.detail = public, detail


def run(cmd, timeout, cwd=None, env=None):
    exe = shutil.which(cmd[0], path=(env or os.environ).get("PATH"))
    if not exe:
        name = Path(cmd[0]).name
        raise Failure(f"`{name}` não está instalado ou não está no PATH" + INSTALL.get(name, ""))
    try:
        # stdin fechado: nenhuma ferramenta pode ficar esperando resposta
        return subprocess.run([exe, *cmd[1:]], cwd=cwd, env=env, timeout=timeout, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise Failure(f"`{Path(cmd[0]).name}` não terminou em {timeout} s")
    except OSError as e:  # por exemplo, um script cujo interpretador foi removido
        raise Failure(f"`{Path(cmd[0]).name}` está instalado, mas não abre", str(e))


def tail(r, n=1500):
    return (r.stdout + r.stderr).strip()[-n:]


# --- leitura das saídas ---

def read_json(line):
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def read_stream(lines):
    """Lê o streaming-json do grok. Custo ausente é None, nunca zero."""
    out = {"cost": None, "tokens": None, "per_response": 0, "error": None}
    for line in lines:
        event = read_json(line)
        kind = event.get("type")
        if kind == "usage":
            out["per_response"] += 1
        elif kind == "error":
            out["error"] = str(event.get("message", "erro sem mensagem"))
        if kind in ("end", "error"):
            out["tokens"] = (event.get("usage") or {}).get("total_tokens")
            if not event.get("cost_is_partial") and not event.get("usage_is_incomplete"):
                out["cost"] = event.get("total_cost_usd")
    return out


def read_spend(export):
    """Guarda só totais por modelo e por tipo de tarefa. O export também traz projetos e comandos."""
    period = export["periods"][0]
    pick = lambda rows, keys: [{k: row.get(k) for k in keys} for row in rows]
    return {
        "currency": export["currency"]["code"],
        "cost": export["summary"][0]["cost"],
        "models": pick(period["models"], ("model", "cost", "apiCalls", "inputTokens",
                                          "outputTokens", "cacheReadTokens")),
        "activity": pick(period["activity"], ("activity", "cost", "turns")),
    }


def fields(data):
    """Campos de uma mensagem protobuf: (número, valor)."""
    pos = 0

    def varint():
        nonlocal pos
        value = shift = 0
        while True:
            if pos >= len(data):
                raise ValueError("índice truncado")
            byte = data[pos]
            pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
            shift += 7

    while pos < len(data):
        key = varint()
        wire = key & 7
        if wire == 0:
            yield key >> 3, varint()
            continue
        if wire not in (1, 2, 5):
            raise ValueError("arquivo não é um índice SCIP")
        size = varint() if wire == 2 else {1: 8, 5: 4}[wire]
        if pos + size > len(data):
            raise ValueError("índice truncado")
        yield key >> 3, data[pos:pos + size]
        pos += size


def indexed_files(data):
    """Caminhos dos documentos de um .scip (Index.documents = 2, Document.relative_path = 1)."""
    return {bytes(value).decode() for number, doc in fields(memoryview(data)) if number == 2
            for n, value in fields(doc) if n == 1}


# --- checagens: devolvem (estado, linhas compartilháveis, detalhe local) ---

def check_agent(args):
    """O comando do Cursor, para quem ainda não tem o `grok`. Ele informa os tokens, mas não o custo."""
    version = run(["agent", "--version"], 60)
    found = re.search(r"\d+\.\d+[\w.-]*", version.stdout)
    public, detail, state = [f"`grok` não instalado; usei o `agent`, versão: {found.group() if found else 'não identificada'}"], "", "aviso"
    for model in args.model or [None]:
        name = model or "modelo padrão"
        with tempfile.TemporaryDirectory() as empty:  # pasta vazia: nenhum código vai no contexto
            r = run(["agent", "-p", "Responda apenas: ok", "--output-format", "json", "--mode", "ask", "--trust",
                     *(["--model", model] if model else [])], 180, cwd=empty)
        end = next((e for e in map(read_json, reversed(r.stdout.splitlines())) if e.get("type") == "result"), {})
        usage = end.get("usage") or {}
        if r.returncode or not end or end.get("is_error"):
            state = "falha"
            public.append(f"{name}: a chamada falhou")
            detail += f"\n{name}:\n{tail(r)}"
        elif not usage:
            public.append(f"{name}: respondeu sem informar tokens")
        else:
            public.append(f"{name}: custo não informado, {sum(v for v in usage.values() if isinstance(v, int))} tokens")
    return state, public, detail


def check_grok(args):
    if not shutil.which("grok") and shutil.which("agent"):
        return check_agent(args)
    public, detail, state = [], "", "ok"
    version = run(["grok", "--version"], 60)
    found = re.search(r"\d+\.\d+[\w.-]*", version.stdout)
    public.append(f"versão: {found.group() if found else 'não identificada'}")
    models = run(["grok", "models"], 60)
    if models.returncode:
        state = "aviso"
        public.append("`grok models` falhou")
    detail += "grok models:\n" + tail(models, 4000)
    for model in args.model or [None]:
        cmd = ["grok", "-p", "Responda apenas: ok", "--output-format", "streaming-json",
               "--no-subagents", "--disable-web-search", "--tools", "read_file",
               "--max-turns", "1", "--no-auto-update"]
        name = model or "modelo padrão"
        with tempfile.TemporaryDirectory() as empty:  # pasta vazia: nenhum código vai no contexto
            r = run(cmd + (["-m", model] if model else []), 180, cwd=empty)
        got = read_stream(r.stdout.splitlines())
        if r.returncode or got["error"]:
            state = "falha"
            public.append(f"{name}: a chamada falhou")
            detail += f"\n{name}:\n{got['error'] or tail(r)}"
        elif got["cost"] is None and got["tokens"] is None:
            state = "falha"
            public.append(f"{name}: respondeu sem informar custo nem tokens")
        else:
            cost = "custo não informado" if got["cost"] is None else f"US$ {got['cost']:.4f}"
            tokens = "tokens não informados" if got["tokens"] is None else f"{got['tokens']} tokens"
            public.append(f"{name}: {cost}, {tokens}, {got['per_response']} aviso(s) de uso durante a execução")
            if state == "ok" and (got["cost"] is None or not got["per_response"]):
                state = "aviso"
    return state, public, detail


def check_gasto(args):
    since = (date.today() - timedelta(days=30)).isoformat()
    codeburn = ["npx", "--yes", CODEBURN]
    public, detail, exact = [], "", False
    if os.environ.get("CODEBURN_CURSOR_SYNC") != "0":
        # o aplicativo quase não guarda tokens no disco; o uso cobrado vem da conta, com o login do próprio aplicativo
        r = run([*codeburn, "import", "cursor", "--sync"], 600)
        exact, detail = r.returncode == 0, "" if r.returncode == 0 else "uso da conta:\n" + tail(r)
    found = {}
    with tempfile.TemporaryDirectory() as tmp:
        for reader in READERS:
            target = Path(tmp) / f"{reader}.json"
            r = run([*codeburn, "export", "-f", "json", "--provider", reader, "--from", since, "-o", str(target)], 600)
            if r.returncode or not target.exists():
                raise Failure("o codeburn não gerou o relatório (ele pede Node 22.15 ou mais novo)", tail(r))
            try:
                spend = read_spend(json.loads(target.read_text(encoding="utf-8")))
            except (ValueError, KeyError, IndexError) as e:
                raise Failure("o formato do relatório do codeburn mudou", repr(e))
            if spend["models"]:
                found[reader] = spend
    for reader, spend in found.items():
        money = spend["currency"]
        public.append(f"{READERS[reader]}, 30 dias: {money} {spend['cost']:.2f}")
        public += [f"  modelo {m['model']}: {money} {m['cost']:.2f}, {m['apiCalls']} chamadas, tokens: "
                   f"{m['inputTokens']} de entrada, {m['cacheReadTokens']} de cache, {m['outputTokens']} de saída"
                   for m in spend["models"]]
        public += [f"  tarefa {a['activity']}: {money} {a['cost']:.2f}, {a['turns']} turnos" for a in spend["activity"]]
    if not found:
        public.append("nenhum uso do Grok encontrado em 30 dias")
    if exact and found or set(found) == {"grok"}:
        return "ok", public, detail
    if not exact:
        public.append("o uso cobrado do aplicativo não foi lido da conta; sem um CSV importado, o valor dele é estimado ou falta")
        public.append(f"para importar, exporte o CSV em cursor.com/dashboard/usage, rode `npx {CODEBURN} import cursor ARQUIVO.csv`")
        public.append("e repita esta checagem")
    return "aviso", public, detail


def scip_classpath(maven):
    tool = HOME / "tools" / f"scip-java-{SCIP_JAVA}"
    lib = tool / "lib"
    if not lib.exists():
        tool.mkdir(parents=True, exist_ok=True)
        (tool / "pom.xml").write_text(POM, encoding="utf-8")
        r = run([maven, "-B", "-q", "dependency:copy-dependencies", "-DoutputDirectory=parcial"], 900, cwd=tool)
        if r.returncode:
            raise Failure("o Maven não conseguiu baixar o scip-java", tail(r))
        (tool / "parcial").rename(lib)  # só vira `lib` quando a cópia terminou
    return lib


def java_of_maven(maven, cwd):
    """Versão do Java que o Maven usa e o ambiente em que o scip-java usa esse mesmo Java."""
    r = run([maven, "-version"], 300, cwd=cwd)
    found = re.search(r"Java version: ([^,\s]+).*?runtime: ([^\n]+)", r.stdout)
    if r.returncode or not found:
        raise Failure("`mvn -version` falhou", tail(r))
    home = Path(found.group(2).strip())
    if home.name == "jre":  # no Java 8, o Maven aponta para a pasta jre dentro do JDK
        home = home.parent
    # o scip-java chama o `javac` do PATH e ignora o JAVA_HOME
    return found.group(1), {**os.environ, "JAVA_HOME": str(home),
                            "PATH": f"{home / 'bin'}{os.pathsep}{os.environ['PATH']}"}


NOISE = r"WARNING:|Picked up|^\[ERROR\] (-> )?\[Help 1\]|Re-run Maven|re-run Maven|For more information"


def build_errors(r, folder):
    """As linhas de erro do Maven, sem repetição e sem o caminho da pasta temporária."""
    text = (r.stdout + r.stderr).replace(f"{folder}{os.sep}", "")
    lines = [l for l in text.splitlines() if re.search(r"\[ERROR\]|\berror:", l)
             and l.strip() != "[ERROR]" and not re.search(NOISE, l)]
    return "\n".join(list(dict.fromkeys(lines))[:30]) or tail(r)


def has_code(path):
    """Falso para arquivo só com comentários, que não gera nada para indexar."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return bool(re.search(r"\b(class|interface|enum|record)\b", re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)))


def explain(r, plain, java):
    """Por que não há índice, comparando com a compilação sem o scip-java."""
    if plain.returncode == 0:
        if r.returncode:
            return "o projeto compila, mas o scip-java falhou"
        return "a compilação passou, mas o índice não foi gerado; o POM pode desligar o `fork` do compilador"
    if re.search(r"Non-resolvable|Could not (resolve|collect) dependencies|could not be resolved", plain.stdout):
        return "o projeto não compila nesta máquina: o Maven não achou uma dependência"
    return f"o projeto não compila com o Java {java}, mesmo sem o scip-java; confira o `JAVA_HOME`"


def scip_env(lib, tmp, project, env):
    """Extrai o plugin do scip-java e cria o comando que entra no lugar do javac. Devolve (comando, ambiente)."""
    with zipfile.ZipFile(lib / f"scip-java-{SCIP_JAVA}.jar") as jar:
        jar.extract("scip-plugin.jar", tmp)
        jvm = re.findall(r"--add-exports=[^,\s\\]+", jar.read("javac-internals.properties").decode())
    script = Path(__file__).resolve().with_name("javac.py")
    if os.name == "nt":
        command, text = tmp / "javac.cmd", f'@"{sys.executable}" "{script}" %*\r\n'
    else:
        command, text = tmp / "javac", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"\n'
    command.write_bytes(text.encode())
    command.chmod(0o755)
    # com barra normal, porque no arquivo de opções do javac a barra invertida é escape
    return command, {**env, "FACTORY_SCIP_TMP": str(tmp), "FACTORY_SCIP_PLUGIN": (tmp / "scip-plugin.jar").as_posix(),
                     "FACTORY_SCIP_SOURCE": project.as_posix(), "FACTORY_SCIP_TARGET": (tmp / "scip").as_posix(),
                     "FACTORY_SCIP_JVM": " ".join(jvm)}


def jars_of_classes(tmp):
    """No Windows, o scip-java 0.14.2 só reconhece de que projeto é uma classe se ela estiver em um jar.

    Faz um jar com os nomes das classes de cada pasta compilada, com o pom.xml do projeto ao lado.
    """
    options = tmp / "scip" / "javacopts.txt"
    lines = [line.strip('"').replace("\\\\", "\\") for line in options.read_text(encoding="utf-8").splitlines()]
    added = []
    for number, folder in enumerate(sorted({b for a, b in zip(lines, lines[1:]) if a == "-d"})):
        folder = Path(folder)
        pom = next((p / "pom.xml" for p in folder.parents if (p / "pom.xml").exists()), None)
        if pom:
            jar = tmp / f"classes-{number}.jar"
            shutil.copy(pom, jar.with_suffix(".pom"))
            with zipfile.ZipFile(jar, "w") as names:
                for file in long_path(folder).rglob("*.class"):
                    names.writestr(file.relative_to(long_path(folder)).as_posix(), "")
            added += ["-classpath", jar.as_posix()]
    with options.open("a", encoding="utf-8") as out:
        out.write("".join(f"{line}\n" for line in added))


def long_path(path):
    """No Windows, o prefixo permite caminhos com mais de 260 letras."""
    return Path(f"\\\\?\\{path}") if os.name == "nt" else path


def temp_problem(path, system):
    # o plugin do scip-java separa as opções por espaço; no Windows, o protoc não abre pastas com acento
    if re.search(r"\s", path) or system == "nt" and not path.isascii():
        fix = "crie C:\\temp e rode antes: set TEMP=C:\\temp& set TMP=C:\\temp" if system == "nt" else "aponte TMPDIR para outra"
        return f"a pasta temporária tem espaço ou acento no caminho; {fix}"
    return None


@contextlib.contextmanager
def temporary():
    """Pasta temporária que some mesmo com os arquivos só de leitura do git e os caminhos longos do Windows."""
    tmp = Path(tempfile.mkdtemp()).resolve()
    problem = temp_problem(str(tmp), os.name)
    if problem:
        tmp.rmdir()
        raise Failure(problem)
    try:
        yield tmp
    finally:
        if os.name == "nt":
            for folder, _, files in os.walk(long_path(tmp)):
                for file in files:
                    os.chmod(os.path.join(folder, file), 0o600)
        try:
            shutil.rmtree(long_path(tmp))
        except OSError as e:
            print(f"não consegui apagar a cópia temporária em {tmp}: {e}")


@contextlib.contextmanager
def indexed(path, mvn_arg, public):
    """Compila um clone temporário e entrega (pasta do projeto, fontes commitadas, conteúdo do índice)."""
    folder = Path(path).expanduser().resolve()
    top = run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"], 60)
    if top.returncode:
        raise Failure("o caminho precisa estar dentro de um repo git", tail(top))
    root = Path(top.stdout.strip()).resolve()
    listed = run(["git", "-C", str(folder), "ls-tree", "-r", "-z", "--name-only", "HEAD"], 60).stdout.split("\0")
    sources = {f for f in listed if f.endswith(".java")
               and not f.endswith(("package-info.java", "module-info.java"))}
    if not sources and not any(f.endswith(".proto") for f in listed):
        raise Failure("não há arquivo Java commitado nessa pasta")
    if "pom.xml" not in listed:
        poms = [f for f in listed if f.endswith("/pom.xml")]
        if poms:
            raise Failure("não há `pom.xml` nessa pasta, mas há em subpastas; passe uma delas",
                          "\n".join(poms[:20]))
        raise Failure("esta versão só indexa projetos Maven, e não há `pom.xml` commitado nessa pasta")
    if run(["git", "-C", str(folder), "status", "--porcelain", "."], 60).stdout.strip():
        public.append("há mudanças não commitadas, que não entraram no índice")
    if (root / ".gitmodules").exists():
        public.append("o repo tem submódulos do git, que não entram na compilação")
    with temporary() as tmp:
        clone, index = tmp / "repo", tmp / "index.scip"
        r = run(["git", "clone", "-q", "--no-hardlinks", "-c", "core.longpaths=true", str(root), str(clone)], 600)
        if r.returncode:
            raise Failure("não consegui clonar o repo para uma pasta temporária", tail(r))
        project = clone
        for part in folder.relative_to(root).parts:  # o scip-java 0.14.2 falha com espaço no caminho
            project = (project / part).rename(project / re.sub(r"\s", "_", part))
        wrapper = project / ("mvnw.cmd" if os.name == "nt" else "mvnw")
        maven = str(wrapper) if os.access(wrapper, os.X_OK) else "mvn"
        java, env = java_of_maven(maven, project)
        if int(java.split(".")[0]) < 17:
            raise Failure(f"o Maven usa o Java {java}, e o scip-java precisa do 17 ou mais novo")
        public.insert(0, f"Java usado pelo Maven: {java}")
        goals = ["-B", "-DskipTests", *mvn_arg, "clean", "test-compile"]
        lib = scip_classpath(maven)
        command, scip = scip_env(lib, tmp, project, env)
        r = run([maven, "-Dmaven.compiler.useIncrementalCompilation=false", "-Dmaven.compiler.compilerId=javac",
                 f"-Dmaven.compiler.executable={command}", "-Dmaven.compiler.fork=true", *goals], 1800, cwd=project, env=scip)
        if os.name == "nt" and (tmp / "scip" / "javacopts.txt").exists():
            jars_of_classes(tmp)
        if r.returncode == 0:
            r = run(["javac", "-proc:none", "-encoding", "UTF-8", "-cp", str(lib / "*"), "-d", str(tmp / "correcao"),
                     str(Path(__file__).resolve().with_name("ScipWriter.java"))], 300, env=env)
        if r.returncode == 0:
            r = run(["java", "-cp", f"{tmp / 'correcao'}{os.pathsep}{lib / '*'}", "org.scip_code.scip_java.ScipJava", "aggregate",
                     "--output", str(index), "--targetroot", str(tmp / "scip")], 900, cwd=project, env=env)
        if r.returncode or not index.exists():
            plain = run([maven, *goals], 1800, cwd=project, env=env)
            raise Failure("\n  ".join([explain(r, plain, java), *public]),
                          build_errors(plain if plain.returncode else r, project))
        yield long_path(project), sources, index.read_bytes()


def coverage(project, sources, data, public):
    """Anota quantas fontes o índice cobre e devolve as que ficaram de fora."""
    try:
        covered = indexed_files(data)
    except ValueError as e:
        raise Failure(str(e))
    missing = sorted(f for f in sources - covered if has_code(project / f))
    empty = len(sources - covered) - len(missing)
    sources = (sources & covered) | set(missing)
    if len(missing) == len(sources):
        raise Failure("o índice foi gerado, mas não cobre nenhum arquivo Java do projeto")
    public.append(f"{len(sources) - len(missing)} de {len(sources)} arquivos Java no índice")
    if empty:
        public.append(f"{empty} arquivo(s) Java sem código, só com comentários, não entraram na conta")
    return missing


def check_indice(args):
    if not args.repo:
        return "aviso", ["não conferido: faltou `--repo`"], ""
    public = []
    with indexed(args.repo, args.mvn_arg, public) as (project, sources, data):
        if not sources:
            raise Failure("não há arquivo Java commitado nessa pasta")
        missing = coverage(project, sources, data, public)
    if missing:
        return "aviso", public, "fora do índice:\n" + "\n".join(missing[:50])
    return "ok", public, ""


CHECKS = {"grok": check_grok, "gasto": check_gasto, "indice": check_indice}


def check(args):
    summary, failed = [], False
    for name, function in CHECKS.items():
        if name in args.skip:
            continue
        print(f"conferindo {name}...", flush=True)
        try:
            state, public, detail = function(args)
        except Failure as e:
            state, public, detail = "falha", [e.public], e.detail
        failed |= state == "falha"
        block = [f"[{state}] {name}"] + [f"  {line}" for line in public]
        summary += block
        print("\n".join(block))
        if detail:
            print("  --- só nesta máquina ---\n  " + detail.replace("\n", "\n  "))
    target = HOME / "check" / "resumo.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(summary) + "\n", encoding="utf-8")
    print(f"\nResumo para compartilhar: {target}")
    return int(failed)


def build_graph(args):
    projects, names = [], set()
    for path in args.repos:
        name = Path(path).expanduser().resolve().name
        if name in names:
            print(f"dois projetos com o nome {name}")
            return 1
        names.add(name)
        print(f"indexando {name}...", flush=True)
        public = []
        try:
            with indexed(path, args.mvn_arg, public) as (project, sources, data):
                missing = coverage(project, sources, data, public) if sources else []  # só com .proto
                projects.append(graph.Project(name, data, project, fields))
        except (Failure, ValueError) as e:  # grafo sem um dos repos daria uma resposta errada
            print(f"{name}: {e}\n{getattr(e, 'detail', '')}\nO grafo não foi alterado.")
            return 1
        for line in public:
            print(f"  {line}")
        if missing:
            print("  AVISO: o grafo não vê o que está nestes arquivos, que ficaram fora do índice:")
            print("\n".join(f"    {f}" for f in missing))
    points, joined, notes = graph.save(HOME / "grafo.db", projects)
    show = lambda p: f"{p.repo} {p.file}:{p.line}"
    print(f"\n{len(points)} pontos de entrada e saída, {len(joined)} ligações")
    for a, b in joined:
        print(f"  {a.kind} {a.key}\n    {show(a)}\n    {show(b)}")
    for reason in ("não resolvido", "ambíguo", "sem destino nestes repos", "sem origem nestes repos"):
        chosen = [p for why, p in notes if why == reason]
        if chosen:
            print(f"\n{reason}: {len(chosen)}")
        for p in chosen:
            print(f"  {p.kind} {p.key or p.raw}  {show(p)}")
    print(f"\nGrafo: {HOME / 'grafo.db'}")
    return 0


def show_impact(args):
    path = HOME / "grafo.db"
    if not path.exists():
        print("ainda não há grafo; rode `factory.py grafo` com os seus repos")
        return 1
    with contextlib.closing(sqlite3.connect(path)) as db:
        symbols = graph.find(db, args.symbol)
        if not symbols:
            print(f"não achei `{args.symbol}` no grafo; use Classe ou Classe#metodo")
            return 1
        for symbol in symbols:
            print(symbol)
            affected = graph.impact(db, symbol)
            for distance, repo, file, line, method, why in affected:
                print(f"{'  ' * distance}{method}  {repo} {file}:{line}  ({why})")
            if not affected:
                print("  ninguém nestes repos usa")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="factory")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("grafo", help="indexa os repos e liga Kafka, REST e gRPC")
    command.add_argument("repos", nargs="+", metavar="CAMINHO")
    command.add_argument("--mvn-arg", action="append", default=[])
    command.set_defaults(run=build_graph)
    command = commands.add_parser("impacto", help="mostra quem é afetado por uma mudança")
    command.add_argument("symbol", metavar="Classe#metodo")
    command.set_defaults(run=show_impact)
    command = commands.add_parser("check", help="confere a máquina")
    command.set_defaults(run=check)
    command.add_argument("--repo", help="pasta de um projeto Maven dentro de um repo git")
    command.add_argument("--model", action="append", default=[], help="modelo a testar; pode repetir")
    command.add_argument("--mvn-arg", action="append", default=[], help="argumento extra do Maven, como --mvn-arg=-Pdev")
    command.add_argument("--skip", action="append", default=[], choices=CHECKS)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # o console do Windows não tem todos os caracteres
    sys.exit(main(sys.argv[1:]))
