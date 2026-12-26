"""Grafo entre repos: quem usa cada método e quem está do outro lado de Kafka, REST e gRPC.

O índice SCIP diz com precisão onde cada classe da biblioteca é usada. O nome do tópico e a rota não
estão no índice, então são lidos do código-fonte no ponto exato que ele indica.
Nome que só existe no ambiente vira `key` nula, e nenhuma ligação é adivinhada.
"""
import contextlib
import os
import re
import sqlite3
import tempfile
from collections import defaultdict, namedtuple

Use = namedtuple("Use", "file line col symbol is_def owner")  # linha e coluna começam em 0
# side: "in" recebe (consumidor, servidor), "out" chama (produtor, cliente)
Endpoint = namedtuple("Endpoint", "repo kind side key owner file line raw")

WEB = "org/springframework/web/"
MAPPING = re.compile(WEB + r"(?:bind/annotation/(Get|Post|Put|Delete|Patch|Request)Mapping"
                           r"|service/annotation/(Get|Post|Put|Delete|Patch|Http)Exchange)#")
FEIGN = "org/springframework/cloud/openfeign/FeignClient#"
URI = re.compile(WEB + r"(?:client/RestClient|reactive/function/client/WebClient)#UriSpec#uri\(")
VERB = re.compile(WEB + r"(?:client/RestClient|reactive/function/client/WebClient)#(get|post|put|delete|patch|method)\(")
REST_TEMPLATE = re.compile(WEB + r"client/RestTemplate#(get|post|put|delete|patch|exchange)\w*\(")
VERB_CONSTANT = re.compile(r".*/(?:RequestMethod|HttpMethod)#([A-Z]+)\.")
LISTENER = "org/springframework/kafka/annotation/KafkaListener#"
SEND = re.compile(r"org/springframework/kafka/core/(?:reactive/Reactive)?Kafka(?:Template|Operations|ProducerTemplate)#send(Default)?\(")
RECORD = re.compile(r"org/apache/kafka/clients/producer/ProducerRecord#`<init>`\(")
STUB = re.compile(r"(.+/\w+)Grpc#\w+Stub#(\w+)\(")
SERVICE = re.compile(r"(.+/\w+)Grpc#(?:AsyncService|\w+ImplBase)#(\w+)\(")


# --- leitura do índice ---

class Project:
    """Um repo indexado: usos, implementações, texto dos arquivos e propriedades do Spring."""

    def __init__(self, name, data, folder, fields):
        self.name, self.uses, self.implements, self.text = name, [], [], {}
        for number, doc in fields(memoryview(data)):
            if number == 2:
                self._document(list(fields(doc)), folder, fields)
        self.properties = read_properties(folder)
        self.at = {(u.file, u.line, u.col): u.symbol for u in self.uses}

    def _document(self, parts, folder, fields):
        file = next(bytes(v).decode() for n, v in parts if n == 1)
        path = folder / file
        self.text[file] = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
        found, scopes = [], []
        for number, part in parts:
            if number == 2:
                occurrence = dict(fields(part))
                symbol = short(occurrence[2])
                if not symbol:
                    continue
                start, _ = span(occurrence, 8, 9, 1, fields)
                is_def = bool(occurrence.get(3, 0) & 1)
                found.append((start, symbol, is_def))
                enclosing = span(occurrence, 10, 11, 7, fields)
                if is_def and enclosing:
                    scopes.append((*enclosing, symbol))
            elif number == 3:
                info = list(fields(part))
                symbol = short(next(v for n, v in info if n == 1))
                for n, relation in info:
                    relation = dict(fields(relation)) if n == 4 else {}
                    if relation.get(3) and symbol:
                        self.implements.append((symbol, short(relation[1])))
        for start, symbol, is_def in found:
            around = [s for s in scopes if s[0] <= start <= s[1] and (s[2] != symbol or not is_def)]
            methods = [s for s in around if s[2].endswith(").")] or around
            owner = max(methods, key=lambda s: s[0])[2] if methods else None
            self.uses.append(Use(file, *start, symbol, is_def, owner))


def short(symbol):
    """Pacote Maven e nome, sem a versão: versões diferentes do mesmo símbolo precisam se encontrar."""
    symbol = bytes(symbol).decode()
    if symbol.startswith("local "):
        return None
    _, _, package, _, name = symbol.split(" ", 4)
    return f"{package} {name}"


