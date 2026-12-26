import contextlib
import io
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import factory
import graph
from graph import Endpoint


def point(repo, kind, side, key):
    return Endpoint(repo, kind, side, key, f"{repo} m", "A.java", 1, "")


class Text(unittest.TestCase):
    def args(self, code):
        return [a.text for a in graph.arguments(code.splitlines(), 0, 0)]

    def test_arguments(self):
        self.assertEqual(self.args('send("a, (b)", f(1, 2), \'"\')'), ['"a, (b)"', "f(1, 2)", "'\"'"])
        self.assertEqual(self.args('send(\n  A, // x, y\n  B)'), ["A", "B"])
        self.assertEqual(self.args('send(A /* x, y */, "/*")'), ["A", '"/*"'])
        self.assertEqual(self.args("PostMapping\nvoid criar(String corpo);"), [])

    def test_each_character_keeps_its_place(self):
        lines = ["Listener(topics = {", "  A, // x", '  "p" +', "    B })"]
        (arg,) = graph.arguments(lines, 0, 0)
        for item, name in zip(graph.elements(graph.named([arg], "topics")), "AB"):
            line, col = item.at[item.text.index(name)]
            self.assertEqual(lines[line][col], name)

    def test_split_of_a_property_gives_each_topic(self):
        project = SimpleNamespace(uses=[], text={}, properties={"": {"t": "a,b,,"}})
        topics = lambda code: graph.Reader([]).values(project, "src/A.java", graph.arguments([f"L({code})"], 0, 0)[0])
        self.assertEqual(topics("\"#{'${t}'.split(',')}\""), ["a", "b"])
        self.assertEqual(topics("{\"#{'${x:c;d}'.split(';')}\", \"e\"}"), ["c", "d", "e"])
        for unknown in ("'${t}'.split('b')", "'${x}'.split(',')"):
            self.assertEqual(topics(f'"#{{{unknown}}}"'), [None])

    def test_fill(self):
        values = {"a": "x", "b": "${a}-y", "laço": "${laço}"}
        self.assertEqual(graph.fill("${b}.${c:z}", values), "x-y.z")
        self.assertEqual(graph.fill("#{'${a}'}", values), "x")
        for unknown in ("${c}", "${laço}", "#{bean.topico}"):
            self.assertIsNone(graph.fill(unknown, values))

    def test_yaml_uses_only_the_first_document(self):
        text = "---\na:\n  b: um # nota\n  c: 'x # y'\n  lista:\n    - z\nd: 2\n---\na:\n  b: outro\n"
        self.assertEqual(dict(graph.read_yaml(text)), {"a.b": "um", "a.c": "x # y", "d": "2"})

    def test_properties_do_not_leak_between_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("um", "dois"):
                folder = Path(tmp, name, "src/main/resources")
                folder.mkdir(parents=True)
                (folder / "application.properties").write_text(f"t={name}\n")
            found = graph.read_properties(Path(tmp))
        self.assertEqual((found["um"]["t"], found["dois"]["t"]), ("um", "dois"))
        self.assertEqual(graph.module("dois/src/main/java/A.java"), "dois")

    def test_route(self):
        self.assertEqual(graph.route("http://x:80/a//{id}/b/?q={q}"), "/a/{}/b")


class Links(unittest.TestCase):
    def test_exact_route_wins_over_parameter(self):
        a, b, c = (point("a", "REST", "out", "GET /p/ativas"), point("b", "REST", "in", "GET /p/{}"),
                   point("b", "REST", "in", "GET /p/ativas"))
        self.assertEqual(graph.links([a, b, c])[0], [(a, c)])

    def test_same_route_in_two_services_is_not_guessed(self):
        a = point("a", "REST", "out", "GET /saude")
        joined, notes = graph.links([a, point("b", "REST", "in", "GET /saude"), point("c", "REST", "in", "GET /saude")])
        self.assertEqual(joined, [])
        self.assertIn(("ambíguo", a), notes)

    def test_topic_reaches_every_consumer(self):
        a, b, c = point("a", "Kafka", "out", "t"), point("b", "Kafka", "in", "t"), point("c", "Kafka", "in", "t")
        self.assertEqual(graph.links([a, b, c, point("d", "Kafka", "in", "t-dlt")])[0], [(a, b), (a, c)])

    def test_unknown_key_is_reported(self):
        a = point("a", "Kafka", "out", None)
        self.assertEqual(graph.links([a, point("b", "Kafka", "in", None)])[0], [])


class Save(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "grafo.db")

    def project(self, name, implements=()):
        return SimpleNamespace(name=name, uses=[graph.Use("A.java", 0, 0, f"p {name}#", True, None)], text={"A.java": []},
                               properties={}, at={}, implements=implements)

    def names(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return [n for (n,) in db.execute("select repo from uso")]

    def test_two_builds_at_once_do_not_mix(self):
        class Slow(list):  # outro comando termina enquanto este ainda grava
            def __iter__(inner):
                if inner:
                    inner.clear()
                    graph.save(self.path, [self.project("b")])
                    self.assertEqual(self.names(), ["b"])
                return iter(())
        slow = Slow()
        project = self.project("a")
        with mock.patch.object(graph, "endpoints", lambda projects: []):
            project.implements = slow
            slow.append(1)
            graph.save(self.path, [project])
        self.assertEqual(self.names(), ["a"])
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["grafo.db"])

    def test_failure_keeps_the_previous_graph(self):
        graph.save(self.path, [self.project("a")])
        broken = self.project("b", implements=[("só um valor",)])
        with mock.patch.object(graph, "endpoints", lambda projects: []), self.assertRaises(sqlite3.Error):
            graph.save(self.path, [broken])
        self.assertEqual(self.names(), ["a"])
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["grafo.db"])


