"""Le manopole di ``let:`` coi valori che hanno al runtime.

Documento e gruppo si risolvono come ``granstudies.document_let.resolve_knobs``:
corredi ed envelope generati col loro seed, manopole derivate a fixpoint. Chi
valuta un'espressione ha cosi' numeri veri, e un indice o un conteggio dicono
il giusto.

Non tutto si sa: un valore malformato (gia' segnalato dov'e' scritto), una
manopola di voce, che cambia da voce a voce, un nome che ``versions:``,
``percorso:`` o ``for_each:`` muovono. Quei nomi restano legati — l'espressione
si legge comunque — ma ``crede`` rifiuta gli errori che dipendono da loro.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, Iterator, Mapping

from . import exprlang, for_each as FE, generatori
from .exprlang import CORREDO_KEY, LINEAR_ENV_KEY
from .merged import merged_spread
from .model import GEN_MARKERS, VERSIONS_RESERVED
from .yamlpos import Document, KeyPath

#: Un envelope di cui conta solo che lo sia.
ENV_FINTO = [[0.0, 1.0], [1.0, 1.0]]
_CORREDO_FINTO = {CORREDO_KEY: [1.0]}
_ENV_MARKERS = (*GEN_MARKERS, "range", "points", LINEAR_ENV_KEY)

#: Le chiavi di ``percorso:`` che non sono traiettorie.
PERCORSO_RESERVED = frozenset({"k", "onset", "arco", "passo", "duration"})


def segnaposto(valore: Any) -> bool:
    """Il corredo o l'envelope finto di chi non si e' risolto."""
    return valore is _CORREDO_FINTO or valore is ENV_FINTO


def finto(dichiarato: Any) -> Any:
    """Un segnaposto del tipo di ``dichiarato``, se si legge a colpo d'occhio."""
    return (_CORREDO_FINTO if exprlang.is_corredo(dichiarato)
            else ENV_FINTO if isinstance(dichiarato, list) else 1.0)


@dataclass(frozen=True)
class Manopole:
    """I nomi in scope, e quanto fidarsi di ciascuno."""

    valori: Dict[Any, Any] = field(default_factory=dict)
    #: il valore e' un segnaposto: del nome si sa al piu' il tipo
    finte: FrozenSet[Any] = frozenset()
    #: il valore e' quello a riposo, e qualcosa lo muove
    mosse: FrozenSet[Any] = frozenset()

    def note(self, nomi: Iterable[str]) -> bool:
        """Di tutti i ``nomi`` si conosce il valore."""
        return not (self.finte | self.mosse) & set(nomi)

    def crede(self, exc: ValueError, let: Mapping[Any, Any] = {}) -> bool:
        """``exc`` resta un errore qualunque cosa valgano i nomi non noti."""
        if not isinstance(exc, exprlang.ErroreDiValore):
            return True
        nomi, coda = set(), list(exc.nomi)
        while coda:     # un nome del ``let`` locale vale cio' che legge
            nome = coda.pop()
            if nome not in nomi:
                nomi.add(nome)
                if nome in let:
                    coda += nomi_usati(let[nome])
        return not (self.mosse if exc.di_tipo else self.finte | self.mosse) & nomi

    def con(self, finte: Mapping[Any, Any]) -> "Manopole":
        """Lo scope con altri nomi, tutti segnaposto."""
        return Manopole({**self.valori, **finte}, self.finte | set(finte),
                        self.mosse)


def nomi_usati(node: Any) -> set:
    """I nomi letti da tutte le espressioni di ``node``."""
    return {n for text in exprlang.expr_texts(node)
            for n in exprlang.names_in(text)}


# --- i tre livelli -----------------------------------------------------------


def di_documento(doc: Document) -> Manopole:
    if "" not in doc.manopole:
        data = doc.data if isinstance(doc.data, dict) else {}
        sid = data.get("study_id") or "study"
        patch = _scritte_da_for_each(data, ("let",))
        # ``let:`` si risolve al load, prima che ``versions:`` e ``percorso:``
        # inizino a muovere: una derivata resta al riposo
        doc.manopole[""] = _risolvi(data.get("let"), f"{sid}:let", Manopole(),
                                    patch | _mosse(data), instabili=patch)
    return doc.manopole[""]