def bare(symbol):
    return symbol.split(" ", 1)[1]


def module(file):
    return re.split(r"(?:^|/)src/", file)[0]


def span(occurrence, single, multi, old, fields):
    def numbers(value, size):
        got = dict(fields(value))
        return [got.get(i, 0) for i in range(1, size + 1)]
    if single in occurrence:
        line, a, b = numbers(occurrence[single], 3)
        return (line, a), (line, b)
    if multi in occurrence:
        a, b, c, d = numbers(occurrence[multi], 4)
        return (a, b), (c, d)
    if old in occurrence:  # formato antigo do SCIP: varints em sequência
        values, value, shift = [], 0, 0
        for byte in occurrence[old]:
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                values.append(value)
                value = shift = 0
        end = values[2:] if len(values) == 4 else [values[0], values[2]]
        return tuple(values[:2]), tuple(end)
    return None


# --- propriedades do Spring ---

def read_properties(folder):
    """Por módulo do Maven, só application e bootstrap, sem os arquivos de perfil: o valor de cada ambiente não está no código."""
    modules = defaultdict(dict)
    for path in sorted(folder.glob("**/src/main/resources/*")):
        found = modules[module(path.relative_to(folder).as_posix())]
        if re.fullmatch(r"(application|bootstrap)\.properties", path.name):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if "=" in line and not line.lstrip().startswith(("#", "!")):
                    key, value = line.split("=", 1)
                    found.setdefault(key.strip(), value.strip())
        elif re.fullmatch(r"(application|bootstrap)\.ya?ml", path.name):
            for key, value in read_yaml(path.read_text(encoding="utf-8", errors="replace")):
                found.setdefault(key, value)
    return modules


def read_yaml(text):
    """Pares chave.aninhada e valor simples. shortcut: ignora listas e textos de várias linhas, usar PyYAML se precisar."""
    # só o primeiro documento: os seguintes costumam ser de um perfil
    first = re.split(r"(?m)^---\s*$", re.sub(r"\A\s*---\s*\n", "", text))[0]
    stack = []
    for line in first.splitlines():
        found = re.match(r"( *)([\w.\-\[\]]+):(?:\s+(.*))?$", line)
        if not found:
            continue
        indent, key, value = len(found[1]), found[2], (found[3] or "").strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, key))
        quoted = re.match(r"""(["'])(.*?)\1""", value)
        value = quoted[2] if quoted else re.sub(r"(^|\s)#.*", "", value).strip()
        if value and value[0] not in "|>&*{[":
            yield ".".join(k for _, k in stack), value


def fill(text, properties, depth=0):
    """Troca ${chave:padrão}. Devolve None quando falta valor ou há expressão SpEL."""
    simple = re.fullmatch(r"#\{\s*'(\$\{[^}]*\})'\s*\}", text)
    text = simple[1] if simple else text
    if "#{" in text or depth > 9:
        return None
    while True:
        found = re.search(r"\$\{([^${}:]+)(?::([^${}]*))?\}", text)
        if not found:
            return None if "${" in text else text
        value = properties.get(found[1].strip())
        value = fill(value, properties, depth + 1) if value is not None else found[2]
        if value is None:
            return None
        text = text[:found.start()] + value + text[found.end():]


# --- leitura do código no ponto que o índice indica ---

class Arg:
    """Trecho de código e a posição (linha, coluna) de cada caractere, para achar no índice um nome em qualquer linha."""

    def __init__(self, text, at):
        self.text, self.at = text, at

    def part(self, begin, end=None):
        text = self.text[begin:end]
        begin += len(text) - len(text.lstrip())
        text = text.strip()
        return Arg(text, self.at[begin:begin + len(text)])


def code(lines, line, col):
    """(caractere, posição, está entre aspas) a partir de um ponto, sem os comentários."""
    quote, comment = None, False
    while line < len(lines):
        row = lines[line]
        while col < len(row):
            c = row[col]
            if comment:
                if row.startswith("*/", col):
                    comment = False
                    col += 1
            elif quote:
                yield c, (line, col), True
                if c == "\\" and col + 1 < len(row):
                    col += 1
                    yield row[col], (line, col), True
                elif c == quote:
                    quote = None
            elif row.startswith("//", col):
                break
            elif row.startswith("/*", col):
                comment = True
                col += 1
            else:
                quote = c if c in "\"'" else None
                yield c, (line, col), bool(quote)
            col += 1
        yield " ", (line, len(row)), bool(quote)
        line, col = line + 1, 0


