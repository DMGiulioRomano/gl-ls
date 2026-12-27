"""Parsing YAML con posizioni: dati + tabella ``{key-path -> span}``.

``yaml.safe_load`` scarta i mark; qui il documento viene composto anche come
albero di nodi (``yaml.compose``) e se ne ricava una tabella laterale
``{tupla di chiavi -> Entry}`` con gli span (0-based, stile LSP) di chiave e
valore. Gli indici di lista entrano nel path come interi. Le chiavi duplicate
in una mapping (safe_load tiene l'ultima, silenziosamente) vengono raccolte a
parte per la diagnostica, con lo span della ripetizione e quello della prima
occorrenza (a cui la diagnostica rimanda).

Su errore di sintassi il parse ritorna comunque un ``Document`` con
``syntax_error`` valorizzato e ``data=None``: le feature che possono lavorare
sul testo grezzo (completion) restano operative.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

import yaml

KeyPath = Tuple[Any, ...]


@dataclass(frozen=True)
class Span:
    """Intervallo di testo 0-based (riga, colonna), convenzione LSP."""

    start_line: int
    start_col: int
    end_line: int
    end_col: int

    def contains(self, line: int, col: int) -> bool:
        if (line, col) < (self.start_line, self.start_col):
            return False
        return (line, col) <= (self.end_line, self.end_col)


def node_span(node: yaml.Node) -> Span:
    return Span(
        node.start_mark.line,
        node.start_mark.column,
        node.end_mark.line,
        node.end_mark.column,
    )


@dataclass(frozen=True)
class Entry:
    """Un nodo del documento: chiave (se figlia di mapping) e valore."""

    path: KeyPath
    key_span: Optional[Span]  # None per gli item di lista e per la radice
    value_span: Span
    kind: str  # "mapping" | "sequence" | "scalar"
    scalar_raw: Optional[str] = None  # testo grezzo per gli scalari
    flow: bool = False  # collezione scritta in riga, fra ``{}`` o ``[]``


@dataclass(frozen=True)
class SyntaxIssue:
    message: str
    span: Span


#: Un token del testo: (classe PyYAML, inizio, fine), con (riga, colonna).
Mark = Tuple[type, Tuple[int, int], Tuple[int, int]]


@dataclass
class Document:
    """Il risultato del parse: dati, posizioni, problemi."""

    text: str
    data: Any = None
    entries: Dict[KeyPath, Entry] = field(default_factory=dict)
    # (key-path, span della ripetizione, span della prima occorrenza)
    duplicates: List[Tuple[KeyPath, Span, Span]] = field(default_factory=list)
    syntax_error: Optional[SyntaxIssue] = None
    _tokens: Optional[List[Mark]] = field(default=None, repr=False, compare=False)
    #: le manopole gia' risolte, per livello: le tiene ``manopole.py``
    manopole: Dict[Any, Any] = field(default_factory=dict, repr=False, compare=False)

    # ------------------------------------------------------------------
    def get(self, path: KeyPath, default: Any = None) -> Any:
        """Naviga ``data`` lungo ``path`` (chiavi str, indici int)."""
        cur = self.data
        for part in path:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, (list, tuple)) and isinstance(part, int) and 0 <= part < len(cur):
                cur = cur[part]
            else:
                return default
        return cur

    def entry(self, path: KeyPath) -> Optional[Entry]:
        return self.entries.get(tuple(path))

    def written_span(self, entry: Entry) -> Span:
        """Lo span del valore **com'e' scritto**, dal primo all'ultimo token.

        ``value_span`` viene dai mark del nodo, e chi modifica il testo non
        puo' fidarsene in due casi: una collezione a blocco finisce, per YAML,
        sull'inizio del token seguente (la chiave dopo, oltre righe vuote e
        commenti), e un alias ha i mark dell'ancora a cui punta."""
        span, key = entry.value_span, entry.key_span
        start = (span.start_line, span.start_col)
        end = (span.end_line, span.end_col)
        if self.is_alias(entry):
            for kind, at, to in self.tokens():
                if kind is yaml.AliasToken and at >= (key.end_line, key.end_col):
                    return Span(*at, *to)
        last = end
        for _token, at, to in self.tokens():
            if at >= end:
                break
            last = to
        return Span(*start, *last)

    def tokens(self) -> List[Mark]:
        """I token del testo, letti una volta sola."""
        if self._tokens is None:
            self._tokens = [
                (type(k), (k.start_mark.line, k.start_mark.column),
                 (k.end_mark.line, k.end_mark.column))
                for k in yaml.scan(self.text, Loader=yaml.SafeLoader)]
        return self._tokens

    def is_alias(self, entry: Entry) -> bool:
        """Il valore e' un ``*nome``: i suoi mark, quelli dell'ancora, vengono
        prima della chiave."""
        span, key = entry.value_span, entry.key_span
        return key is not None and ((span.start_line, span.start_col)
                                    < (key.start_line, key.start_col))

    def through_alias(self, path: KeyPath) -> bool:
        """``path`` e' un alias, o sta dentro uno: il suo testo e' quello
        dell'ancora, che serve anche altrove."""
        found = (self.entry(path[:i]) for i in range(1, len(path) + 1))
        return any(e is not None and self.is_alias(e) for e in found)

    def in_flow(self, path: KeyPath) -> bool:
        """La chiave ``path`` e' scritta fra graffe (o quadre), non su righe
        sue."""
        above = (self.entry(path[:i]) for i in range(len(path)))
        return any(e is not None and e.flow for e in above)

    def iter_entries(self) -> Iterator[Entry]:
        return iter(self.entries.values())

    def written_key(self, parent: KeyPath, key: Any) -> Optional[Any]:
        """La chiave ``key`` di ``data`` com'e' scritta sotto ``parent``, o None.

        ``entries`` tiene il testo e ``data`` il valore che YAML ne legge:
        ``1:``, ``on:`` e ``~:`` sono ``1``, ``True`` e ``None``."""
        if self.entry(parent + (key,)) is not None:
            return key
        if isinstance(key, str):
            return None
        for path in self.entries:
            if path and path[:-1] == parent and isinstance(path[-1], str):
                try:
                    read = yaml.safe_load(path[-1])
                except yaml.YAMLError:
                    continue
                if type(read) is type(key) and read == key:
                    return path[-1]
        return None

    def written_path(self, path: KeyPath) -> KeyPath:
        """``path`` con le chiavi com'erano scritte, cioe' come le tiene
        ``entries``. Una chiave che nel testo non si ritrova resta com'e'."""
        out: KeyPath = ()
        for key in path:
            written = self.written_key(out, key)
            out += (key if written is None else written,)
        return out

    # ------------------------------------------------------------------
    def path_at(self, line: int, col: int) -> Tuple[KeyPath, str]:
        """(path, dove) del nodo piu' profondo che contiene la posizione.

        ``dove`` e' ``"key"`` se la posizione cade sulla chiave, ``"value"``
        se cade nel valore, ``""`` se fuori da tutto (path radice).
        """
        best: Tuple[KeyPath, str] = ((), "")
        best_depth = -1
        for e in self.entries.values():
            if e.key_span is not None and e.key_span.contains(line, col):
                if len(e.path) > best_depth:
                    best, best_depth = (e.path, "key"), len(e.path)
        if best_depth >= 0:
            return best
        for e in self.entries.values():
            if e.value_span.contains(line, col) and e.kind == "scalar":
                if len(e.path) > best_depth:
                    best, best_depth = (e.path, "value"), len(e.path)
        if best_depth >= 0:
            return best
        # fallback: container piu' profondo che contiene la posizione
        for e in self.entries.values():
            if e.value_span.contains(line, col):
                if len(e.path) > best_depth:
                    best, best_depth = (e.path, "value"), len(e.path)
        return best


