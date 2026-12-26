import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import factory

USAGE = '{"type":"usage","usage":{"input_tokens":10}}'
END = {"type": "end", "usage": {"total_tokens": 120}, "total_cost_usd": 0.0123}
EXPORT = {
    "currency": {"code": "USD"}, "summary": [{"cost": 900.5}],
    "periods": [{"models": [{"model": "Grok 4.7", "cost": 900.5, "apiCalls": 7, "inputTokens": 1,
                             "outputTokens": 2, "cacheReadTokens": 3}],
                 "activity": [{"activity": "Refactoring", "cost": 900.5, "turns": 4}]}],
    "projects": [{"project": "SEGREDO"}], "sessions": [{"project": "SEGREDO"}],
    "records": [{"project": "SEGREDO"}], "shellCommands": [{"command": "SEGREDO"}],
}


def field(number, value):
    return bytes([number << 3 | 2, len(value)]) + value


def scip(*paths):
    return b"".join(field(2, field(1, p.encode())) for p in paths)


class Reading(unittest.TestCase):
    def test_temporary_folder_the_tools_cannot_open_is_refused(self):
        self.assertIn("set TEMP=", factory.temp_problem("C:\\Users\\José\\Temp", "nt"))
        self.assertIn("set TEMP=", factory.temp_problem("C:\\Users\\Ana Lima\\Temp", "nt"))
        self.assertIn("TMPDIR", factory.temp_problem("/tmp/com espaco", "posix"))
        self.assertIsNone(factory.temp_problem("/tmp/José", "posix"))
        self.assertIsNone(factory.temp_problem("C:\\Users\\ana\\Temp", "nt"))

    def test_temporary_folder_with_long_and_read_only_paths_is_removed(self):
        with factory.temporary() as tmp:
            deep = factory.long_path(tmp) / ("a" * 100) / ("b" * 100) / ("c" * 100)
            deep.mkdir(parents=True)
            (deep / "x").write_text("")
            (deep / "x").chmod(0o400)
        self.assertFalse(tmp.exists())

    def test_cost_present(self):
        got = factory.read_stream([USAGE, json.dumps(END)])
        self.assertEqual((got["cost"], got["tokens"], got["per_response"]), (0.0123, 120, 1))

    def test_missing_partial_or_incomplete_cost_is_none(self):
        no_cost = {k: v for k, v in END.items() if k != "total_cost_usd"}
        for end in (no_cost, {**END, "cost_is_partial": True}, {**END, "usage_is_incomplete": True}):
            self.assertIsNone(factory.read_stream([json.dumps(end)])["cost"])

    def test_noise_is_ignored(self):
        self.assertEqual(factory.read_stream(["aviso qualquer", "3", json.dumps(END)])["cost"], 0.0123)

    def test_spend_keeps_only_totals(self):
        self.assertNotIn("SEGREDO", json.dumps(factory.read_spend(EXPORT)))

    def test_index(self):
        data = scip("a/A.java", "B.java")
        self.assertEqual(factory.indexed_files(data), {"a/A.java", "B.java"})
        with self.assertRaises(ValueError):
            factory.indexed_files(data[:-1])


@unittest.skipIf(os.name == "nt", "as ferramentas falsas são scripts sh")
class Command(unittest.TestCase):
    """Roda o comando inteiro com ferramentas falsas no PATH."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.home = self.root / "home"
        lib = self.home / "tools" / f"scip-java-{factory.SCIP_JAVA}" / "lib"
        lib.mkdir(parents=True)
        self.scip_jar(lib)
        self.repo = self.root / "SEGREDO"
        self.repo.mkdir()
        for name in ("pom.xml", "A.java", "B.java"):
            (self.repo / name).write_text("class X {}")
        self.git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "x"]):
            subprocess.run(self.git + args, check=True)
        self.jdk = self.root / "jdk"
        (self.jdk / "bin").mkdir(parents=True)
        self.maven()
        self.tool("javac", "exit 0")
        patches = (mock.patch.object(factory, "HOME", self.home),
                   mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def scip_jar(self, lib):
        with zipfile.ZipFile(lib / f"scip-java-{factory.SCIP_JAVA}.jar", "w") as jar:
            jar.writestr("scip-plugin.jar", "")
            jar.writestr("javac-internals.properties", "javac.jvmOptions=\\\n--add-exports=a/b=ALL-UNNAMED,\\\n--add-exports=a/c=ALL-UNNAMED\n")

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def maven(self, build="exit 0", path=None):
        body = (f"""[ "$1" = -version ] && {{ echo 'Java version: 21.0.1, vendor: x, runtime: {self.jdk}'; exit 0; }}\n""" + build)
        self.tool("mvn", body)
        if path:
            (self.bin / "mvn").rename(path)

    def commit(self):
        for args in (["add", "-A"], ["commit", "-q", "-m", "y"]):
            subprocess.run(self.git + args, check=True)

    def grok(self, end):
        self.tool("grok", f"""case "$1" in