def arguments(lines, line, col):
    """Argumentos entre parênteses do nome que começa neste ponto. Lista vazia se o nome não tem parênteses."""
    name = re.match(r"\w+\s*(<[^()]*>)?\s*", lines[line][col:])
    if not name:
        return []
    depth, args, found = 0, [], []
    for c, at, quoted in code(lines, line, col + name.end()):
        if depth == 0:
            if c == "(":
                depth = 1
            elif not c.isspace():
                return []
        elif depth == 1 and not quoted and c in ",)]}":
            arg = Arg("".join(c for c, _ in found), [at for _, at in found]).part(0)
            if arg.text:
                args.append(arg)
            if c != ",":
                return args
            found = []
        else:
            if not quoted:
                depth += (c in "([{") - (c in ")]}")
            found.append((c, at))
    return []


def elements(arg):
    """Os itens de {a, b}, ou o próprio argumento."""
    if not (arg.text.startswith("{") and arg.text.endswith("}")):
        return [arg]
    inner = arg.part(1, -1)
    return [inner.part(at, at + len(t)) for t, at in split(inner.text, ",") if t.strip()]


def split(text, separator):
    """Divide no separador que está fora de aspas e parênteses. Devolve (pedaço, posição)."""
    out, depth, quote, begin, i = [], 0, None, 0, 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == separator and depth == 0:
            out.append((text[begin:i], begin))
            begin = i + 1
        else:
            depth += (c in "([{") - (c in ")]}")
        i += 1
    return out + [(text[begin:], begin)]


class Reader:
    def __init__(self, projects):
        self.projects = projects
        self.defs = {u.symbol: (p, u) for p in projects for u in p.uses if u.is_def}
        self.reassigned = {u.symbol for p in projects for u in p.uses if not u.is_def and p.text[u.file]
                           and re.match(r"\w+\s*\+?=(?!=)", p.text[u.file][u.line][u.col:])}

    def values(self, project, file, arg, partial=False):
        """Valores de texto de um argumento: um literal, uma constante, uma propriedade ou {a, b}."""
        found = []
        for item in elements(arg):
            listed = re.fullmatch(r"""\"#\{\s*'(\$\{[^}]*\})'\.split\(\s*\\?(['"])([,;])\\?\2\s*\)\s*\}\"""", item.text)
            if listed:  # o split do Java descarta os itens vazios do fim
                topics = fill(listed[1], project.properties[module(file)])
                found += topics.rstrip(listed[3]).split(listed[3]) if topics else [None]
            else:
                found.append(self.value(project, file, item, partial))
        return found

    def verbs(self, project, file, arg):
        """Verbos HTTP de RequestMethod.GET, HttpMethod.GET, "GET" ou {a, b}. None quando só se sabe na execução."""
        found = []
        for item in elements(arg):
            name = re.search(r"\w+$", item.text)
            constant = name and VERB_CONSTANT.fullmatch(project.at.get((file, *item.at[name.start()])) or "")
            found.append(constant[1] if constant else self.value(project, file, item))
        return found

    def value(self, project, file, arg, partial=False, depth=0):
        """partial: em URL, um pedaço desconhecido depois do começo é um parâmetro da rota."""
        if depth > 9:
            return None
        out = ""
        for i, (piece, at) in enumerate(split(arg.text, "+")):
            clean = piece.strip()
            literal = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', clean)
            if literal:
                value = fill(literal[1], project.properties[module(file)])
            elif re.fullmatch(r"[\w.]+", clean):
                last = at + piece.index(clean) + clean.rfind(".") + 1
                value = self.name(project, file, *arg.at[last], clean.split(".")[-1], depth)
            else:
                value = None
            if value is None:
                if not partial or i == 0 and "+" not in arg.text:
                    return None
                value = "" if i == 0 else "{}"
            out += value
        return out

    def name(self, project, file, line, col, name, depth):
        symbol = project.at.get((file, line, col))
        if symbol not in self.defs:  # variável local ou parâmetro: o valor depende de quem chama
            return None
        project, use = self.defs[symbol]
        file, lines = use.file, project.text[use.file]
        if symbol not in self.reassigned:
            found = []
            for c, at, quoted in code(lines, use.line, use.col):
                if c == ";" and not quoted:
                    break
                found.append((c, at))
            rest = Arg("".join(c for c, _ in found), [at for _, at in found])
            equals = re.match(r"\w+\s*=", rest.text)
            if equals:
                return self.value(project, file, rest.part(equals.end()), depth=depth + 1)
        # @Value no campo, ou no parâmetro do construtor com o mesmo nome
        found = re.search(r'@Value\(\s*"([^"]+)"\s*\)\s*(?:(?:private|protected|public|final)\s+)*[\w<>.]+\s+'
                          + re.escape(name) + r"\b", "\n".join(project.text[file]))
        return fill(found[1], project.properties[module(file)]) if found else None