def _walk(node: yaml.Node, path: KeyPath, doc: Document) -> None:
    if isinstance(node, yaml.MappingNode):
        # prima occorrenza di ogni chiave (per rimandare la diagnostica alla
        # riga originale); le ripetizioni successive puntano sempre a questa
        first_seen: Dict[str, Span] = {}
        for key_node, value_node in node.value:
            key = getattr(key_node, "value", None)
            if not isinstance(key, str):
                continue
            kspan = node_span(key_node)
            if key in first_seen:
                doc.duplicates.append((path + (key,), kspan, first_seen[key]))
            else:
                first_seen[key] = kspan
            child = path + (key,)
            doc.entries[child] = Entry(
                path=child,
                key_span=kspan,
                value_span=node_span(value_node),
                kind=_kind(value_node),
                scalar_raw=value_node.value if isinstance(value_node, yaml.ScalarNode) else None,
                flow=_flow(value_node),
            )
            _walk(value_node, child, doc)
    elif isinstance(node, yaml.SequenceNode):
        for i, item in enumerate(node.value):
            child = path + (i,)
            doc.entries[child] = Entry(
                path=child,
                key_span=None,
                value_span=node_span(item),
                kind=_kind(item),
                scalar_raw=item.value if isinstance(item, yaml.ScalarNode) else None,
                flow=_flow(item),
            )
            _walk(item, child, doc)


def _flow(node: yaml.Node) -> bool:
    return isinstance(node, yaml.CollectionNode) and bool(node.flow_style)


def _kind(node: yaml.Node) -> str:
    if isinstance(node, yaml.MappingNode):
        return "mapping"
    if isinstance(node, yaml.SequenceNode):
        return "sequence"
    return "scalar"


def parse(text: str) -> Document:
    """Parse tollerante: dati + posizioni, o ``syntax_error`` valorizzato."""
    doc = Document(text=text)
    try:
        doc.data = yaml.safe_load(text)
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = mark.line if mark else 0
        col = mark.column if mark else 0
        msg = (exc.problem or exc.context or "errore di sintassi YAML").strip()
        doc.data = None
        doc.syntax_error = SyntaxIssue(
            message=f"Sintassi YAML: {msg}",
            span=Span(line, col, line, col + 1),
        )
        return doc
    except yaml.YAMLError as exc:  # pragma: no cover - errori senza mark
        doc.data = None
        doc.syntax_error = SyntaxIssue(
            message=f"Sintassi YAML: {exc}", span=Span(0, 0, 0, 1)
        )
        return doc
    if node is not None:
        root = Entry(path=(), key_span=None, value_span=node_span(node), kind=_kind(node),
                     flow=_flow(node))
        doc.entries[()] = root
        _walk(node, (), doc)
    return doc