--version) echo 'grok 1.0.118';; models) echo 'grok-4.7';;
*) echo '{USAGE}'; echo '{json.dumps(end)}';; esac""")

    def java(self, data):
        (self.root / "fake.scip").write_bytes(data)
        self.tool("java", f'case "$PWD" in *" "*) exit 1;; esac; while [ "$1" != --output ]; do shift; done; echo lixo > A.java; cp "{self.root}/fake.scip" "$2"')

    def check(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = factory.main(["check", *args])
        self.terminal = out.getvalue()
        summary = (self.home / "check" / "resumo.txt").read_text(encoding="utf-8")
        self.assertNotIn("SEGREDO", summary)
        self.assertNotIn(str(self.root), summary)
        return code, summary

    def index(self, *args):
        return self.check("--skip", "grok", "--skip", "gasto", "--repo", str(self.repo), *args)

    def test_grok_ok(self):
        self.grok(END)
        code, summary = self.check("--skip", "gasto", "--skip", "indice")
        self.assertEqual(code, 0)
        self.assertIn("[ok] grok", summary)
        self.assertIn("US$ 0.0123, 120 tokens", summary)

    def agent(self, end, code=0):
        self.tool("agent", f"""case "$1" in --version) echo '2026.09.15-abc';; *) echo '{json.dumps(end)}'; exit {code};; esac""")
        real = factory.shutil.which
        with mock.patch.object(factory.shutil, "which", lambda n, **k: None if n == "grok" else real(n, **k)):
            return self.check("--skip", "gasto", "--skip", "indice")

    def test_agent_stands_in_for_grok(self):
        code, summary = self.agent({"type": "result", "is_error": False,
                                    "usage": {"inputTokens": 3, "outputTokens": 6, "cacheReadTokens": 12635, "cacheWriteTokens": 3136}})
        self.assertEqual(code, 0)
        self.assertIn("[aviso] grok", summary)
        self.assertIn("15780 tokens", summary)

    def test_agent_error_text_stays_on_the_machine(self):
        code, summary = self.agent({"type": "result", "is_error": True, "result": "SEGREDO"}, 1)
        self.assertEqual(code, 1)
        self.assertIn("SEGREDO", self.terminal)

    def test_grok_without_cost_warns(self):
        self.grok({"type": "end", "usage": {"total_tokens": 120}})
        code, summary = self.check("--skip", "gasto", "--skip", "indice")
        self.assertEqual(code, 0)
        self.assertIn("[aviso] grok", summary)
        self.assertIn("custo não informado, 120 tokens", summary)

    def test_grok_error_text_stays_on_the_machine(self):
        self.grok({"type": "error", "message": "SEGREDO bloqueado"})
        code, summary = self.check("--skip", "gasto", "--skip", "indice")
        self.assertEqual(code, 1)
        self.assertIn("SEGREDO bloqueado", self.terminal)

    def test_missing_tool_fails_only_its_check(self):
        real = factory.shutil.which
        self.java(scip("A.java", "B.java"))
        with mock.patch.object(factory.shutil, "which", lambda n, **k: None if n in ("grok", "npx") else real(n, **k)):
            code, summary = self.check("--repo", str(self.repo))
        self.assertEqual(code, 1)
        self.assertIn("[falha] grok", summary)
        self.assertIn("[falha] gasto", summary)
        self.assertIn("[ok] indice", summary)

    def test_hanging_tool(self):
        self.tool("lento", "exec sleep 5")
        with self.assertRaisesRegex(factory.Failure, "não terminou"):
            factory.run(["lento"], 0.2)

    def test_tool_that_does_not_start_fails_only_its_check(self):
        (self.bin / "grok").write_text("#!/SEGREDO/nao-existe\n")
        (self.bin / "grok").chmod(0o755)
        self.java(scip("A.java", "B.java"))
        code, summary = self.check("--skip", "gasto", "--repo", str(self.repo))
        self.assertEqual(code, 1)
        self.assertIn("`grok` está instalado, mas não abre", summary)
        self.assertIn("[ok] indice", summary)

    def test_interrupted_download_is_not_reused(self):
        self.java(scip("A.java", "B.java"))
        tool = self.home / "tools" / f"scip-java-{factory.SCIP_JAVA}"
        shutil.rmtree(tool)
        self.maven("mkdir -p parcial; touch parcial/a.jar; exit 1")
        self.assertIn("não conseguiu baixar", self.index()[1])
        self.assertFalse((tool / "lib").exists())
        self.scip_jar(self.root)
        self.maven(f'touch parcial/b.jar; cp "{self.root}"/scip-java-*.jar parcial/; exit 0')
        self.assertEqual(self.index()[0], 0)
        self.assertTrue((tool / "lib" / "b.jar").exists())

    def test_submodules_are_reported_when_the_build_fails(self):
        (self.repo / ".gitmodules").write_text("")
        self.commit()
        self.tool("java", "exit 1")
        self.maven("exit 1")
        self.assertIn("submódulos", self.index()[1])

    def spend(self, sync="exit 0", used="cursor"):
        (self.root / "used.json").write_text(json.dumps(EXPORT))
        empty = {**EXPORT, "summary": [{"cost": 0}], "periods": [{"models": [], "activity": []}]}
        (self.root / "empty.json").write_text(json.dumps(empty))
        self.tool("npx", f"""case "$*" in *--sync*) touch "{self.root}/synced"; {sync};; *"--provider {used} "*) f=used;; *) f=empty;; esac