def grpc_service(reader, package, java):
    """Nome do serviço na rede, que pode ser diferente do pacote Java. Vem da constante SERVICE_NAME do código gerado."""
    found = reader.defs.get(f"{package} {java}Grpc#SERVICE_NAME.")
    name = found and reader.name(found[0], *found[1][:3], "SERVICE_NAME", 0)
    # sem o código gerado nestes repos, só a mesma classe da mesma biblioteca é com certeza o mesmo serviço
    return name or f"{package} {java.replace('/', '.')}"


def named(args, *names):
    """Argumento de anotação pelo nome. O argumento sem nome é o `value`."""
    for arg in args:
        found = re.match(r"(\w+)\s*=(?!=)\s*", arg.text)
        if found and found[1] in names:
            return arg.part(found.end())
        if not found and "value" in names:
            return arg
    return None


def route(text):
    """Só o caminho, com {} no lugar de cada parâmetro."""
    text = re.sub(r"^\w+://[^/]*", "", text).split("?")[0]
    text = re.sub(r"\{[^{}]*\}", "{}", text)
    return "/" + "/".join(p for p in text.split("/") if p)


# --- pontos de entrada e saída ---

def endpoints(projects):
    reader, found = Reader(projects), []
    for project in projects:
        lines = project.text
        clients, prefixes, verbs = set(), {}, {}

        def add(kind, side, key, use, raw):
            found.append(Endpoint(project.name, kind, side, key, use.owner, use.file, use.line + 1, raw))

        def args_of(use):
            return arguments(lines[use.file], use.line, use.col)

        def base_of(use):
            settings = project.properties[module(use.file)]
            path = settings.get("server.servlet.context-path") or settings.get("spring.webflux.base-path") or ""
            return fill(path, settings) or ""

        def class_of(use):
            return use.owner[:use.owner.rfind("#") + 1] if use.owner else None

        for use in project.uses:  # anotações de classe primeiro: elas dão o prefixo das rotas
            name = bare(use.symbol)
            if use.owner and use.owner.endswith("#") and (name == FEIGN or MAPPING.fullmatch(name)):
                if name == FEIGN or "Exchange" in name:
                    clients.add(use.owner)
                arg = named(args_of(use), *(("path",) if name == FEIGN else ("value", "path", "url")))
                if arg:
                    prefixes[use.owner] = reader.values(project, use.file, arg)

        for use in sorted(project.uses, key=lambda u: (u.file, u.line, u.col)):
            if use.is_def or not lines.get(use.file):
                continue
            name = bare(use.symbol)
            mapping, stub = MAPPING.fullmatch(name), STUB.match(name)
            if VERB.match(name):
                verb = VERB.match(name)[1].upper()
                args = args_of(use) if verb == "METHOD" else []
                verbs[use.file, use.owner] = reader.verbs(project, use.file, args[0])[0] if args else verb
            if mapping and use.owner and use.owner.endswith(")."):
                args, verb = args_of(use), (mapping[1] or mapping[2]).upper()
                accepted = [verb]
                if verb in ("REQUEST", "HTTP"):
                    method = named(args, "method")
                    # sem o atributo, o servidor aceita qualquer verbo, e o do cliente fica desconhecido
                    accepted = reader.verbs(project, use.file, method) if method else ["*" if verb == "REQUEST" else None]
                client = class_of(use) in clients or mapping[2]
                arg = named(args, "value", "path", "url")
                for prefix in prefixes.get(class_of(use), [""]):
                    for path in reader.values(project, use.file, arg) if arg else [""]:
                        for verb in accepted or ["*"]:
                            known = None not in (prefix, path, verb)
                            key = f"{verb} {route(('' if client else base_of(use)) + '/' + prefix + '/' + path)}" if known else None
                            add("REST", "out" if client else "in", key, use, arg.text if arg else "")
            elif URI.match(name) or REST_TEMPLATE.match(name):
                args, template = args_of(use), REST_TEMPLATE.match(name)
                if not args:
                    continue
                verb = template[1].upper() if template else verbs.get((use.file, use.owner))
                if verb == "EXCHANGE":
                    verb = reader.verbs(project, use.file, args[1])[0] if len(args) > 1 else None
                path = reader.value(project, use.file, args[0], partial=True)
                add("REST", "out", f"{verb} {route(path)}" if verb and path else None, use, args[0].text)
            elif name == LISTENER and use.owner:
                args = args_of(use)
                arg = named(args, "topics")
                for topic in reader.values(project, use.file, arg) if arg else [None]:
                    add("Kafka", "in", topic, use, arg.text if arg else ", ".join(a.text for a in args))
            elif SEND.match(name) or RECORD.match(name):
                args = args_of(use)
                if not args and not name.endswith("sendDefault()."):
                    continue  # referência a método, sem chamada
                if args and re.match(r"new\s+ProducerRecord\b", args[0].text):
                    continue  # o construtor já é contado
                topic = None if "sendDefault" in name else reader.value(project, use.file, args[0])
                add("Kafka", "out", topic, use, args[0].text if args else "tópico padrão")
            elif stub and stub[2] not in ("build", "withDeadlineAfter") and not use.file.endswith("Grpc.java"):
                add("gRPC", "out", f"{grpc_service(reader, use.symbol.split(' ')[0], stub[1])}/{stub[2]}", use, stub[2])
        defined = {u.symbol: u for u in project.uses if u.is_def}
        for symbol, parent in project.implements:
            service, use = SERVICE.match(bare(parent)), defined.get(symbol)
            if service and use and not use.file.endswith("Grpc.java"):
                add("gRPC", "in", f"{grpc_service(reader, parent.split(' ')[0], service[1])}/{service[2]}", use._replace(owner=symbol), service[2])
    return sorted(set(found), key=lambda e: (e.kind, e.key or "", e.side, e.repo, e.file, e.line))