@unittest.skipUnless(os.environ.get("FACTORY_E2E"), "FACTORY_E2E=1 compila exemplos/ de verdade (Maven e internet)")
class Examples(unittest.TestCase):
    """Os dois projetos de exemplos/, compilados e indexados com o scip-java."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        repo = Path(tmp.name, "repo")
        shutil.copytree(Path(__file__).parent / "exemplos", repo, ignore=shutil.ignore_patterns("target"))
        for command in (["init", "-q"], ["add", "-A"],
                        ["-c", "user.name=x", "-c", "user.email=x", "-c", "commit.gpgsign=false", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", repo, *command], check=True)
        home = Path(tmp.name, "home")
        home.mkdir()
        if (factory.HOME / "tools").exists():
            (home / "tools").symlink_to(factory.HOME / "tools")
        out = io.StringIO()
        with mock.patch.object(factory, "HOME", home), contextlib.redirect_stdout(out):
            code = factory.main(["grafo", str(repo / "pedidos"), str(repo / "cobranca")])
        assert code == 0, out.getvalue()
        cls.db = sqlite3.connect(home / "grafo.db")
        cls.addClassCleanup(cls.db.close)

    def test_links(self):
        found = {(kind, key, graph.readable(a), graph.readable(b)) for kind, key, a, b in self.db.execute(
            "select a.tipo, a.chave, a.metodo, b.metodo from ligacao join ponto a on a.id=origem join ponto b on b.id=destino")}
        self.assertEqual(found, {
            ("Kafka", "pedido-criado", "Publicador#criado", "Consumidor#criado"),
            ("Kafka", "pedido-cancelado", "Publicador#cancelado", "Consumidor#cancelado"),
            ("Kafka", "pedido-pago", "Publicador#pago", "Consumidor#encerrado"),
            ("Kafka", "pedido-estornado", "Publicador#estornado", "Consumidor#encerrado"),
            ("REST", "POST /api/cobrancas/{}", "CobrancaClient#cobrar", "CobrancaApi#cobrar"),
            ("REST", "GET /api/cobrancas/{}/status", "Consultas#status", "CobrancaApi#status"),
            ("REST", "DELETE /api/cobrancas/{}", "Consultas#estornar", "CobrancaApi#estornar"),
            ("Kafka", "pedido-faturado", "Publicador#faturado", "Consumidor#variasLinhas"),
            ("Kafka", "pedido-enviado", "Publicador#enviado", "Consumidor#variasLinhas"),
            ("Kafka", "pedido-entregue", "Publicador#entregue", "Consumidor#separados"),
            ("REST", "POST /api/cobrancas/remessa", "Consultas#remessaComVerbo", "CobrancaApi#remessa"),
            ("REST", "GET /api/cobrancas/remessa", "Consultas#lerRemessa", "CobrancaApi#remessa"),
            ("REST", "DELETE /api/cobrancas/remessa", "Consultas#apagarRemessa", "CobrancaApi#estornar"),
            ("REST", "POST /api/cobrancas/lote", "LoteClient#enviar", "CobrancaApi#lote"),
            ("REST", "POST /api/cobrancas/lote", "LoteClient#reenviar", "CobrancaApi#lote"),
            ("gRPC", "credito.v1.Credito/consultar", "Consultas#credito", "CreditoService#consultar")})

    def test_each_class_belongs_to_its_project(self):
        (symbol,) = graph.find(self.db, "Calculo")
        self.assertEqual(symbol, "maven/exemplo/cobranca exemplo/cobranca/Calculo#")

    def test_unknown_names_are_listed(self):
        found = {graph.readable(m) for (m,) in self.db.execute(
            "select metodo from aviso join ponto on ponto=id where motivo='não resolvido'")}
        self.assertEqual(found, {"Publicador#escondido", "Publicador#emTempoDeExecucao", "Publicador#mesmoNomeDoCampo",
                                 "Publicador#trocado", "Consumidor#auditoria",
                                 "Consumidor#separadorEstranho", "Consultas#verboDinamico", "LoteClient#semVerbo"})

    def impact(self, name):
        (symbol,) = [s for s in graph.find(self.db, name) if s.endswith(").")]  # há campo com o mesmo nome
        return [(row[0], graph.readable(row[4]) if "/" in row[4] else row[4]) for row in graph.impact(self.db, symbol)]

    def test_impact_crosses_repos(self):
        self.assertEqual(self.impact("Calculo#total"), [
            (1, "CobrancaController#cobrar"), (2, "CobrancaApi#cobrar"), (3, "CobrancaClient#cobrar"), (4, "PedidoService#fechar")])
        self.assertEqual(self.impact("Publicador#criado"), [(1, "PedidoService#fechar"), (1, "Consumidor#criado")])
        self.assertEqual(self.impact("CreditoService#consultar"), [(1, "Consultas#credito"), (2, "PedidoService#fechar")])


if __name__ == "__main__":
    unittest.main()
