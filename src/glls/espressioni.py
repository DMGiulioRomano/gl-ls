"""Le espressioni viste dall'editor: dove si trova il cursore dentro una
stringa ``expr:``, quali nomi l'espressione vede in quel punto, e che cosa
vale un corredo. Serve a completamento e hover; i valori sono di ``manopole``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, NamedTuple, Optional

from . import exprlang, generatori, manopole, yamlpos
from .convert import fmt_num
from .exprlang import CORREDO_KEY
from .yamlpos import Document, KeyPath

DOCUMENTO, GRUPPO, VOCE, LOCALE = "documento", "gruppo", "voce", "let del nodo"

#: Gli elementi di un corredo che si mostrano prima dei puntini.
MAX_MOSTRATI = 16

NOME_RE = re.compile(r"[^\W\d]\w*")
_EXPR_RE = re.compile(
    r"""(?:^|[\s{,.])(?:expr|"expr"|'expr')\s*:\s+(?:(["'])(?P<fra>.*)|(?P<nuda>.*))$""")
#: Sta al posto dell'espressione che si scrive: un nome che nessuno dichiara.
_SEGNO = "__glls_cursore__"


# --- il cursore --------------------------------------------------------------


class Cursore(NamedTuple):
    doc: Document       # il documento, con l'espressione sostituita
    path: KeyPath       # la chiave ``expr``
    prima: str          # l'espressione fino al cursore
    dopo: str           # il resto della riga


def cursore(text: str, line: int, character: int) -> Optional[Cursore]:
    """L'espressione in cui sta il cursore, anche a meta' scrittura.

    Il path lo da' il parser: l'espressione cede il posto a un segno, e si
    cerca dove e' finito. Se la riga non si chiude, la si chiude."""
    righe = text.split("\n")
    if line >= len(righe):
        return None
    prefisso, dopo = righe[line][:character], righe[line][character:]
    m = _ultima_expr(prefisso)
    if m is None:
        return None
    apice = m.group(1)
    prima = m.group("fra") if apice else m.group("nuda")
    testa = prefisso[:len(prefisso) - len(prima) - len(apice or "")]
    aperte = _aperte(testa)
    if apice:
        if apice in prima:
            return None
        fine = dopo.find(apice)
        code = [] if fine < 0 else [dopo[fine + 1:]]
    else:
        # uno scalare senza virgolette: finisce al commento, a ``: `` o, dentro
        # le graffe, alla virgola
        if re.search(r"\s#|:\s|^[|>{\[&*!#]" + (r"|[,{}\[\]]" if aperte else ""),
                     re.sub(r"\w\[[^\]]*\]?", "", prima)):
            return None
        chiusa = re.search(r"[,}]", dopo) if aperte else None
        code = [dopo[chiusa.start():]] if chiusa else [] if aperte else [""]
    for coda in (*code, aperte):
        righe[line] = f'{testa}"{_SEGNO}"{coda}'
        doc = yamlpos.parse("\n".join(righe))
        if doc.syntax_error is None:
            path, dove = doc.path_at(line, len(testa) + 1)
            entry = doc.entry(path)
            if dove == "value" and entry and entry.scalar_raw == _SEGNO:
                return Cursore(doc, path, prima, dopo)
            return None
    return None


def _ultima_expr(prefisso: str) -> Optional["re.Match[str]"]:
    """L'ultimo ``expr:`` della riga: il primo puo' essere di un altro nodo."""
    for inizio in reversed([m.start() for m in re.finditer("expr", prefisso)]):
        m = _EXPR_RE.search(prefisso, max(0, inizio - 2))
        if m:
            return m
    return None


def _aperte(testa: str) -> str:
    """Le parentesi che chiudono quelle rimaste aperte in ``testa``."""
    senza = re.sub(r""""(?:[^"\\]|\\.)*"|'[^']*'""", "", testa)
    pila: List[str] = []
    for c in senza:
        if c in "{[":
            pila.append("}" if c == "{" else "]")
        elif c in "}]" and pila:
            pila.pop()
    return "".join(reversed(pila))


# --- i nomi ------------------------------------------------------------------


@dataclass(frozen=True)
class Nome:
    nome: str
    livello: str
    valore: Any = None
    #: il valore e' quello vero: non un segnaposto
    noto: bool = True
    #: il valore e' quello a riposo, e nel giro qualcosa lo cambia
    a_riposo: bool = False
    #: com'e' dichiarato, e il seed che gli tocca (``None``: non si pesca)
    spec: Any = None
    chiave_seed: Optional[str] = None

    @property
    def corredo(self) -> bool:
        return exprlang.is_corredo(self.spec)


def nomi_visti(doc: Document, path: KeyPath) -> Dict[str, Nome]:
    """I nomi che l'espressione alla chiave ``path`` vede, ``i``/``n`` esclusi.

    Chi vince fra due omonimi e' come al runtime: una manopola iniettata
    dall'esterno sta sopra il ``let`` del nodo, e il ``let`` del nodo sopra i
    fratelli dello stesso blocco."""
    locali = _del_nodo(doc, path)
    if path[0] == "let":
        out = {**_di_documento(doc), **locali}
        return _senza(out, path, 1)
    documento = _di_documento(doc)
    if path[0] != "streams" or len(path) < 3:
        return {**locali, **documento}
    gruppo = _di_gruppo(doc, path[1])
    if path[2] == "let":
        return _senza({**gruppo, **locali, **documento}, path, 3)
    if _nello_spread(path):
        return {**locali, **gruppo, **documento}
    voci = {k: Nome(k, VOCE, noto=False, spec=v)
            for k, v in _voci(doc, path[1]).items() if _leggibile(k)}
    return {**locali, **voci, **gruppo, **documento}


def vede_la_voce(path: KeyPath) -> bool:
    """``i`` e ``n`` valgono qui: in ``spread.let`` e in ``spread.over``."""
    if not _nello_spread(path):
        return False
    dopo = path[1 if path[0] == "spread" else 3:]
    return bool(dopo) and str(dopo[0]).split(".")[0] in ("let", "over")


def _nello_spread(path: KeyPath) -> bool:
    return path[0] == "spread" or (len(path) > 2 and path[0] == "streams"
                                   and path[2] == "spread")


def _leggibile(nome: Any) -> bool:
    return isinstance(nome, str) and NOME_RE.fullmatch(nome) is not None


def _senza(nomi: Dict[str, Nome], path: KeyPath, k: int) -> Dict[str, Nome]:
    """Una manopola non legge se stessa."""
    if len(path) > k and path[k] in nomi and nomi[path[k]].livello != LOCALE:
        nomi = {n: v for n, v in nomi.items() if n != path[k]}
    return nomi


def _del_blocco(blocco: Any, scope: manopole.Manopole, livello: str,
                prefisso: str) -> Dict[str, Nome]:
    if not isinstance(blocco, dict):
        return {}
    out = {}
    for nome, spec in blocco.items():
        if not _leggibile(nome) or nome not in scope.valori:
            continue
        valore = scope.valori[nome]
        # di un corredo si ha il valore anche quando dipende da un nome mosso
        noto = (not manopole.segnaposto(valore) if exprlang.is_corredo(spec)
                else nome not in scope.finte)
        out[nome] = Nome(nome, livello, valore, noto,
                         noto and not scope.note([nome]), spec,
                         f"{prefisso}:let:{nome}")
    return out


def _di_documento(doc: Document) -> Dict[str, Nome]:
    data = doc.data if isinstance(doc.data, dict) else {}
    return _del_blocco(data.get("let"), manopole.di_documento(doc), DOCUMENTO,
                       str(data.get("study_id") or "study"))


def _di_gruppo(doc: Document, stream: Any) -> Dict[str, Nome]:
    return _del_blocco(doc.get(("streams", stream, "let")),
                       manopole.di_gruppo(doc, stream), GRUPPO, str(stream))


def _voci(doc: Document, stream: Any) -> Dict[Any, Any]:
    cfg = doc.get(("streams", stream))
    if not isinstance(cfg, dict) or "spread" not in cfg:
        return {}
    voci = manopole.merged_spread(doc.get(("spread",)), cfg.get("spread")).get("let")
    return voci if isinstance(voci, dict) else {}


def _del_nodo(doc: Document, path: KeyPath) -> Dict[str, Nome]:
    """I ``let`` dei nodi-expr che contengono ``path``, il piu' interno sopra.
    In ``over`` il nodo puo' essere scritto a chiave puntata."""
    out: Dict[str, Nome] = {}
    for k in range(1, len(path)):
        nodo = doc.get(path[:k])
        chiave = path[k]
        if not isinstance(nodo, dict) or not isinstance(chiave, str):
            continue
        stelo, _, ultima = chiave.rpartition(".")
        stelo = stelo and stelo + "."
        if stelo + "expr" not in nodo:
            continue
        let = nodo.get(stelo + "let")
        if not isinstance(let, dict):
            continue
        fuori = path[k + 1] if ultima == "let" and k + 1 < len(path) else None
        for nome, spec in let.items():
            if _leggibile(nome) and nome != fuori:
                out[nome] = del_nodo(nome, spec)
    return out


def del_nodo(nome: str, spec: Any) -> Nome:
    """Una voce del ``let`` di un nodo-expr: il runtime la legge com'e' scritta,
    senza generare niente."""
    noto = exprlang.is_static_value(spec) or (
        exprlang.is_corredo(spec) and isinstance(spec[CORREDO_KEY], list)
        and generatori.corredo_problem(nome, spec) is None)
    return Nome(nome, LOCALE, spec if noto else None, noto, spec=spec)


def dichiarato(doc: Document, path: KeyPath) -> Optional[Nome]:
    """La manopola che la chiave a ``path`` dichiara, o ``None``."""
    nome = path[-1]
    if len(path) == 2 and path[0] == "let":
        return _di_documento(doc).get(nome)
    if len(path) == 4 and path[0] == "streams" and path[2] == "let":
        return _di_gruppo(doc, path[1]).get(nome)
    chiave = path[-2] if len(path) > 1 else None
    if isinstance(chiave, str) and chiave.split(".")[-1] == "let":
        nodo = doc.get(path[:-2])
        if isinstance(nodo, dict) and chiave[:-len("let")] + "expr" in nodo:
            return del_nodo(nome, doc.get(path))
    return None


# --- come si raccontano ------------------------------------------------------


def scheda_corredo(v: Nome) -> str:
    """Un corredo in markdown: gli elementi che suonano, e come si leggono."""
    testa = f"**Corredo `{v.nome}`** ({v.livello})"
    if not v.noto:
        return f"{testa}\n\n{_guaio(v)}"
    elems = exprlang.corredo_values(v.valore)
    n = len(elems)
    righe = [f"{testa} — {_quanti(n)}{_origine(v)}", f"`{_lista(elems)}`"]
    if exprlang.is_cyclic(v.valore):
        righe.append(f"Pattern (`cycle: true`): l'indice si avvolge, "
                     f"`{v.nome}[{n}]` e' di nuovo `{v.nome}[0]`.")
    else:
        righe.append(f"Accordo: un insieme fisso. Indici 0..{n - 1}, o "
                     f"-1..-{n} dalla fine; fuori e' errore.")
    if v.a_riposo:
        righe.append("Sono i valori a riposo: `versions:`, `percorso:` o "
                     "`for_each:` li cambiano.")
    return "\n\n".join(righe)


def dettaglio(v: Nome) -> str:
    """La riga accanto al nome nella lista del completamento."""
    if v.livello == VOCE:
        return "manopola di voce"
    if v.corredo:
        che = "corredo" + (f", {_quanti(len(exprlang.corredo_values(v.valore)))}"
                           if v.noto else "")
    elif isinstance(v.valore, (int, float)) and v.noto:
        che = fmt_num(v.valore)
    elif isinstance(v.valore, (list, dict)):
        che = "envelope"
    else:
        che = "manopola"
    return f"{che} ({v.livello})" + (", a riposo" if v.a_riposo else "")


def _quanti(n: int) -> str:
    return "1 elemento" if n == 1 else f"{n} elementi"


def _lista(elems: list) -> str:
    coda = ", …" if len(elems) > MAX_MOSTRATI else ""
    return "[" + ", ".join(map(fmt_num, elems[:MAX_MOSTRATI])) + coda + "]"


def _origine(v: Nome) -> str:
    dentro = v.spec[CORREDO_KEY]
    if not isinstance(dentro, dict):
        return ""
    for forma in ("ramp", "values"):
        if forma in dentro:
            return f", da `{forma}`"
    seed = dentro.get("seed")
    return (f", pescati col seed `{seed}`" if "seed" in dentro
            else f", pescati col seed di `{v.chiave_seed}`")


def _guaio(v: Nome) -> str:
    """Perche' di un corredo non si hanno i valori."""
    if v.livello == LOCALE:
        return (generatori.corredo_problem(v.nome, v.spec)
                or "Nel `let` di un nodo un corredo non si genera: gli elementi "
                   "vanno scritti, oppure il corredo va nel `let:` di gruppo o "
                   "di documento.")
    try:
        generatori.parse_corredo(v.spec, v.nome, seed=0)
    except ValueError as exc:
        return str(exc)
    return "I valori non si ricavano dal solo documento."