def di_gruppo(doc: Document, stream: Any) -> Manopole:
    """Documento e gruppo ``stream``: cio' che lo spread inietta nelle sue
    espressioni, ``spread.n`` compreso."""
    if (stream,) not in doc.manopole:
        qui = ("streams", stream, "let")
        mosse = _scritte_da_for_each(doc.data, qui) | _mosse(doc.data)
        doc.manopole[(stream,)] = _risolvi(doc.get(qui), f"{stream}:let",
                                           di_documento(doc), mosse,
                                           instabili=mosse)
    return doc.manopole[(stream,)]


def di_voce(doc: Document, stream: Any) -> Manopole:
    """Anche le manopole di ``spread.let``: le vedono le espressioni dello
    stream generato, un valore per voce."""
    fuori = di_gruppo(doc, stream)
    cfg = doc.get(("streams", stream))
    if not isinstance(cfg, dict) or "spread" not in cfg:
        return fuori
    return con_voci(fuori, merged_spread(doc.get(("spread",)), cfg.get("spread")))


def con_voci(fuori: Manopole, spread: Any) -> Manopole:
    voci = spread.get("let") if isinstance(spread, dict) else None
    if not isinstance(voci, dict):
        return fuori
    return fuori.con({k: finto(v) for k, v in voci.items()})


def in_scope(doc: Document, path: KeyPath) -> Manopole:
    """Le manopole che un'espressione a ``path``, fuori da ``spread:``, vede."""
    if len(path) >= 2 and path[0] == "streams":
        return di_voce(doc, path[1])
    return di_documento(doc)


# Il runtime inietta le manopole di gruppo nella entry, e **poi** la fonde col
# blocco ``spread:`` globale: un nodo che viene dal globale non le vede, e se ha
# un omonimo nel suo ``let`` usa quello.


def spread_iniettato(doc: Document, spath: KeyPath) -> Any:
    """Lo spread a ``spath``, fuso col globale, con le manopole gia' nei
    ``let`` dei nodi che le ricevono."""
    globale = exprlang.inject(doc.get(("spread",)), di_documento(doc).valori)
    if spath[0] != "streams":
        return globale
    return merged_spread(globale, exprlang.inject(
        doc.get(spath), di_gruppo(doc, spath[1]).valori))


def in_scope_del_nodo(doc: Document, spath: KeyPath, scritto: Any) -> Manopole:
    """Le manopole che vede un nodo dello spread a ``spath``. ``scritto`` e'
    cio' che ne dice la entry, ``None`` se viene tutto dal globale: quelle di
    gruppo entrano solo se le nomina un'espressione scritta li'."""
    documento = di_documento(doc)
    if spath[0] != "streams":
        return documento
    gruppo, nomi = di_gruppo(doc, spath[1]), nomi_usati({"_": scritto})
    return Manopole(
        {**documento.valori,
         **{k: v for k, v in gruppo.valori.items() if k in nomi}},
        documento.finte | gruppo.finte & nomi,
        documento.mosse | gruppo.mosse & nomi)


# --- risoluzione -------------------------------------------------------------


