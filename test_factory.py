import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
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
        (lib / f"scip-java-{factory.SCIP_JAVA}.jar").touch()
        self.repo = self.root / "SEGREDO"
        self.repo.mkdir()
        for name in ("pom.xml", "A.java", "B.java"):
            (self.repo / name).write_text("x")
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "x"]):
            subprocess.run(git + args, check=True)
        self.tool("mvn", "echo 'Java version: 25.0.1, vendor: x'")
        patches = (mock.patch.object(factory, "HOME", self.home),
                   mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def grok(self, end):
        self.tool("grok", f"""case "$1" in
--version) echo 'grok 1.0.118';; models) echo 'grok-4.7';;
*) echo '{USAGE}'; echo '{json.dumps(end)}';; esac""")

    def java(self, data):
        (self.root / "fake.scip").write_bytes(data)
        self.tool("java", f'while [ "$1" != --output ]; do shift; done; echo lixo > A.java; cp "{self.root}/fake.scip" "$2"')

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
        with mock.patch.object(factory.shutil, "which", lambda n: None if n in ("grok", "npx") else real(n)):
            code, summary = self.check("--repo", str(self.repo))
        self.assertEqual(code, 1)
        self.assertIn("[falha] grok", summary)
        self.assertIn("[falha] gasto", summary)
        self.assertIn("[ok] indice", summary)

    def test_hanging_tool(self):
        self.tool("lento", "exec sleep 5")
        with self.assertRaisesRegex(factory.Failure, "não terminou"):
            factory.run(["lento"], 0.2)

    def test_spend(self):
        (self.root / "export.json").write_text(json.dumps(EXPORT))
        self.tool("npx", f'while [ "$1" != -o ]; do shift; done; cp "{self.root}/export.json" "$2"')
        code, summary = self.check("--skip", "grok", "--skip", "indice")
        self.assertEqual(code, 0)
        self.assertIn("30 dias: USD 900.50", summary)

    def test_index_success_without_file_fails(self):
        self.tool("java", "exit 0")
        code, summary = self.index()
        self.assertEqual(code, 1)
        self.assertIn("mas o índice não foi gerado", summary)

    def test_partial_index_warns(self):
        self.java(scip("A.java"))
        code, summary = self.index()
        self.assertEqual(code, 0)
        self.assertIn("[aviso] indice", summary)
        self.assertIn("1 de 2 arquivos", summary)
        self.assertIn("B.java", self.terminal)

    def test_index_of_other_files_fails(self):
        self.java(scip("Outro.java"))
        self.assertEqual(self.index()[0], 1)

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