while [ "$1" != -o ]; do shift; done; cp "{self.root}/$f.json" "$2\"""")
        return self.check("--skip", "grok", "--skip", "indice")[1]

    def test_spend_of_the_app(self):
        summary = self.spend()
        self.assertIn("[ok] gasto", summary)
        self.assertIn("aplicativo, 30 dias: USD 900.50", summary)
        self.assertNotIn("comando grok", summary)

    def test_spend_of_the_app_without_the_account(self):
        summary = self.spend(sync="echo SEGREDO; exit 1")
        self.assertIn("[aviso] gasto", summary)
        self.assertIn("USD 900.50", summary)
        self.assertIn("import cursor ARQUIVO.csv", summary)
        self.assertIn("SEGREDO", self.terminal)

    def test_spend_of_the_command_needs_no_account(self):
        self.assertIn("[ok] gasto", self.spend(sync="exit 1", used="grok"))

    def test_no_spend(self):
        self.assertIn("nenhum uso do Grok", self.spend(used="nada"))

    def test_account_is_not_read_when_turned_off(self):
        with mock.patch.dict(os.environ, {"CODEBURN_CURSOR_SYNC": "0"}):
            self.assertIn("[aviso] gasto", self.spend())
        self.assertFalse((self.root / "synced").exists())

    def test_missing_grok_says_how_to_install(self):
        with mock.patch.object(factory.shutil, "which", lambda n, **k: None):
            self.assertIn("cli/unified/install", self.check("--skip", "gasto", "--skip", "indice")[1])

    def test_index_success_without_file_fails(self):
        self.tool("java", "exit 0")
        code, summary = self.index()
        self.assertEqual(code, 1)
        self.assertIn("mas o índice não foi gerado", summary)

    def test_scip_uses_the_same_jdk_as_maven(self):
        self.java(scip("A.java", "B.java"))
        (self.bin / "java").rename(self.jdk / "bin" / "java")
        self.tool("java", "exit 1")
        self.assertEqual(self.index()[0], 0)

    def test_project_that_does_not_compile_is_not_blamed_on_scip(self):
        self.tool("java", "exit 1")
        self.maven("echo '[ERROR] SEGREDO.java: cannot find symbol -> [Help 1]'; echo '[ERROR] [Help 1] http'; exit 1")
        code, summary = self.index()
        self.assertEqual(code, 1)
        self.assertIn("não compila com o Java 21.0.1, mesmo sem o scip-java", summary)
        self.assertIn("SEGREDO.java: cannot find symbol", self.terminal)
        self.assertNotIn("[Help 1] http", self.terminal)

    def test_missing_dependency(self):
        self.tool("java", "exit 1")
        self.maven("echo '[ERROR] Could not resolve dependencies for project SEGREDO'; exit 1")
        self.assertIn("não achou uma dependência", self.index()[1])

    def test_scip_failure_on_a_healthy_project(self):
        self.tool("java", "exit 1")
        self.assertIn("o projeto compila, mas o scip-java falhou", self.index()[1])

    def test_project_in_a_subfolder(self):
        sub = self.repo / "SEGREDO api"
        sub.mkdir()
        for name in ("pom.xml", "A.java", "B.java"):
            (self.repo / name).rename(sub / name)
        self.commit()
        self.java(scip("A.java", "B.java"))
        self.assertIn("passe uma delas", self.index()[1])
        self.assertIn("SEGREDO api/pom.xml", self.terminal)
        code, summary = self.check("--skip", "grok", "--skip", "gasto", "--repo", str(sub))
        self.assertEqual(code, 0)
        self.assertIn("2 de 2 arquivos", summary)

    def test_wrapper_is_enough_without_mvn(self):
        self.maven(path=self.repo / "mvnw")
        self.commit()
        self.java(scip("A.java", "B.java"))
        real = factory.shutil.which
        with mock.patch.object(factory.shutil, "which", lambda n, **k: None if n == "mvn" else real(n, **k)):
            self.assertEqual(self.index()[0], 0)

    def test_old_jdk(self):
        self.tool("mvn", f"echo 'Java version: 1.8.0_402, vendor: x, runtime: {self.jdk}/jre'")
        self.assertIn("precisa do 17", self.index()[1])

    def test_repo_without_java(self):
        for name in ("A.java", "B.java"):
            (self.repo / name).unlink()
        self.commit()
        self.assertIn("não há arquivo Java", self.index()[1])

    def test_partial_index_warns(self):
        self.java(scip("A.java"))
        code, summary = self.index()
        self.assertEqual(code, 0)
        self.assertIn("[aviso] indice", summary)
        self.assertIn("1 de 2 arquivos", summary)
        self.assertIn("B.java", self.terminal)

    def test_file_with_only_comments_does_not_count(self):
        (self.repo / "B.java").write_text("/* class B */\n// class B {}\n")
        self.commit()
        self.java(scip("A.java"))
        code, summary = self.index()
        self.assertIn("[ok] indice", summary)
        self.assertIn("1 de 1 arquivos", summary)
        self.assertIn("1 arquivo(s) Java sem código", summary)

    def test_index_of_other_files_fails(self):
        self.java(scip("Outro.java"))
        self.assertEqual(self.index()[0], 1)

    def grafo(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = factory.main(["grafo", str(self.repo)])
        return code, out.getvalue()

    def test_graph_warns_about_files_outside_the_index(self):
        self.java(scip("A.java"))
        code, out = self.grafo()
        self.assertEqual(code, 0)
        self.assertIn("1 de 2 arquivos", out)
        self.assertIn("B.java", out)

    def test_graph_refuses_an_index_of_other_files(self):
        self.java(scip("Outro.java"))
        code, out = self.grafo()
        self.assertEqual(code, 1)
        self.assertIn("não cobre nenhum", out)
        self.assertFalse((factory.HOME / "grafo.db").exists())

    def test_repo_is_untouched_and_pending_changes_are_reported(self):
        self.java(scip("A.java", "B.java"))
        (self.repo / "A.java").write_text("mudança local")
        code, summary = self.index()
        self.assertEqual(code, 0)
        self.assertIn("não commitadas", summary)
        self.assertEqual((self.repo / "A.java").read_text(), "mudança local")
        self.assertEqual(sorted(p.name for p in self.repo.iterdir()), [".git", "A.java", "B.java", "pom.xml"])


if __name__ == "__main__":
    unittest.main()
