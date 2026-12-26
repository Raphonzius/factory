#!/usr/bin/env python3
"""Software factory, etapa 0: confere se a máquina tem o que a factory precisa.

  factory.py check [--repo CAMINHO] [--model NOME]... [--mvn-arg ARG]... [--skip grok|gasto|indice]...
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".factory"))
CODEBURN = "codeburn@0.9.29"
SCIP_JAVA = "0.14.2"
POM = f"""<project><modelVersion>4.0.0</modelVersion>
<groupId>factory</groupId><artifactId>scip</artifactId><version>1</version>
<dependencies><dependency><groupId>org.scip-code</groupId><artifactId>scip-java</artifactId>
<version>{SCIP_JAVA}</version></dependency></dependencies></project>
"""


class Failure(Exception):
    """public pode ser compartilhado; detail pode ter caminho ou nome de projeto."""

    def __init__(self, public, detail=""):
        super().__init__(public)
        self.public, self.detail = public, detail


def run(cmd, timeout, cwd=None):
    exe = shutil.which(cmd[0])
    if not exe:
        raise Failure(f"`{cmd[0]}` não está instalado ou não está no PATH")
    try:
        # stdin fechado: nenhuma ferramenta pode ficar esperando resposta
        return subprocess.run([exe, *cmd[1:]], cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise Failure(f"`{cmd[0]}` não terminou em {timeout} s")


def tail(r, n=1500):
    return (r.stdout + r.stderr).strip()[-n:]


# --- leitura das saídas ---

def read_stream(lines):
    """Lê o streaming-json do grok. Custo ausente é None, nunca zero."""
    out = {"cost": None, "tokens": None, "per_response": 0, "error": None}
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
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

def check_grok(args):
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
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "gasto.json"
        r = run(["npx", "--yes", CODEBURN, "export", "-f", "json", "--provider", "grok",
                 "--from", since, "-o", str(target)], 600)
        if r.returncode or not target.exists():
            raise Failure("o codeburn não gerou o relatório (ele pede Node 22.15 ou mais novo)", tail(r))
        try:
            spend = read_spend(json.loads(target.read_text(encoding="utf-8")))
        except (ValueError, KeyError, IndexError) as e:
            raise Failure("o formato do relatório do codeburn mudou", repr(e))
    if not spend["models"]:
        return "aviso", ["nenhum uso do Grok encontrado em 30 dias"], ""
    money = spend["currency"]
    public = [f"30 dias: {money} {spend['cost']:.2f}"]
    public += [f"modelo {m['model']}: {money} {m['cost']:.2f}, {m['apiCalls']} chamadas, tokens: "
               f"{m['inputTokens']} de entrada, {m['cacheReadTokens']} de cache, {m['outputTokens']} de saída"
               for m in spend["models"]]
    public += [f"tarefa {a['activity']}: {money} {a['cost']:.2f}, {a['turns']} turnos" for a in spend["activity"]]
    return "ok", public, ""


def scip_classpath():
    tool = HOME / "tools" / f"scip-java-{SCIP_JAVA}"
    lib = tool / "lib"
    if not (lib / f"scip-java-{SCIP_JAVA}.jar").exists():
        tool.mkdir(parents=True, exist_ok=True)
        (tool / "pom.xml").write_text(POM, encoding="utf-8")
        r = run(["mvn", "-B", "-q", "dependency:copy-dependencies", "-DoutputDirectory=lib"], 900, cwd=tool)
        if r.returncode:
            raise Failure("o Maven não conseguiu baixar o scip-java", tail(r))
    return str(lib / "*")


def check_indice(args):
    if not args.repo:
        return "aviso", ["não conferido: faltou `--repo`"], ""
    if os.name == "nt":
        raise Failure("o scip-java usa scripts bash; no Windows, rode este comando dentro do WSL")
    repo = Path(args.repo).expanduser().resolve()
    top = run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], 60)
    if top.returncode or Path(top.stdout.strip()).resolve() != repo:
        raise Failure("`--repo` precisa ser a raiz de um repo git", tail(top))
    if not (repo / "pom.xml").exists():
        raise Failure("esta versão só indexa repos Maven, e não há `pom.xml` na raiz")
    java = re.search(r"Java version: ([\w.+-]+)", run(["mvn", "-version"], 60).stdout)
    public = [f"Java usado pelo Maven: {java.group(1) if java else 'não identificado'}"]
    classpath = scip_classpath()
    state = "ok"
    if run(["git", "-C", str(repo), "status", "--porcelain"], 60).stdout.strip():
        public.append("há mudanças não commitadas, que não entraram no índice")
    with tempfile.TemporaryDirectory() as tmp:
        clone, index = Path(tmp) / "repo", Path(tmp) / "index.scip"
        r = run(["git", "clone", "-q", "--no-hardlinks", str(repo), str(clone)], 600)
        if r.returncode:
            raise Failure("não consegui clonar o repo para uma pasta temporária", tail(r))
        r = run(["java", "-cp", classpath, "org.scip_code.scip_java.ScipJava", "index",
                 "--build-tool=maven", "--output", str(index), "--",
                 "-B", "-DskipTests", *args.mvn_arg, "clean", "test-compile"], 1800, cwd=clone)
        # o scip-java pode terminar com código 0 sem gerar o índice
        if r.returncode or not index.exists():
            if r.returncode:
                raise Failure("o índice não foi gerado", tail(r, 4000))
            raise Failure("a compilação passou, mas o índice não foi gerado; o POM pode desligar o `fork` do compilador",
                          tail(r, 4000))
        try:
            indexed = indexed_files(index.read_bytes())
        except ValueError as e:
            raise Failure(str(e))
    listed = run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--name-only", "HEAD"], 60).stdout
    sources = {f for f in listed.split("\0") if f.endswith(".java")
               and not f.endswith(("package-info.java", "module-info.java"))}
    missing = sorted(sources - indexed)
    if not sources - set(missing):
        raise Failure("o índice foi gerado, mas não cobre nenhum arquivo Java do repo")
    public.append(f"{len(sources) - len(missing)} de {len(sources)} arquivos Java no índice")
    detail = ""
    if missing:
        state = "aviso"
        detail = "fora do índice:\n" + "\n".join(missing[:50])
    return state, public, detail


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


def main(argv):
    parser = argparse.ArgumentParser(prog="factory")
    command = parser.add_subparsers(dest="command", required=True).add_parser("check")
    command.add_argument("--repo", help="raiz de um repo Java com Maven")
    command.add_argument("--model", action="append", default=[], help="modelo a testar; pode repetir")
    command.add_argument("--mvn-arg", action="append", default=[], help="argumento extra do Maven, como --mvn-arg=-Pdev")
    command.add_argument("--skip", action="append", default=[], choices=CHECKS)
    return check(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