def _risolvi(blocco: Any, prefisso: str, fuori: Manopole,
             mosse: FrozenSet[Any], instabili: FrozenSet[Any]) -> Manopole:
    """Un blocco ``let:`` sopra ``fuori``. ``instabili`` sono le ``mosse`` che
    si portano dietro anche le manopole derivate da loro."""
    if not isinstance(blocco, dict):
        return Manopole(fuori.valori, fuori.finte, fuori.mosse | mosse)
    if fuori.valori:
        blocco = exprlang.inject(blocco, fuori.valori)
    valori: Dict[Any, Any] = {}
    finte = set()
    derivate = {}
    for nome, val in blocco.items():
        if exprlang.is_expr_node(val):
            derivate[nome] = val
            continue
        valori[nome], noto = _valore(nome, val, f"{prefisso}:{nome}")
        if not noto or not fuori.note(nomi_usati(val)):
            finte.add(nome)

    while derivate:
        pronte = [n for n, v in derivate.items()
                  if not exprlang.names_in(v["expr"]) & (set(derivate)
                                                         - set(_let(v)))]
        for nome in pronte or list(derivate):
            node = derivate.pop(nome)
            valori[nome] = 1.0
            if pronte:
                try:
                    text, let = exprlang.parse_expr_node(node)
                    valori[nome] = exprlang.eval_expr(text, {**valori, **let})
                    usati = nomi_usati(node)
                    if fuori.note(usati) and not (finte | instabili) & usati:
                        continue
                except ValueError:
                    pass        # lo dice ``_check_expr_nodes``
            finte.add(nome)
    return Manopole({**fuori.valori, **valori}, fuori.finte | finte,
                    fuori.mosse | mosse)


def _let(node: Dict[str, Any]) -> Dict[Any, Any]:
    let = node.get("let")
    return let if isinstance(let, dict) else {}


def _valore(nome: Any, val: Any, chiave_seed: str) -> tuple:
    """``(valore, noto)`` di una manopola che non e' derivata."""
    seed = generatori.stable_seed(chiave_seed)
    if exprlang.is_corredo(val):
        try:
            return generatori.parse_corredo(val, nome, seed=seed), True
        except ValueError:
            return _CORREDO_FINTO, False
    if isinstance(val, dict) and LINEAR_ENV_KEY in val:
        try:
            val = generatori.expand_env(val, seed=seed, path=str(nome))
        except (ValueError, TypeError, LookupError, ArithmeticError,
                AttributeError):
            return ENV_FINTO, False
    if exprlang.is_static_value(val):
        return val, True
    env = isinstance(val, list) or (
        isinstance(val, dict) and any(k in val for k in _ENV_MARKERS))
    return (ENV_FINTO if env else 1.0), False


# --- chi muove le manopole ---------------------------------------------------


def _mosse(data: Any) -> FrozenSet[Any]:
    """I nomi che ``versions:`` e ``percorso:`` iniettano. Uno in piu' costa un
    silenzio, non un errore."""
    out: set = set()
    if isinstance(data, dict):
        versions, percorso = data.get("versions"), data.get("percorso")
        if isinstance(versions, dict):
            _nomi_versions({k: v for k, v in versions.items()
                            if k not in VERSIONS_RESERVED}, out)
        if isinstance(percorso, dict):
            out |= set(percorso) - PERCORSO_RESERVED
    return frozenset(out)


def _scritte_da_for_each(data: Any, blocco: KeyPath) -> FrozenSet[Any]:
    """Le manopole di ``blocco`` che una combinazione di ``for_each:`` scrive."""
    nodo: Any = data
    for k in blocco:
        nodo = nodo.get(k) if isinstance(nodo, dict) else None
    if not isinstance(nodo, dict):
        return frozenset()
    prefisso = ".".join(map(str, blocco))
    return frozenset(nome for nome in nodo
                     if scrive_for_each(data, f"{prefisso}.{nome}"))


def _nomi_versions(node: Dict[Any, Any], out: set) -> None:
    for k, v in node.items():
        out.add(k)
        if (isinstance(v, dict) and not exprlang.is_corredo(v)
                and not any(mk in v for mk in GEN_MARKERS)):
            _nomi_versions(v, out)


def scrive_for_each(data: Dict[Any, Any], path: str) -> bool:
    """Una combinazione di ``for_each:`` scrive ``path``, o lo contiene."""
    return any(FE.overlap(p, path) for p in scritti_da_for_each(data))


def scritti_da_for_each(data: Dict[Any, Any]) -> Iterator[str]:
    """I path puntati che le combinazioni di ``for_each:`` scrivono."""
    assi = data.get(FE.BLOCK)
    if not isinstance(assi, dict):
        return
    for asse, cfg in assi.items():
        bundles = cfg.values() if FE.axis_form(cfg) == "states" else ({asse: None},)
        for b in bundles:
            if isinstance(b, dict):
                yield from map(str, b)