def fits(client, server):
    """Uma rota do cliente cabe na do servidor? Um {} do servidor aceita qualquer valor."""
    (verb, path), (other, pattern) = client.split(" ", 1), server.split(" ", 1)
    a, b = path.split("/"), pattern.split("/")
    return (verb == other or "*" in (verb, other)) and len(a) == len(b) and all(y in (x, "{}") for x, y in zip(a, b))


def links(points):
    """(ligações, avisos). Cada ligação é um par (quem chama ou publica, quem recebe)."""
    known = [p for p in points if p.key]
    servers = defaultdict(list)
    for p in known:
        if p.side == "in":
            servers[p.kind].append(p)
    joined, notes, reached = [], [], set()
    for p in points:
        if not p.key:
            notes.append(("não resolvido", p))
        elif p.side == "out":
            if p.kind == "REST":
                targets = [s for s in servers["REST"] if s.repo != p.repo and fits(p.key, s.key)]
                exact = [s for s in targets if s.key.split(" ", 1)[1] == p.key.split(" ", 1)[1]]
                targets = exact or targets
                if len({s.repo for s in targets}) > 1:  # a mesma rota em dois serviços: o código não diz qual
                    notes.append(("ambíguo", p))
                    continue
            else:
                targets = [s for s in servers[p.kind] if s.key == p.key]
            joined += [(p, s) for s in targets]
            reached.update(targets)
            if not targets:
                notes.append(("sem destino nestes repos", p))
    notes += [("sem origem nestes repos", p) for p in known if p.side == "in" and p not in reached]
    return joined, notes


# --- banco ---

SCHEMA = """
create table uso(repo, arquivo, linha int, simbolo, definicao int, dentro_de);
create table implementa(simbolo, pai);
create table ponto(id integer primary key, repo, tipo, lado, chave, metodo, arquivo, linha int, texto);
create table ligacao(origem int, destino int);
create table aviso(motivo, ponto int);
"""


def save(path, projects):
    points = endpoints(projects)
    joined, notes = links(points)
    number = {p: i for i, p in enumerate(points)}
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, fresh = tempfile.mkstemp(dir=path.parent, suffix=".novo")  # um por comando, para dois não se misturarem
    os.close(handle)
    try:
        with contextlib.closing(sqlite3.connect(fresh)) as db:
            db.executescript(SCHEMA)
            for p in projects:
                db.executemany("insert into uso values(?,?,?,?,?,?)",
                               ((p.name, u.file, u.line + 1, u.symbol, u.is_def, u.owner) for u in p.uses))
                db.executemany("insert into implementa values(?,?)", p.implements)
            db.executemany("insert into ponto values(?,?,?,?,?,?,?,?,?)",
                           ((number[p], p.repo, p.kind, p.side, p.key, p.owner, p.file, p.line, p.raw) for p in points))
            db.executemany("insert into ligacao values(?,?)", ((number[a], number[b]) for a, b in joined))
            db.executemany("insert into aviso values(?,?)", ((why, number[p]) for why, p in notes))
            db.executescript("create index uso_simbolo on uso(simbolo); create index implementa_simbolo on implementa(simbolo);"
                             "create index ponto_metodo on ponto(metodo);")
            db.commit()
        os.replace(fresh, path)  # o grafo antigo só some quando o novo está inteiro
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(fresh)
    return points, joined, notes


def readable(symbol):
    return re.sub(r"\(.*", "", symbol.split("/")[-1]).rstrip("#.").replace("`<init>`", "new")


def find(db, text):
    """Símbolos definidos nos repos que terminam com Classe ou Classe#metodo."""
    wanted = text.replace(".", "#") if "#" not in text else text
    return sorted({s for (s,) in db.execute("select distinct simbolo from uso where definicao")
                   if readable(s) == wanted or readable(s).endswith("#" + wanted)})


def impact(db, start):
    """Quem é afetado por mudar `start`: (distância, repo, arquivo, linha, método, motivo), do mais perto ao mais longe."""
    seen, queue, out = {start}, [(start, 0)], []
    while queue:
        symbol, distance = queue.pop(0)
        steps = [(owner, repo, file, line, "usa") for repo, file, line, owner in db.execute(
            "select repo, arquivo, min(linha), dentro_de from uso where simbolo=? and not definicao "
            "and dentro_de is not null group by repo, arquivo, dentro_de", (symbol,))]
        # quem chama a interface chega na implementação
        for (parent,) in db.execute("select pai from implementa where simbolo=?", (symbol,)).fetchall():
            steps += [(parent, repo, file, line, "define o contrato") for repo, file, line in db.execute(
                "select repo, arquivo, linha from uso where simbolo=? and definicao", (parent,))]
        if not distance:  # mudar o contrato quebra quem o implementa
            steps += [(child, repo, file, line, "implementa") for child, repo, file, line in db.execute(
                "select simbolo, repo, arquivo, linha from implementa join uso using (simbolo) "
                "where pai=? and definicao", (symbol,))]
        # REST e gRPC: mudar o servidor afeta o cliente. Kafka: mudar quem publica afeta quem consome.
        steps += [(m, repo, file, line, f"{kind} {key}") for m, repo, file, line, kind, key in db.execute(
            "select b.metodo, b.repo, b.arquivo, b.linha, b.tipo, b.chave from ponto a "
            "join ligacao l on l.origem=a.id or l.destino=a.id "
            "join ponto b on b.id=case when l.origem=a.id then l.destino else l.origem end "
            "where a.metodo=? and a.lado=case a.tipo when 'Kafka' then 'out' else 'in' end", (symbol,))]
        for owner, repo, file, line, why in steps:
            if owner and owner not in seen and not file.endswith("Grpc.java"):  # código gerado do gRPC
                seen.add(owner)
                out.append((distance + 1, repo, file, line, readable(owner), why))
                if not owner.endswith("#"):  # quem usa a classe não usa, só por isso, o método afetado
                    queue.append((owner, distance + 1))
    return out
