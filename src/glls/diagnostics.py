"""Diagnostica di ``study.yml``: le regole di granstudies + engine, a editor.

Ogni check rispecchia una regola reale del runtime (``study_spec``,
``value_generators``, ``x_strategies``, bounds engine): l'obiettivo e' vedere
nell'editor lo stesso errore che darebbe ``make sweep``/``make stack``, prima
di lanciarlo. I quick fix viaggiano nel campo ``data`` della diagnostica e
vengono materializzati da ``actions.py``.
"""
from __future__ import annotations

import copy
import difflib
import itertools
import math
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from lsprotocol import types

from . import engine_info as EI
from .convert import as_num as _num
from . import (codes, engine_expr as EX, envelope_form as FORM, exprlang,
               for_each as FE, generatori, manopole, schema)
from .exprlang import sorted_keys
from .manopole import Manopole
from .merged import (
    DYNAMIC,
    StreamView,
    deep_merge as _deep_merge,
    merged_spread as _merged_spread,
    stream_views,
)
from .model import (
    AXES_RESERVED,
    GEN_MARKERS,
    STACK_RESERVED,
    VERSIONS_RESERVED,
    StudyModel,
    expand_over_items,
    has_compact_frame,
    is_bp_group,
    is_compact_env,
    is_n_env,
    looks_like_bp_group,
    n_env_values,
    over_items,
    ramp_count,
    split_spread_over_key,
)
from .yamlpos import Document, KeyPath, Span

SOURCE = "gl-ls"

_WALK_ALLOWED = frozenset({"base", "range", "seed", "unit", "distribution", "drift"})
_SPREAD_MARKERS = ("values", "ramp", "base", "expr")
MAX_WALK_POINTS = 10_000
#: Le voci di uno spread di cui si valutano le espressioni, a ogni tasto.
MAX_VOCI = 256


def _rng(span: Span) -> types.Range:
    return types.Range(
        start=types.Position(line=span.start_line, character=span.start_col),
        end=types.Position(line=span.end_line, character=span.end_col),
    )


def _range_for(doc: Document, path: KeyPath, prefer_value: bool = False) -> types.Range:
    e = doc.entry(doc.written_path(path))
    if e is None and path[:1] == ("streams",) and path[2:3] == ("spread",):
        # viene dal blocco ``spread:`` globale: sta sullo stream che lo eredita
        e = doc.entry(doc.written_path(path[:3]))
        prefer_value = False
    if e is None:
        return types.Range(start=types.Position(0, 0), end=types.Position(0, 1))
    if prefer_value or e.key_span is None:
        return _rng(e.value_span)
    return _rng(e.key_span)


def _suggest(name: Any, options: Sequence[Any]) -> Optional[str]:
    """Il nome piu' vicino, fra quelli scritti come testo: un nome che YAML ha
    letto come numero, booleano, null o data non e' il refuso di un altro."""
    if not isinstance(name, str):
        return None
    close = difflib.get_close_matches(
        name, [o for o in options if isinstance(o, str)], n=1, cutoff=0.6)
    return close[0] if close else None


def _written_fix(doc: Document, data: Optional[dict]) -> Optional[dict]:
    """``data`` coi path del quick fix scritti come nel testo.

    ``actions.py`` li cerca fra le posizioni, che tengono il testo delle
    chiavi; e ``data`` viaggia in JSON, dove una chiave ``date`` non passa e si
    porta via tutta la pubblicazione."""
    fix = data.get("fix") if data else None
    if not isinstance(fix, dict):
        return data
    paths = {k: list(doc.written_path(tuple(fix[k])))
             for k in ("path", "sweep") if k in fix}
    return {**data, "fix": {**fix, **paths}} if paths else data


#: Errori che stanno su un valore e non ne giudicano la forma: dicono un'altra
#: cosa, e non esonerano ``_report_form`` dal guardarla.
_NOT_ABOUT_FORM = frozenset({"out-of-bounds", "let-unreferenced", "let-shadow"})


class Bag:
    def __init__(self, doc: Document):
        self.doc = doc
        self.items: List[types.Diagnostic] = []
        self._error_paths: List[KeyPath] = []

    def detto(self, message: str) -> bool:
        return any(d.message == message for d in self.items)

    def has_error_at(self, path: KeyPath, root: KeyPath) -> bool:
        """Dentro il valore ``root`` c'e' gia' un errore su ``path``, su cio' che
        lo contiene o su cio' che contiene. Quelli di ``_NOT_ABOUT_FORM`` non
        contano."""
        n = len(root)
        return any(q[:n] == root and (q[:len(path)] == path or path[:len(q)] == q)
                   for q in self._error_paths)

    def add(
        self,
        path: KeyPath,
        message: str,
        severity: types.DiagnosticSeverity = types.DiagnosticSeverity.Error,
        code: str = "",
        data: Optional[dict] = None,
        prefer_value: bool = False,
        span: Optional[Span] = None,
    ) -> None:
        rng = _rng(span) if span else _range_for(self.doc, path, prefer_value)
        if (severity == types.DiagnosticSeverity.Error
                and code not in _NOT_ABOUT_FORM):
            self._error_paths.append(tuple(path))
        self.items.append(
            types.Diagnostic(
                range=rng,
                message=message,
                severity=severity,
                source=SOURCE,
                code=code or None,
                data=_written_fix(self.doc, data),
            )
        )


# ---------------------------------------------------------------------------


def collect(doc: Document, m: StudyModel) -> List[types.Diagnostic]:
    bag = Bag(doc)
    if doc.syntax_error is not None:
        bag.add((), doc.syntax_error.message, span=doc.syntax_error.span,
                code="yaml-syntax")
        return bag.items
    if not isinstance(doc.data, dict):
        return bag.items

    for path, span, first in doc.duplicates:
        bag.add(path,
                f"Chiave duplicata '{path[-1]}': gia' definita a riga "
                f"{first.start_line + 1}. YAML tiene solo l'ultima occorrenza, "
                "quindi le righe sopra sono ignorate silenziosamente.",
                types.DiagnosticSeverity.Error, code="duplicate-key", span=span)

    _check_sections(bag, doc, m)
    _check_root(bag, doc, m)
    _check_axes(bag, doc, m)
    _check_merged_axes(bag, doc, m)
    _check_sweep(bag, doc, m, ("sweep",))
    _check_stack(bag, doc, m, ())
    _check_versions(bag, doc, m)
    _check_for_each(bag, doc, m)
    _check_gain_compensation(bag, doc, m)
    _check_global_spread(bag, doc, m)
    _check_streams(bag, doc, m)
    _check_engine_block(bag, doc, m, ("base",))
    _check_axes_exclusive(bag, doc, m)
    _check_loop_unit(bag, doc)
    _check_range_unit_band(bag, doc, m)
    _check_let_blocks(bag, doc, m)
    _check_unknown_keys(bag, doc, m)
    _check_corredi(bag, doc, m)
    _check_expr_nodes(bag, doc, m)
    return bag.items


# ---------------------------------------------------------------------------


# Le sezioni dello studio che sono blocchi di chiavi, con la forma che il
# messaggio suggerisce (``study_spec._SECTIONS``). ``for_each:`` ha il suo
# controllo.
_SECTIONS = {
    "base": "base: {sample: voce.wav, volume: -6}",
    "axes": "axes: {density: {baseline: 20, values: [5, 50]}}",
    "sweep": "sweep: {orders: [1, 2]}",
    "stack": "stack: {density: {base: 2}}",
    "versions": "versions: {d: {values: [1, 2, 3]}, duration: 50}",
    "percorso": "percorso: {onset: {values: [0, 10]}, d: 4}",
    "let": "let: {g0: 4, d0: 25}",
    "streams": "streams: {fermo: {base: {volume: -3}}}",
    "spread": "spread: {over: {base.pan: {values: [-30, 30]}}}",
    "gain_compensation": "gain_compensation: {alpha: 0.7}",
}


def _not_a_block(value: Any) -> bool:
    """``null`` e' la sezione lasciata vuota, e resta valida."""
    return value is not None and not isinstance(value, dict)


def _check_sections(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Una sezione che non e' un dict (``study_spec.reject_non_dict_sections``).

    Il runtime ferma lo studio; prima ``base: 0`` svuotava la sezione in
    silenzio. La guardia e' una, qui: i controlli delle singole sezioni, su un
    non-dict, tacciono. Come di la' si guardano la radice, le entry di
    ``streams:`` e le sezioni scritte dentro, e sotto ``base:`` il solo
    ``grain``: un ``pointer`` stringa o lista il motore lo accetta."""
    reported = set()

    def block(value: Any, path: KeyPath, esempio: str, code: str) -> None:
        if not _not_a_block(value) or path in reported:
            return
        reported.add(path)
        found = repr(value)
        if len(found) > 80:     # 'streams:' scritto come lista e' tutto il brano
            found = found[:79] + "…"
        bag.add(_fe_anchor(doc, path),
                f"'{path[-1]}' dev'essere un blocco di chiavi (un dict), "
                f"trovato {found}. Es. '{esempio}'. Se non serve, togli la "
                "riga.", code=code)

    def grain(value: Any, path: KeyPath) -> None:
        block(value, path, "grain: {envelope: hanning}", "grain-type")

    def walk(node: Dict[Any, Any], prefix: KeyPath) -> None:
        for name, esempio in _SECTIONS.items():
            block(node.get(name), prefix + (name,), esempio,
                  f"{name.replace('_', '-')}-type")
        base = node.get("base")
        if isinstance(base, dict):
            grain(base.get("grain"), prefix + ("base", "grain"))
        streams = node.get("streams")
        if isinstance(streams, dict):
            for sid, entry in streams.items():
                here = prefix + ("streams", sid)
                block(entry, here, f"{sid}: {{base: {{volume: -3}}}}",
                      "stream-type")
                if isinstance(entry, dict):
                    walk(entry, here)

    walk(doc.data, ())
    # ``base.grain: 0`` in uno stream diventa una sezione solo dopo il merge
    for view in stream_views(doc, m) if m.streams else ():
        base = view.data.get("base")
        value = base.get("grain") if isinstance(base, dict) else None
        if value is not DYNAMIC:
            grain(value, view.origin.get(("base", "grain"), ("base", "grain")))


def _check_root(bag: Bag, doc: Document, m: StudyModel) -> None:
    _check_top_duration(bag, doc, m)
    _check_stack_duration(bag, doc, m)
    axes = doc.get(("axes",))
    if axes is None:
        bag.add(("study_id",) if doc.entry(("study_id",)) else (),
                "Lo studio deve definire almeno un asse in 'axes'.",
                types.DiagnosticSeverity.Warning, code="no-axes")


def _check_top_duration(bag: Bag, doc: Document, m: StudyModel) -> None:
    """``duration:`` al top del documento e' vietata (granstudies #42).

    Faceva tre lavori — default della durata di stream, passo di
    concatenazione di ``versions:``, durata del documento nel ramo discrete —
    e ora ogni ``duration`` sta accanto alla cosa di cui e' la durata. La
    durata del documento non si scrive: e' ``max(onset + duration)``.
    Simmetrica al divieto di ``onset`` top-level (#26); il runtime la rifiuta
    in tutti i rami, ``study_spec.reject_top_level_duration``."""
    if not m.has_top_duration:
        return
    versions = doc.get(("versions",))
    # Con ``versions:`` senza passo proprio, la lettura piu' probabile del
    # top-level e' "passo della concatenazione": offrire lo spostamento anche
    # la' evita di indovinare per l'utente.
    to_versions = isinstance(versions, dict) and "duration" not in versions
    hint = ("Rimedio: 'base.duration' per la durata di uno stream (default di "
            "documento), 'duration:' nella entry per l'override di uno stream, "
            "'versions.duration' per il passo delle versioni.")
    bag.add(("duration",),
            "'duration' non e' una chiave top-level dello studio: la durata "
            "del documento e' dedotta (max(onset + duration)), non "
            f"dichiarata. {hint}",
            code="top-level-duration",
            data={"fix": {"kind": "move-duration",
                          "to_versions": to_versions}})


def _check_stack_duration(bag: Bag, doc: Document, m: StudyModel) -> None:
    """``stack:`` pretende che ogni stream risolva una durata.

    Non e' piu' un fatto di documento: la durata e' per-stream e si risolve
    per catena (``duration:`` di entry > ``base.duration``), con la durata di
    replica di ``versions:``/``percorso:`` come default. L'errore va emesso
    solo quando NESSUNA fonte la risolve — e va puntato su ``base.duration``,
    che e' il posto dove si scrive il default.

    Nemmeno la *presenza* dello stack e' un fatto di documento. Il runtime
    valida il documento **merged per stream** (``study_spec:836``), dove la
    ``stack:`` di una entry e' diventata top-level: il processo puo' essere
    attivo per un solo stream. Col blocco top-level ci sono dentro tutti (e'
    attivo per presenza, anche ``stack: {}``), senza, solo chi ne dichiara uno
    proprio."""
    if m.declares_duration():
        return
    if _not_a_block(doc.get(("base",))):
        return      # la riga di 'base:' e' gia' in errore (_check_sections)
    remedy = ("Dichiara 'base: {duration: <secondi>}' (default per tutti gli "
              "stream) oppure 'duration:' nella entry dello stream.")
    if not m.has_stack:
        # Solo gli stream che portano un ``stack:`` loro sono nel processo.
        for name, si in m.streams.items():
            if si.declares_stack and not si.declares_duration:
                bag.add(("streams", name),
                        f"stack: lo stream '{name}' dichiara un blocco 'stack:' "
                        "proprio ma non risolve nessuna 'duration' (ne' propria "
                        f"ne' ereditata da 'base.duration'). {remedy}",
                        code="stack-duration",
                        data={"fix": {"kind": "add-base-duration"}})
        return
    # Nessun default di documento: sono in errore gli stream che non ne
    # dichiarano una propria. Con ``streams:`` popolato l'errore e' loro, uno
    # per uno; senza streams e' del documento.
    if m.streams:
        for name, si in m.streams.items():
            if si.declares_duration:
                continue
            bag.add(("streams", name),
                    f"stack: lo stream '{name}' non risolve nessuna 'duration' "
                    f"(ne' propria ne' ereditata da 'base.duration'). {remedy}",
                    code="stack-duration",
                    data={"fix": {"kind": "add-base-duration"}})
        return
    target: KeyPath = ("base",) if doc.entry(("base",)) else ("stack",)
    bag.add(target,
            "stack: nessuna 'duration' risolta per gli stream (ne' propria "
            f"ne' ereditata da 'base.duration'). {remedy}",
            code="stack-duration",
            data={"fix": {"kind": "add-base-duration"}})


# Parametri che l'engine riscala verso i secondi quando ``grain.duration_unit``
# e' dichiarata (``stream._pre_normalize_grain_params``): il fattore dipende
# dall'unita' — 1/output_sr per ``samples``, 1e-3 per ``milliseconds``.
# ``grain.iot`` segue la stessa unita' (PGE #311), anche se nell'engine la
# scala un passo suo (``Stream._pre_normalize_grain_iot``).
#
# ``grain.duration_range`` ci sta **finche' e' una durata**: con
# ``grain.duration_range_unit: relative`` (PGE #267) e' una frazione della
# base, e una frazione non ha unita' da convertire — l'engine la lascia com'e'
# scritta, e convertirla qui portava ``2.0`` sotto ``samples`` a ``4.2e-05``,
# dentro i bounds, dove l'engine si ferma. La condizione la porta
# ``_Units.range_relative``, letta per blocco.
_UNIT_SCALED = frozenset({"grain.duration", "grain.duration_range", "grain.iot"})


def _grain_unit(doc: Document, bpath: KeyPath) -> Optional[str]:
    """``grain.duration_unit`` che vale per il blocco engine ``bpath``, o None
    se il blocco lavora in secondi.

    Vale l'override per-stream se dichiarato, altrimenti l'unita' ereditata dal
    base root (semantica del deep-merge stream su documento). ``seconds``
    esplicito collassa su None: e' il default, non un'unita' da convertire.
    Un'unita' fuori vocabolario collassa su None a sua volta — la segnala
    ``bad-duration-unit``, e senza un fattore noto leggere i valori come
    secondi e' l'unica lettura onesta."""
    u = doc.get(bpath + ("grain", "duration_unit"))
    if u is None and bpath != ("base",):
        u = doc.get(("base", "grain", "duration_unit"))
    if not isinstance(u, str) or u == "seconds" or u not in EI.DURATION_UNITS:
        return None
    return u


def _range_relative(doc: Document, bpath: KeyPath) -> bool:
    """La banda di ``grain.duration_range`` e' una frazione della base nel
    blocco engine ``bpath`` (``grain.duration_range_unit: relative``).

    Stessa eredita' di ``_grain_unit``: l'override per-stream se dichiarato,
    altrimenti il base root. La lettura e' pura come quella dell'engine
    (``range_unit_is_relative``): una grafia fuori vocabolario legge come
    assoluta, e dire che e' sbagliata tocca a ``_check_range_unit_value``.
    La chiave scritta vuota nello stream non ricade sul base: e' scritta."""
    key = ("grain", "duration_range_unit")
    local = doc.get(bpath + ("grain",))
    if bpath != ("base",) and not (isinstance(local, dict)
                                   and "duration_range_unit" in local):
        return EI.range_unit_is_relative(doc.get(("base",) + key))
    return EI.range_unit_is_relative(doc.get(bpath + key))


@dataclass(frozen=True)
class _Units:
    """Le unita' in cui un blocco engine scrive i suoi valori."""

    grain: Optional[str] = None           # _grain_unit
    range_relative: bool = False          # _range_relative
    loop: Any = None                      # pointer.loop_unit com'e' scritta


def _units_of(doc: Document, m: StudyModel, bpath: KeyPath) -> _Units:
    """Le unita' in vigore nel blocco ``bpath`` (``base`` o ``streams.*.base``)."""
    stream = bpath[1] if bpath[:1] == ("streams",) else None
    return _Units(_grain_unit(doc, bpath), _range_relative(doc, bpath),
                  m.declared_loop_unit(stream))


def _check_bounds_value(
    bag: Bag, path: KeyPath, engine_path: str, v: Any, label: str,
    units: _Units = _Units(),
) -> bool:
    """Confronto coi bounds engine, che vivono in **secondi**. ``True`` se ha
    segnalato qualcosa.

    ``units.grain`` e' l'unita' dichiarata dal blocco (``samples`` |
    ``milliseconds``): sui path che l'engine riscala il valore va portato in
    secondi prima del confronto, e il messaggio porta entrambi i numeri.

    ``units.range_relative`` dice che nel blocco la banda governata da una
    ``<param>_range_unit`` e' una frazione della base: su quel path i bounds
    sono il dominio relativo (``RELATIVE_RANGE_BOUNDS``, che *sostituisce*
    quello assoluto) e nessuna unita' converte il numero.

    ``units.loop`` e' la ``pointer.loop_unit`` in vigore: sotto ``normalized``
    una posizione nel sample e' una frazione, e anche li' il dominio si
    sostituisce (``EI.info_for``), perche' il fattore — la durata del file —
    non si conosce."""
    relative = units.range_relative and engine_path in EI.RANGE_UNIT_PATHS
    range_unit = EI.RANGE_UNIT_RELATIVE if relative else None
    b = EI.bounds_for(engine_path, range_unit, units.loop)
    n = _num(v)
    if b is None or n is None:
        return False
    if engine_path in EI.WRAPPING_PATHS:
        # ``pointer.position`` rientra a capo (``WRAPPING_PARAMETERS``): un
        # valore finito fuori da [0, 1] e' valido. Un non-finito no, ed e'
        # l'errore di bounds dell'engine al caricamento.
        if not math.isfinite(n):
            bag.add(path,
                    f"{label}: {n:g} non e' un numero finito: '{engine_path}' "
                    "rientra a capo della finestra, ma un .nan o un .inf "
                    "e' un errore di bounds dell'engine.",
                    code="out-of-bounds", prefer_value=True)
            return True
        return False
    note = ""
    if relative:
        note = (f" ({EI.RELATIVE_RANGE_UNIT}, "
                f"{EI.RANGE_UNIT_PATHS[engine_path].split('.')[-1]}: "
                f"{EI.RANGE_UNIT_RELATIVE})")
    elif engine_path in EI.POSITION_PATHS and units.loop == "normalized":
        note = f" ({EI.NORMALIZED_POSITION_UNIT}, loop_unit: normalized)"
    elif units.grain is not None and engine_path in _UNIT_SCALED:
        note = EI.unit_note(n, units.grain)
        n = n * EI.grain_duration_factor(units.grain)
    lo, hi = b
    escluso = EI.info_for(engine_path, units.loop, range_unit).min_excluded
    if ((lo is not None and (n < lo or (escluso and n == lo)))
            or (hi is not None and n > hi)):
        bag.add(path,
                f"{label}: {n:g}{note} fuori bounds "
                f"{EI.interval(lo, hi, escluso)} per '{engine_path}'.",
                code="out-of-bounds", prefer_value=True)
        return True
    return False


def _registry_spelling(bag: Bag, path: KeyPath, name: str, prefix: str,
                       fix_kind: str, prefer_value: bool = False) -> bool:
    """Il nome del parametro nel registry engine scritto dove va la chiave YAML.

    Tre parametri hanno due grafie (``EI.REGISTRY_NAMES``), e quella del
    registry non e' un sinonimo: l'override finisce in una chiave che l'engine
    non legge mai, quindi il render gira e il parametro resta al default.
    Nessuno dei due runtime protesta — il floor di ``grain.duration`` almeno
    fallisce al parse, questo no — per cui la diagnostica ha un codice suo e
    non si nasconde dietro ``unknown-path``, che invita a cercare un refuso.

    ``True`` se la diagnostica e' stata emessa (il chiamante non deve
    aggiungerne un'altra sullo stesso posto)."""
    vero = EI.REGISTRY_NAMES.get(name)
    if vero is None:
        return False
    bag.add(path,
            f"{prefix}'{name}' e' il nome del parametro nel registry engine, "
            f"non la chiave YAML: nello stream il valore vive in '{vero}'. "
            "Scritto cosi' l'override atterra dove l'engine non guarda — "
            "nessun errore, e il parametro resta al default.",
            types.DiagnosticSeverity.Warning, code="registry-spelling",
            prefer_value=prefer_value,
            data={"fix": {"kind": fix_kind, "new": vero}})
    return True


def _is_structural_slot_path(p: KeyPath) -> bool:
    """``axes.<asse>.baseline`` o ``axes.<asse>.values[i]``."""
    if len(p) < 3 or p[0] != "axes" or p[1] in AXES_RESERVED:
        return False
    if len(p) == 3:
        return p[2] == "baseline"
    return len(p) == 4 and p[2] == "values" and isinstance(p[3], int)


def _check_structural_slot(
    bag: Bag, path: KeyPath, v: Any, label: str, slot: str,
    disp: Optional[str] = None,
) -> None:
    """``baseline`` e ogni elemento di ``values`` sono slot *strutturali*: il
    baseline di riposo e i valori che si enumerano. Il runtime li vuole numeri
    e alza ``SpecError`` su qualunque altra cosa — nodo-expr, stringa, lista
    (``study_spec``, granstudies#37); senza questa guardia gl-ls li lasciava
    passare muto (``_check_bounds_value`` esce sul non-numero, ed e' giusto:
    quello e' un controllo di bounds).

    La distinzione da tenere ferma e' con gli Env: ``base``/``range`` di una
    banda *sono* ambienti e un ``expr:`` li' e' legittimo — qui no. E' il primo
    posto dove chi «pensa per manopole» (``let:``) prova a mettere un ``expr:``
    e non vale."""
    if _num(v) is not None:
        return
    cosa = "un nodo-expr" if isinstance(v, dict) else "un non-numero"
    bag.add(path,
            f"{label}: '{disp or slot}' contiene {cosa} ({v!r}), non ammesso "
            f"qui — '{slot}' vuole un numero: e' uno slot strutturale "
            "(conta/enumera i valori), non un ambiente 'expr:'/'let:' come "
            "'base'/'range' di una banda.",
            code="structural-slot", prefer_value=True)


def _axis_write_paths(cfg: Dict[str, Any], spread: Any) -> set:
    """I path — relativi a ``axes.`` — che una entry di ``streams:`` scrive.

    Tre sorgenti, tutte fuse dal runtime prima della validazione: il mapping
    ``axes:`` dell'override (chiavi anche puntate, ``grain.duration``), le
    chiavi puntate scritte al primo livello della entry (``axes.density.base``)
    e i path di ``spread.over`` (dove un cugino puo' portare il generatore che
    il gruppo non dichiara)."""
    out: set = set()

    def walk(prefix: str, node: Any) -> None:
        if prefix:
            out.add(prefix)
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(k, str):
                    walk(f"{prefix}.{k}" if prefix else k, v)

    for k, v in cfg.items():
        if isinstance(k, str) and k.startswith("axes.") and len(k) > len("axes."):
            walk(k[len("axes."):], v)
    nested = cfg.get("axes")
    if isinstance(nested, dict):
        walk("", nested)
    if isinstance(spread, dict):
        for oe in expand_over_items(over_items(spread)).values():
            if isinstance(oe.path, str) and oe.path.startswith("axes."):
                out.add(oe.path[len("axes."):])
    return out


def _generator_from_streams(doc: Document, m: StudyModel, axis: str) -> bool:
    """True se il generatore Y dell'asse arriva dagli stream invece che dal
    documento base.

    Il documento top-level puo' restare scarno (solo ``baseline``) e ogni
    gruppo di ``streams:`` dichiarare la propria forma: il runtime valida il
    documento *merged* per stream (``resolve_streams``), non quello base. Vale
    solo se OGNI entry porta il generatore — se una lo lascia scoperto, quello
    stream fallisce davvero, e l'errore resta."""
    if not m.streams:
        return False
    global_spread = doc.get(("spread",))
    for info in m.streams.values():
        cfg = info.cfg if isinstance(info.cfg, dict) else {}
        spread = (_merged_spread(global_spread, cfg.get("spread"))
                  if "spread" in cfg else None)
        paths = _axis_write_paths(cfg, spread)
        if not any(p == f"{axis}.{mk}" or p.startswith(f"{axis}.{mk}.")
                   for mk in GEN_MARKERS for p in paths):
            return False
    return True


def _n_uncovered_streams(doc: Document, m: StudyModel, axis: str) -> List[str]:
    """Gli stream per cui una banda-Y senza ``n`` resta scoperta.

    Gemello di :func:`_generator_from_streams`, sull'altra meta' della
    n-ownership: una banda senza ``n`` pretende che sia la camminata-X a
    possedere il conteggio, e il runtime lo verifica sul documento *merged* per
    stream. La camminata puo' quindi essere dichiarata nell'override invece che
    nel blocco ``stack:`` di documento — e, all'inverso, un override puo'
    *toglierla* con ``asse: null`` e scoprire quello stream soltanto.

    Coperto anche uno stream che scrive un ``n`` proprio sull'asse, o che ne
    rimpiazza il generatore con uno che enumera (``values``/``ramp``): li' la
    banda senza ``n`` non c'e' piu', e questa regola non lo riguarda.

    Lista vuota = nessuno scoperto. Senza ``streams:`` decide il documento."""
    if not m.streams:
        return [] if m.walk_for(axis) is not None else ["(documento)"]
    global_spread = doc.get(("spread",))
    out: List[str] = []
    for info in m.streams.values():
        if m.walk_in_stream(axis, info.name):
            continue
        cfg = info.cfg if isinstance(info.cfg, dict) else {}
        spread = (_merged_spread(global_spread, cfg.get("spread"))
                  if "spread" in cfg else None)
        paths = _axis_write_paths(cfg, spread)
        if any(f"{axis}.{mk}" in paths for mk in ("n", "values", "ramp")):
            continue
        out.append(info.name)
    return out


def _loop_units(m: StudyModel) -> List[Any]:
    """Le ``loop_unit`` diverse in vigore fra gli stream (o nel documento)."""
    out: List[Any] = []
    for stream in list(m.streams) or [None]:
        u = m.declared_loop_unit(stream)
        if u not in out:
            out.append(u)
    return out


def _check_axes(bag: Bag, doc: Document, m: StudyModel) -> None:
    axes = doc.get(("axes",))
    if not isinstance(axes, dict):
        return
    interp = axes.get("interpolation")
    if interp is not None and interp not in EI.INTERPOLATIONS:
        bag.add(("axes", "interpolation"),
                f"interpolation '{interp}' non valida (linear | cubic | step).",
                code="bad-enum", prefer_value=True)
    for name, cfg in axes.items():
        if name in AXES_RESERVED:
            continue
        apath: KeyPath = ("axes", name)
        if not isinstance(cfg, dict):
            hint = ("'plateau'/'transition' vivono in 'sweep:', non in 'axes:'."
                    if name in ("plateau", "transition")
                    else "un asse e' un dict con 'path' e un generatore Y.")
            bag.add(apath, f"Asse '{name}': config non valida, serve un dict. {hint}",
                    code="axis-type")
            continue
        if "path" not in cfg:
            # path derivato dalla chiave (issue granstudies #32): la chiave
            # stessa, anche dotted, e' il path engine — va validata come tale
            if not isinstance(name, str):
                # Il runtime legge il nome come path engine e si ferma prima di
                # poterlo giudicare: qui e' un errore, non un avviso
                scritto = doc.written_path(apath)[-1]
                bag.add(apath,
                        f"Asse '{scritto}': senza 'path' la chiave e' il path "
                        "engine, ma questo nome non e' una stringa (YAML l'ha "
                        f"letto come {type(name).__name__}). Scrivilo fra "
                        "virgolette, o dichiara 'path:' se e' un alias.",
                        code="unknown-path")
            elif (not _registry_spelling(bag, apath, name, f"Asse '{name}': ",
                                         "rename")
                    and name not in EI.PARAMS
                    and name != "pitch" and not name.startswith("pitch.")):
                sug = _suggest(name, EI.AXIS_PATHS)
                extra = (f" Forse intendevi '{sug}'?" if sug
                         else " Dichiara 'path:' se il nome e' un alias.")
                bag.add(apath,
                        f"Asse '{name}': senza 'path' la chiave e' il path engine, "
                        f"ma '{name}' non e' tra i parametri noti.{extra}",
                        types.DiagnosticSeverity.Warning, code="unknown-path",
                        data={"fix": {"kind": "rename", "new": sug}} if sug else None)
        else:
            p = cfg.get("path")
            spelling = isinstance(p, str) and _registry_spelling(
                bag, apath + ("path",), p, "", "rename-value", prefer_value=True)
            if spelling:
                pass  # gia' detto, e con piu' precisione
            elif (isinstance(p, str) and p not in EI.PARAMS
                    and p != "pitch" and not p.startswith("pitch.")):
                sug = _suggest(p, EI.AXIS_PATHS)
                extra = f" Forse intendevi '{sug}'?" if sug else ""
                bag.add(apath + ("path",),
                        f"path '{p}' non riconosciuto tra i parametri engine noti.{extra}",
                        types.DiagnosticSeverity.Warning, code="unknown-path",
                        prefer_value=True,
                        data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
            elif p == name:
                bag.add(apath + ("path",),
                        f"Asse '{name}': 'path' identico alla chiave e' ridondante "
                        "(senza 'path' il path engine e' la chiave stessa).",
                        types.DiagnosticSeverity.Hint, code="redundant-path",
                        data={"fix": {"kind": "remove-key",
                                      "path": list(apath + ("path",))}})

        interp_ax = cfg.get("interpolation")
        if interp_ax is not None and interp_ax not in EI.INTERPOLATIONS:
            bag.add(apath + ("interpolation",),
                    f"interpolation '{interp_ax}' non valida (linear | cubic | step).",
                    code="bad-enum", prefer_value=True)

        markers = [g for g in GEN_MARKERS if g in cfg]
        if len(markers) > 1:
            for extra_marker in markers:
                bag.add(apath + (extra_marker,),
                        f"Asse '{name}': generatori multipli {markers} — esattamente "
                        "una chiave tra values | ramp | base (banda).",
                        code="multi-generator",
                        data={"fix": {"kind": "remove-key",
                                      "path": list(apath + (extra_marker,))}})
        elif not markers and not _generator_from_streams(doc, m, name):
            bag.add(apath,
                    f"Asse '{name}' senza valori di test: dichiara 'values', 'ramp' "
                    "o una banda ('base'/'range'/'n').",
                    code="no-generator")

        # un dominio enumerato ha regole sue, lette sul documento fuso per
        # stream (``_check_merged_axes``): qui generatore, slot e bounds
        # parlerebbero di numeri
        enum = EI.enumerated_domain(cfg.get("path", name))
        walk = m.walk_for(name)
        if enum is not None:
            pass
        elif markers == ["base"]:
            _check_band(bag, doc, apath, cfg, f"Asse '{name}'")
            uncovered = ([] if "n" in cfg
                         else _n_uncovered_streams(doc, m, name))
            if uncovered:
                # se la camminata di documento c'e' ed e' un override a
                # toglierla, dirlo: altrimenti il messaggio sembra sbagliato
                # ("ma io il blocco stack ce l'ho")
                who = ""
                if walk is not None:
                    who = (" Gli stream che la annullano (o non la ereditano): "
                           + ", ".join(f"'{s}'" for s in uncovered) + ".")
                bag.add(apath,
                        f"Asse '{name}': banda senza 'n' richiede la camminata-X "
                        f"nel blocco 'stack:' (n-ownership: e' la X a possedere n). "
                        f"Dichiara 'n' oppure 'stack: {{{name}: {{base: ...}}}}'."
                        + who,
                        code="n-ownership",
                        data={"fix": {"kind": "add-n", "path": list(apath)}})

        if markers == ["ramp"] and enum is None:
            _check_ramp(bag, apath + ("ramp",), cfg.get("ramp"), f"Asse '{name}'",
                        require_stop=True)

        # slot strutturali: valgono a prescindere dal path engine risolto
        # (il runtime li controlla prima del confronto bounds)
        if "baseline" in cfg and enum is None:
            _check_structural_slot(bag, apath + ("baseline",), cfg.get("baseline"),
                                   f"Asse '{name}'", "baseline")
        vals = cfg.get("values") if enum is None else None
        if isinstance(vals, list):
            for i, v in enumerate(vals):
                _check_structural_slot(bag, apath + ("values", i), v,
                                       f"Asse '{name}'", "values", f"values[{i}]")

        # bounds su baseline e values espliciti; i valori di un asse atterrano
        # nel base root, quindi vale la sua duration_unit. Il path engine e'
        # quello risolto: 'path' esplicito o, se assente, la chiave dell'asse
        engine_path = cfg.get("path", name)
        if isinstance(engine_path, str):
            units = _units_of(doc, m, ("base",))
            grain_unit = units.grain
            # l'asse sta nel documento, ma ogni stream lo legge con la sua
            # ``loop_unit``: basta che uno solo rifiuti il valore
            per_stream = [replace(units, loop=u) for u in _loop_units(m)]
            if "baseline" in cfg and enum is not None:
                pass
            elif "baseline" in cfg:
                any(_check_bounds_value(bag, apath + ("baseline",), engine_path,
                                        cfg.get("baseline"),
                                        f"Asse '{name}' baseline", u)
                    for u in per_stream)
            elif engine_path == "grain.duration" and grain_unit is not None:
                # Il default engine (0.05) e' in secondi e non viene convertito:
                # finirebbe a valle come 0.05 campioni / 0.05 ms, sempre sotto
                # il bound minimo. granstudies lo ferma al parse
                # (``study_spec._resolve_baseline``).
                label = EI.GRAIN_UNIT_LABELS.get(grain_unit, grain_unit)
                bag.add(apath,
                        f"Asse '{name}': con 'grain.duration_unit: {grain_unit}' "
                        "il 'baseline' e' obbligatorio — il default engine "
                        f"({EI.PARAMS['grain.duration'].default:g}) e' in secondi "
                        f"e non verrebbe convertito. Scrivilo in {label}.",
                        code="baseline-required",
                        data={"fix": {"kind": "add-baseline", "path": list(apath)}})
            elif EI.needs_baseline(engine_path):
                why = ("unit-driven (pitch)" if engine_path.startswith("pitch")
                       else "senza default engine")
                bag.add(apath,
                        f"Asse '{name}': path '{engine_path}' {why}, 'baseline' "
                        "e' obbligatorio.",
                        code="baseline-required",
                        data={"fix": {"kind": "add-baseline", "path": list(apath)}})
            if isinstance(vals, list):
                for i, v in enumerate(vals):
                    any(_check_bounds_value(bag, apath + ("values", i),
                                            engine_path, v,
                                            f"Asse '{name}' values[{i}]", u)
                        for u in per_stream)


# ---------------------------------------------------------------------------
# Assi a dominio enumerato (gl-ls #56, #58)


@dataclass(frozen=True)
class _Finding:
    """Un rilievo prima di sapere quali stream lo condividono."""

    path: KeyPath
    message: str
    code: str
    fix: Optional[Dict[str, Any]] = None
    prefer_value: bool = False


def _check_merged_axes(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Le regole che incrociano ``axes:`` e gli altri blocchi: gli assi che
    elencano i propri valori (``EI.enumerated_domain``), e chi possiede ``n``.

    Nel runtime le regole stanno in tre posti — ``study_spec`` (dominio,
    generatore, ``step``), ``envelope_sweep`` e ``stack`` (dove un nome non si
    muove) — ma guardano tutte lo stesso oggetto, il documento **fuso** per
    stream: e' un override che puo' portare lo ``step``, ridurre i nomi a uno o
    passare a ``mode: envelope``. Un difetto del documento si ripresenta uguale
    in ogni stream: si dice una volta, e gli stream si nominano solo quando non
    sono tutti."""
    found: Dict[Tuple[KeyPath, str, str], Tuple[_Finding, List[str]]] = {}
    views = stream_views(doc, m)
    for view in views:
        for f in (*_enumerated_findings(view), *_walk_and_count(view)):
            _f, who = found.setdefault((f.path, f.code, f.message), (f, []))
            who.append(str(view.stream))
    for f, who in found.values():
        quali = ("" if len(who) == len(views) else
                 f" Stream: {', '.join(repr(s) for s in who)}.")
        bag.add(f.path, f.message + quali, code=f.code,
                data={"fix": f.fix} if f.fix else None,
                prefer_value=f.prefer_value)


def _enumerated_findings(view: StreamView) -> Iterator[_Finding]:
    axes = view.data.get("axes")
    if not isinstance(axes, dict):
        return
    stack = view.data.get("stack")
    for name, cfg in axes.items():
        if name in AXES_RESERVED or not isinstance(cfg, dict):
            continue
        dom = EI.enumerated_domain(cfg.get("path", name))
        markers = [g for g in GEN_MARKERS if g in cfg]
        if dom is None or len(markers) != 1:
            continue      # zero o due generatori: l'ha gia' detto _check_axes
        yield from _enumerated_values(view, name, cfg, dom, markers[0])
        yield from _enumerated_interpolation(view, name, cfg, dom, axes)
        if markers != ["values"]:
            continue
        walk = stack.get(name) if isinstance(stack, dict) else None
        if isinstance(walk, dict) and "base" in walk:
            yield _Finding(
                view.anchor(("stack", name)),
                f"Asse '{name}': la camminata-X possiede n, ma 'values' enumera "
                f"i valori. Togli la camminata (stack.{name}): {dom.cosa} "
                "elenca i suoi valori, e i tempi non li sceglie una frequenza.",
                "n-ownership")
            continue
        if dom.kind == "categorical":
            yield from _categorical_moved(view, name, cfg, axes)


def _walk_and_count(view: StreamView) -> Iterator[_Finding]:
    """La camminata-X possiede ``n``: un asse che conta i suoi valori, perche'
    li enumera o perche' e' una banda con ``n``, non puo' averla.

    Il rilievo va sulla camminata, o su cio' che la entry ci ha messo di suo se
    il documento da solo reggeva."""
    axes = view.data.get("axes")
    for name, cfg in axes.items() if isinstance(axes, dict) else ():
        conta = _conta(view.data, name)
        if (conta is None or name in AXES_RESERVED
                or EI.enumerated_domain(cfg.get("path", name)) is not None):
            continue
        dove: KeyPath = ("stack", name)
        if _conta(view.doc.data, name) is None:
            dove = (view.origin.get(("axes", name, conta))
                    or view.origin.get(("stack", name, "base"))
                    or view.anchor(dove))
        gen = "band" if conta == "n" else conta
        yield _Finding(
            dove,
            f"Asse '{name}': la camminata-X 'base' possiede n, ma il "
            f"generatore Y '{gen}' enumera i valori. Usa la banda senza 'n' su "
            f"axes.{name}, oppure togli la camminata-X (stack.{name}).",
            "n-ownership")


def _conta(data: Dict[str, Any], name: Any) -> Optional[str]:
    """La chiave con cui l'asse ``name`` conta i suoi valori, se in ``data`` ha
    anche la camminata-X."""
    axes, stack = data.get("axes"), data.get("stack")
    cfg = axes.get(name) if isinstance(axes, dict) else None
    walk = stack.get(name) if isinstance(stack, dict) else None
    if not (isinstance(cfg, dict) and isinstance(walk, dict) and "base" in walk):
        return None
    for k in ("values", "ramp"):
        if k in cfg:
            return k
    return "n" if "base" in cfg and "n" in cfg else None


def _enumerated_values(view: StreamView, name: str, cfg: Dict[str, Any],
                       dom: EI.EnumDomain, marker: str) -> Iterator[_Finding]:
    """Il generatore, e l'appartenenza di ogni valore al dominio."""
    slots: List[Tuple[Tuple, str, Any]] = []
    if "baseline" in cfg:
        slots.append((("baseline",), "baseline", cfg["baseline"]))
    values = cfg[marker]
    if marker != "values":
        yield _Finding(
            view.anchor_axis(name, marker),
            f"Asse '{name}': {dom.cosa} enumera i valori, non li genera — "
            f"{dom.perche_values}. Dichiarali con 'values: "
            f"[{dom.text() if dom.kind == 'discrete' else '...'}]'.",
            "axis-enumerates")
    elif isinstance(values, list):
        slots += [(("values", i), f"values[{i}]", v) for i, v in enumerate(values)]
    elif values is not DYNAMIC:
        yield _Finding(
            view.anchor(("axes", name, "values")),
            f"Asse '{name}': 'values' vuole una lista (trovato {values!r}), "
            "anche per un valore solo.",
            "axis-enumerates",
            fix=({"kind": "rename-value", "new": f"[{values}]"}
                 if values in dom else None),
            prefer_value=True)
    for keys, slot, v in slots:
        if v is DYNAMIC or v in dom:
            continue
        sug = _suggest(v, [str(x) for x in dom.values]) if (
            isinstance(v, str) and v != "all") else None
        extra = (f" Forse '{sug}'?" if sug
                 else f" Ammessi: {dom.text()}.")
        if v == "all":
            extra = (" 'all' vale in 'base.grain.envelope': un asse nomina le "
                     "finestre una per una." + extra)
        yield _Finding(
            view.anchor(("axes", name) + keys),
            f"Asse '{name}': '{slot}' vale {v!r}, che non e' {dom.membro}."
            + extra,
            "axis-domain",
            fix={"kind": "rename-value", "new": sug} if sug else None,
            prefer_value=True)


def _enumerated_interpolation(view: StreamView, name: str, cfg: Dict[str, Any],
                              dom: EI.EnumDomain, axes: Dict[str, Any]
                              ) -> Iterator[_Finding]:
    """``interpolation: step``, da dovunque venga: il rilievo sta sulla chiave
    che la dichiara, e il rimedio sempre sull'asse — quella di ``axes:`` vale
    anche per gli assi numerici."""
    if "interpolation" in cfg:
        interp, path = cfg["interpolation"], ("axes", name, "interpolation")
        fonte = f"qui: {interp}"
    elif "interpolation" in axes:
        interp, path = axes["interpolation"], ("axes", "interpolation")
        fonte = f"ereditata da 'axes.interpolation': {interp}"
    else:
        interp, path = "linear", ("axes", name)
        fonte = "nessuna dichiarata, vale il default linear"
    # un nome fuori vocabolario ha gia' il suo ``bad-enum``
    if interp == "step" or interp not in EI.INTERPOLATIONS:
        return
    own = len(path) == 3
    yield _Finding(
        view.anchor(path),
        f"Asse '{name}': {dom.cosa} vuole 'interpolation: step' ({fonte}) — "
        f"{dom.perche_step}. Scrivilo sull'asse (axes.{name}.interpolation).",
        "axis-interpolation",
        fix=({"kind": "rename-value", "new": "step"} if own else
             {"kind": "add-step", "path": list(view.anchor(("axes", name)))}),
        prefer_value=len(path) == 3 or path == ("axes", "interpolation"))


def _categorical_moved(view: StreamView, name: str, cfg: Dict[str, Any],
                       axes: Dict[str, Any]) -> Iterator[_Finding]:
    """Un nome non si muove nel tempo: ``grain.envelope`` non accetta un
    envelope a breakpoint. Nel runtime sono errori della **generazione**, che
    il parse lascia passare."""
    values = cfg["values"]
    if "stack" in view.data and isinstance(values, list) and len(values) > 1:
        yield _Finding(
            view.anchor_axis(name, "values"),
            f"Asse '{name}': in 'stack' un asse categoriale tiene un solo "
            f"valore per stream (qui {len(values)}). Un nome per stream "
            f"('values: [{values[0]}]'): nomi diversi vanno su stream diversi.",
            "axis-one-per-stream")
    sweep = view.data.get("sweep")
    if not isinstance(sweep, dict) or sweep.get("mode") not in ("envelope", "both"):
        return
    n = sum(1 for k, v in axes.items()
            if k not in AXES_RESERVED and isinstance(v, dict))
    orderings = [o for o in sweep.get("orderings") or [] if isinstance(o, list)]
    orders = sweep.get("orders", [] if orderings else list(range(1, n + 1)))
    # ogni ordine >= 1 enumera le combinazioni di tutti gli assi: prima o poi
    # muove anche questo
    if (any(name in o for o in orderings)
            or any(isinstance(o, int) and 1 <= o <= n
                   for o in (orders if isinstance(orders, list) else []))):
        mode_src = view.origin.get(("sweep", "mode"))
        yield _Finding(
            mode_src if mode_src is not None else view.anchor(("axes", name)),
            f"Asse '{name}': un asse categoriale non si muove in un file "
            f"envelope (sweep.mode: {sweep['mode']}) — fra due nomi l'engine non "
            "ha un envelope a breakpoint. Usa 'sweep.mode: discrete' (un file "
            "per valore), o lascialo fermo con gli 'orderings'.",
            "axis-not-moved")


def _check_band(bag: Bag, doc: Document, path: KeyPath, cfg: Dict[str, Any],
                label: str, locate=None) -> None:
    """``locate(*subkeys)`` mappa una sotto-chiave della banda alla sua
    posizione nel documento; il default e' ``path + subkeys`` (banda annidata
    canonica). Nello spread con chiavi puntate una banda vive su piu' righe
    (``.base``/``.range``/``.seed``): il locator punta ogni diagnostica alla
    riga giusta.

    Gli Env della banda (``base``/``range``/``drift.step``) passano tutti dalla
    seam ``expand_params`` del runtime, quindi qui valgono anche i vincoli della
    forma compatta a cicli — non solo dentro ``let:`` (issue #29)."""
    if locate is None:
        def locate(*ks: Any) -> KeyPath:
            return path + tuple(ks)
    n = cfg.get("n")
    if n is not None and (not isinstance(n, int) or isinstance(n, bool) or n < 1):
        bag.add(locate("n"), f"{label}: 'n' deve essere un intero >= 1.",
                code="bad-n", prefer_value=True)
    r = cfg.get("range")
    rn = _num(r)
    if rn is not None and rn < 0:
        bag.add(locate("range"),
                f"{label}: 'range' negativo ({rn:g}) — la banda e' "
                "[base, base+range], range >= 0.",
                code="negative-range", prefer_value=True)
    dist = cfg.get("distribution")
    if dist is not None and dist not in EI.DISTRIBUTIONS:
        bag.add(locate("distribution"),
                f"{label}: distribution '{dist}' non valida (uniform | gaussian).",
                code="bad-enum", prefer_value=True)
    drift = cfg.get("drift")
    if drift is not None:
        if not isinstance(drift, dict):
            bag.add(locate("drift"), f"{label}: 'drift' e' un dict {{step, seed?}}.",
                    code="drift-type")
        else:
            extra = set(drift) - {"step", "seed"}
            if extra:
                bag.add(locate("drift"),
                        f"{label}: drift, chiavi non ammesse {sorted_keys(extra)} "
                        "(solo step/seed).",
                        code="drift-keys")
            st = _num(drift.get("step"))
            if st is not None and st < 0:
                bag.add(locate("drift", "step"),
                        f"{label}: drift.step negativo — 0 congela, > 0 cammina.",
                        code="drift-step", prefer_value=True)
            _check_bp_groups(bag, locate("drift", "step"), drift.get("step"),
                             f"{label} drift.step")
            _check_compact_knob(bag, locate("drift", "step"), drift.get("step"),
                                f"{label} drift.step")
    for border in ("base", "range"):
        _check_env_times(bag, locate(border), cfg.get(border), label)
        _check_bp_groups(bag, locate(border), cfg.get(border),
                         f"{label} {border}")
        _check_compact_knob(bag, locate(border), cfg.get(border),
                            f"{label} {border}")


def _check_env_times(bag: Bag, path: KeyPath, form: Any, label: str) -> None:
    """Nei breakpoint di banda i tempi vivono in [0, 1].

    I BP group (PGE #64) sono esclusi: hanno tempi **assoluti**, quindi una
    macrozona a t=50 non e' un breakpoint fuori scala — la valida
    ``_check_bp_groups``. Un gruppo diretto ``[points, interp]`` e' una lista a
    2 elementi come un breakpoint nudo: senza questa esclusione il controllo
    leggerebbe ``p[0]`` (una lista di punti) al posto di un tempo."""
    if is_bp_group(form):
        return
    pts = None
    if isinstance(form, list) and form and all(
        isinstance(p, (list, tuple)) and len(p) == 2 and not is_bp_group(p)
        for p in form
    ):
        pts = form
    elif isinstance(form, dict) and isinstance(form.get("points"), list):
        pts = form.get("points")
        curve = form.get("curve")
        cn = _num(curve)
        if cn is not None and cn <= 0:
            bag.add(path + ("curve",), f"{label}: 'curve' deve essere > 0.",
                    code="bad-curve", prefer_value=True)
        if form.get("type") == "step" and cn is not None and cn != 1:
            bag.add(path + ("curve",),
                    f"{label}: con 'type: step' non c'e' rampa da piegare — "
                    "'curve' diverso da 1 e' un errore.",
                    code="curve-step", prefer_value=True)
    if not pts:
        return
    base_path = path if not isinstance(form, dict) else path + ("points",)
    for i, p in enumerate(pts):
        t = _num(p[0]) if isinstance(p, (list, tuple)) and len(p) == 2 else None
        if t is not None and not (0 <= t <= 1):
            bag.add(base_path + (i,),
                    f"{label}: breakpoint t={t:g} fuori da [0, 1] (i tempi di banda "
                    "sono normalizzati sulla sequenza).",
                    types.DiagnosticSeverity.Warning, code="band-time",
                    prefer_value=True)


# ---------------------------------------------------------------------------
# BP group ``[points, interp]`` (PGE #64, engine v5.1.0)


def _zone_last_time(zone: Any) -> Optional[float]:
    """Ultimo tempo (assoluto) coperto da una macrozona di envelope.

    Serve solo alla guardia sulla collisione al bordo: BP group -> il tempo
    dell'ultimo punto; loop block -> il suo ``end_time``; breakpoint nudo ->
    il proprio tempo. None quando non e' un numero statico."""
    if is_bp_group(zone):
        pts = zone[0]
        return _num(pts[-1][0]) if pts and pts[-1] else None
    if is_compact_env(zone):
        return _num(zone[1])
    if isinstance(zone, (list, tuple)) and len(zone) in (2, 3):
        return _num(zone[0])
    return None


def _check_bp_group(bag: Bag, path: KeyPath, group: Any, label: str,
                    engine_path: Optional[str] = None,
                    units: _Units = _Units(),
                    prev_time: Optional[float] = None) -> None:
    """I vincoli del BP group, piu' i bounds sui suoi punti.

    ``interp`` dell'insieme chiuso, almeno 2 punti (una zona con un punto solo
    non ha segmenti interni), punti ``[t, v]``/``[t, v, type]`` con ``type``
    per-punto valido — l'override del group interp per quel segmento. Niente
    forme compatte dentro il gruppo: l'annidamento non esiste. Da PGE #211 lato
    engine sono tutti ``InvalidFieldValueError``, con la chiave YAML nel campo.

    ``prev_time`` e' l'ultimo tempo della macrozona precedente: se il primo
    punto del gruppo non lo supera, l'engine trasla di ``DISCONTINUITY_OFFSET``
    senza dirlo (come per i loop block) — un warning, non un errore."""
    points, interp = group[0], group[1]
    if interp not in EI.INTERPOLATIONS:
        sug = _suggest(str(interp), EI.INTERPOLATIONS)
        extra = f" Forse '{sug}'?" if sug else ""
        bag.add(path + (1,),
                f"{label}: BP group, interp '{interp}' non valida "
                f"({' | '.join(EI.INTERPOLATIONS)}).{extra}",
                code="bp-group-interp", prefer_value=True,
                data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
    if is_compact_env(points):
        bag.add(path + (0,),
                f"{label}: BP group con una forma compatta a cicli al posto dei "
                "punti — l'annidamento non esiste (ne' gruppi dentro pattern "
                "compatti ne' viceversa). Il gruppo vuole breakpoint "
                "'[t, v]'/'[t, v, type]' a tempi assoluti.",
                code="bp-group-nested", prefer_value=True)
        return
    if len(points) < 2:
        bag.add(path + (0,),
                f"{label}: BP group con {len(points)} punto — servono almeno 2 "
                "(l'interp del gruppo governa i segmenti *interni*: n punti = "
                "n-1 segmenti, e con un punto solo non ce n'e' nessuno).",
                code="bp-group-points", prefer_value=True)
    for i, p in enumerate(points):
        ppath = path + (0, i)
        if is_compact_env(p) or is_bp_group(p):
            bag.add(ppath,
                    f"{label}: BP group, il punto {i} e' a sua volta una forma "
                    "compatta/un gruppo — l'annidamento non esiste (ne' gruppi "
                    "dentro pattern compatti ne' viceversa).",
                    code="bp-group-nested", prefer_value=True)
            continue
        if not isinstance(p, (list, tuple)) or len(p) not in (2, 3):
            got = list(p) if isinstance(p, (list, tuple)) else p
            bag.add(ppath,
                    f"{label}: BP group, i punti sono '[t, v]' o '[t, v, type]' "
                    f"(ricevuto {got!r}).",
                    code="bp-group-point", prefer_value=True)
            continue
        if len(p) == 3 and p[2] not in EI.INTERPOLATIONS:
            bag.add(ppath,
                    f"{label}: BP group, type per-punto '{p[2]}' non valido "
                    f"({' | '.join(EI.INTERPOLATIONS)}).",
                    code="bad-enum", prefer_value=True)
        if engine_path is not None:
            y = _num(p[1])
            if y is not None:
                _check_bounds_value(bag, ppath, engine_path, y,
                                    f"{engine_path} t={p[0]!r}", units)
    testa = points[0] if points else None
    first = _num(testa[0]) if isinstance(testa, (list, tuple)) and testa else None
    if prev_time is not None and first is not None and first <= prev_time:
        bag.add(path + (0, 0),
                f"{label}: BP group, il primo punto (t={first:g}) non e' oltre "
                f"l'ultimo breakpoint della zona precedente (t={prev_time:g}): "
                "l'engine trasla il bordo di DISCONTINUITY_OFFSET senza "
                "segnalarlo, come per i loop block.",
                types.DiagnosticSeverity.Warning, code="bp-group-collision",
                prefer_value=True)


def _check_bp_groups(bag: Bag, path: KeyPath, form: Any, label: str,
                     engine_path: Optional[str] = None,
                     units: _Units = _Units()) -> bool:
    """Valida i BP group di un envelope, diretto o misto. True se ce n'erano.

    Forma **diretta**: l'envelope *e'* un gruppo (una sola macrozona). Forma
    **mista**: una lista di macrozone dove i gruppi convivono con loop block e
    breakpoint nudi. Il ritorno dice al chiamante di non applicare a questa
    forma i controlli pensati per i breakpoint nudi — i tempi qui sono
    assoluti."""
    if looks_like_bp_group(form):
        _check_bp_group(bag, path, form, label, engine_path, units)
        return True
    if not isinstance(form, (list, tuple)):
        return False
    # Forma compatta il cui ``pattern`` e' un BP group: non e' ne' l'una ne'
    # l'altro per i predicati (``is_compact_env`` vuole tutti i punti del
    # pattern liste, e un gruppo ha una stringa in coda), quindi senza questo
    # caso l'annidamento passerebbe muto.
    if has_compact_frame(form) and looks_like_bp_group(form[0]):
        bag.add(path + (0,),
                f"{label}: forma compatta col 'pattern' scritto come BP group "
                "'[points, interp]' — l'annidamento non esiste. "
                "L'interpolazione della forma compatta e' il suo quarto "
                "elemento posizionale.",
                code="bp-group-nested", prefer_value=True)
        return True
    if is_compact_env(form):
        return False
    if not any(looks_like_bp_group(z) for z in form):
        return False
    prev: Optional[float] = None
    for i, zone in enumerate(form):
        if looks_like_bp_group(zone):
            _check_bp_group(bag, path + (i,), zone, f"{label} zona {i}",
                            engine_path, units, prev_time=prev)
        last = _zone_last_time(zone)
        if last is not None:
            prev = last
    return True


def _check_ramp(bag: Bag, path: KeyPath, r: Any, label: str,
                require_stop: bool) -> None:
    if not isinstance(r, dict):
        bag.add(path, f"{label}: 'ramp' e' un dict {{start, stop, step}}.",
                code="ramp-type")
        return
    extra = set(r) - {"start", "stop", "step"}
    if extra:
        bag.add(path, f"{label}: ramp, chiavi non ammesse {sorted_keys(extra)}.",
                code="ramp-keys")
    if "start" not in r:
        bag.add(path, f"{label}: ramp senza 'start'.", code="ramp-start")
    if require_stop and ("stop" not in r or "step" not in r):
        bag.add(path,
                f"{label}: la ramp di un asse richiede start, stop e step "
                "(le forme aperte valgono solo in spread).",
                code="ramp-incomplete")
    st = _num(r.get("step"))
    if st is not None and st <= 0:
        bag.add(path + ("step",),
                f"{label}: 'step' deve essere > 0 (la direzione la danno "
                "start/stop).",
                code="ramp-step", prefer_value=True)


def _check_sweep(bag: Bag, doc: Document, m: StudyModel, spath: KeyPath) -> None:
    sweep = doc.get(spath)
    if not isinstance(sweep, dict):
        return
    if "combine" in sweep:
        bag.add(spath + ("combine",),
                "sweep.combine non esiste piu': lo sweep fa solo il prodotto "
                "cartesiano. L'accoppiamento degli assi (ex parallel) vive nel "
                "processo stack — stessa strategy-X e stesso n.",
                code="sweep-combine",
                data={"fix": {"kind": "remove-key", "path": list(spath + ("combine",))}})
    mode = sweep.get("mode")
    if mode is not None and mode not in EI.SWEEP_MODES:
        bag.add(spath + ("mode",),
                f"mode '{mode}' non valido (discrete | envelope | both).",
                code="bad-enum", prefer_value=True)
    for k in ("plateau", "transition"):
        v = _num(sweep.get(k)) if sweep.get(k) is not None else None
        if sweep.get(k) is not None and (v is None or v <= 0):
            bag.add(spath + (k,), f"'{k}' deve essere un numero > 0 (secondi).",
                    code="bad-timing", prefer_value=True)
    n_axes = len(m.axes)
    orders = sweep.get("orders")
    if isinstance(orders, list):
        for i, o in enumerate(orders):
            if not isinstance(o, int) or o < 0 or (n_axes and o > n_axes):
                bag.add(spath + ("orders", i),
                        f"order {o!r} fuori range: con {n_axes} assi gli ordini "
                        f"validi sono 0..{n_axes}.",
                        code="bad-order", prefer_value=True)
    orderings = sweep.get("orderings")
    if isinstance(orderings, list):
        names = set(m.axes)
        for i, ordering in enumerate(orderings):
            if not isinstance(ordering, list):
                continue
            if len(ordering) < 2:
                bag.add(spath + ("orderings", i),
                        f"orderings: la voce {ordering!r} ha meno di 2 assi; "
                        "un ordering e' una sequenza lento->veloce e richiede "
                        "almeno 2 assi. Per muovere un solo asse usa "
                        "'orders: [1]'.",
                        code="ordering-min-axes", prefer_value=True)
            seen: set = set()
            for j, ax in enumerate(ordering):
                if isinstance(ax, (list, dict)):
                    # anche ``[density, [pan]]`` scritto a meta'
                    bag.add(spath + ("orderings", i, j),
                            f"orderings: asse sconosciuto {ax!r} (dichiarati: "
                            f"{sorted_keys(names)}).",
                            code="unknown-axis", prefer_value=True)
                    continue
                if names and ax not in names:
                    sug = _suggest(str(ax), sorted_keys(names))
                    extra = f" Forse '{sug}'?" if sug else ""
                    bag.add(spath + ("orderings", i, j),
                            f"orderings: asse sconosciuto '{ax}' (dichiarati: "
                            f"{sorted_keys(names)}).{extra}",
                            code="unknown-axis", prefer_value=True,
                            data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
                if ax in seen:
                    bag.add(spath + ("orderings", i, j),
                            f"orderings: asse duplicato '{ax}'.",
                            code="dup-axis", prefer_value=True)
                seen.add(ax)

    # Ridondanza di ``orders`` esplicito rispetto a ``orderings`` (regola di
    # study_spec._validate): con orderings popolato, un ``orders`` scritto che
    # non aggiunge nessuna combinazione automatica nuova — dedup per sequenza
    # esatta, non per set — non fa nulla ed e' errore al parse. Copre sia
    # ``orders: []`` sia un ``orders: [k]`` interamente deduplicato.
    has_orderings = (isinstance(orderings, list)
                     and any(isinstance(o, list) and o for o in orderings))
    if isinstance(orders, list) and has_orderings:
        decl = list(m.axes)
        ordering_seqs = {tuple(o) for o in orderings if isinstance(o, list)
                         and not any(isinstance(ax, (list, dict)) for ax in o)}
        auto_seqs = {
            combo
            for o in orders
            if isinstance(o, int) and o > 0
            for combo in itertools.combinations(decl, o)
        }
        if not (auto_seqs - ordering_seqs):
            bag.add(spath + ("orders",),
                    "sweep.orders e' ridondante: con 'orderings' popolato non "
                    "aggiunge nessuna combinazione automatica nuova (dedup per "
                    "sequenza esatta). Rimuovi 'orders' oppure indica ordini "
                    "che generino combinazioni non gia' negli orderings.",
                    code="orders-redundant",
                    data={"fix": {"kind": "remove-key",
                                  "path": list(spath + ("orders",))}})
    _check_orderings_discrete(bag, doc, spath, sweep)


def _has_orderings(orderings: Any) -> bool:
    """``orderings`` popolato: almeno una voce non vuota. ``orderings: []`` e'
    la forma con cui uno stream spegne le traversate, e non conta."""
    return (isinstance(orderings, list)
            and any(isinstance(o, list) and o for o in orderings))


def _check_orderings_discrete(bag: Bag, doc: Document, spath: KeyPath,
                              sweep: Dict[str, Any]) -> None:
    """``orderings`` sotto ``mode: discrete``: senza effetto, e con ``orders``
    assente la generazione a zero (gl-ls #48).

    Due regole del runtime che, prese una alla volta, sono giuste. La prima e'
    di ``study_spec``: con ``orderings`` popolato e ``orders`` assente,
    ``orders`` vale ``[]`` — chi ha scelto le combinazioni non se ne vede
    aggiungere altre. La seconda e' di ``generate_discrete_variants``: il ramo
    discrete legge solo ``orders``, perche' gli orderings sono traversate
    *temporali* e vivono nel ramo envelope. Insieme, in ``mode: discrete`` — il
    default — lo sweep non genera niente, e nessuno lo dice.

    Il runtime valida il documento *merged* per stream: un override che passa a
    ``discrete`` eredita gli orderings del documento. Lo stream pero' parla
    solo se tocca la coppia (``mode`` o ``orderings``); altrimenti il rilievo
    e' del documento, e l'ha gia' avuto."""
    in_stream = spath[:1] == ("streams",)
    if in_stream:
        if "mode" not in sweep and "orderings" not in sweep:
            return
        doc_sweep = doc.get(("sweep",))
        eff = {**doc_sweep, **sweep} if isinstance(doc_sweep, dict) else dict(sweep)
    else:
        eff = sweep
    if eff.get("mode", "discrete") != "discrete" or not _has_orderings(
            eff.get("orderings")):
        return
    own_orderings = "orderings" in sweep
    site = spath + (("orderings",) if own_orderings else ("mode",))
    label = (f"streams['{spath[1]}'].sweep" if in_stream else "sweep")
    come = "mode: discrete" if "mode" in eff else "mode: discrete (il default)"
    if "orders" in eff:
        msg = (f"{label}: gli 'orderings' sotto '{come}' non hanno effetto — "
               "il ramo discrete legge solo 'orders', e le varianti le "
               "generano solo quelli. Gli orderings sono traversate temporali: "
               "per quelle usa 'mode: envelope' (o 'both'), altrimenti toglili.")
    else:
        msg = (f"{label}: gli 'orderings' sotto '{come}' non hanno effetto, e "
               "con 'orders' assente lo azzerano — con 'orderings' popolato "
               "'orders' vale [], quindi lo sweep non genera nessuna variante, "
               "in silenzio. Gli orderings sono traversate temporali: per "
               "quelle usa 'mode: envelope' (o 'both'); per le varianti "
               "discrete togli 'orderings' (orders torna a [1..n]) o dichiara "
               "'orders'.")
    bag.add(site, msg, types.DiagnosticSeverity.Warning,
            code="orderings-discrete",
            data={"fix": {"kind": "orderings-discrete", "sweep": list(spath),
                          "remove": own_orderings}})


def _check_stack(bag: Bag, doc: Document, m: StudyModel, prefix: KeyPath) -> None:
    spath = prefix + ("stack",)
    stack = doc.get(spath)
    if not isinstance(stack, dict):
        return
    unit = stack.get("unit")
    if unit is not None and unit not in EI.X_UNITS:
        opts = " | ".join(sorted(EI.X_UNITS))
        bag.add(spath + ("unit",),
                f"stack: unit '{unit}' non ammessa ({opts}). 'hz' = frequenza di "
                "generazione, 's' = periodo in secondi, 'bpm' = battiti al minuto.",
                code="bad-unit", prefer_value=True)
    axis_names = set(m.axes)
    for name, cfg in stack.items():
        if name in STACK_RESERVED or cfg is None:
            continue
        epath = spath + (name,)
        if not prefix and axis_names and name not in axis_names:
            sug = _suggest(name, sorted_keys(axis_names))
            extra = f" Forse '{sug}'?" if sug else ""
            bag.add(epath,
                    f"stack: asse sconosciuto '{name}' (dichiarati in 'axes:': "
                    f"{sorted_keys(axis_names)}).{extra}",
                    code="unknown-axis",
                    data={"fix": {"kind": "rename", "new": sug}} if sug else None)
        if isinstance(cfg, dict) and ("rand" in cfg or "cps" in cfg):
            bag.add(epath,
                    f"stack: asse '{name}', i wrapper 'rand:'/'cps:' non esistono "
                    "piu': dichiara la camminata piatta (base/range/seed diretti).",
                    code="rand-wrapper",
                    data={"fix": {"kind": "flatten-wrapper", "path": list(epath)}})
            continue
        if not isinstance(cfg, dict) or "base" not in cfg:
            bag.add(epath,
                    f"stack: asse '{name}' deve avere una camminata con 'base' "
                    "(banda nell'unita' di 'unit': hz, default | s | bpm). Un asse "
                    "assente dal blocco 'stack:' resta 'linear' (n dalla Y).",
                    code="walk-no-base")
            continue
        extra = set(cfg) - _WALK_ALLOWED
        if extra:
            bag.add(epath,
                    f"stack: asse '{name}', chiavi non ammesse {sorted_keys(extra)} "
                    "(solo base/range/seed/unit/distribution/drift). 'curve' va "
                    "dentro l'Env di base/range.",
                    code="walk-keys")
        u = cfg.get("unit")
        if u is not None and u not in EI.X_UNITS:
            opts = " | ".join(sorted(EI.X_UNITS))
            bag.add(epath + ("unit",),
                    f"stack: asse '{name}', unit '{u}' non ammessa ({opts}).",
                    code="bad-unit", prefer_value=True)
        _check_band(bag, doc, epath, cfg, f"stack.{name}")
        _check_walk_runaway(bag, doc, m, epath, cfg, name)


def _check_walk_runaway(bag: Bag, doc: Document, m: StudyModel,
                        epath: KeyPath, cfg: Dict[str, Any], name: str) -> None:
    """Stima anti-runaway: banda che genererebbe troppi breakpoint.

    La durata da cui dipende la stima e' quella *risolta dello stream* a cui la
    camminata appartiene (granstudies #42): due stream dello stesso documento
    possono averne una diversa, e il top-level non esiste piu'."""
    from . import convert

    in_stream = epath[:1] == ("streams",)
    duration = m.duration_for(epath[1] if in_stream else None)
    if duration is None or duration <= 0:
        return
    walk = m.walk_for(name) if not in_stream else None
    unit = (cfg.get("unit") if isinstance(cfg.get("unit"), str)
            else (walk.unit if walk else (m.stack_unit or "hz")))
    if unit not in EI.X_UNITS:
        return
    bpts = convert.env_points(cfg.get("base"))
    rpts = convert.env_points(cfg.get("range")) if cfg.get("range") is not None else [(0.0, 0.0)]
    if bpts is None or rpts is None:
        return
    mids = []
    nonpos = None
    for t in sorted({t for t, _ in bpts} | {t for t, _ in rpts}):
        lo = convert.env_eval(bpts, t)
        w = convert.env_eval(rpts, t)
        if lo <= 0 or lo + w <= 0:
            nonpos = (t, lo)
        mids.append(lo + w / 2.0)
    if nonpos is not None:
        label = {"hz": "frequenza", "s": "periodo", "bpm": "bpm"}[unit]
        bag.add(epath + ("base",),
                f"stack.{name}: {label} non positiva ({nonpos[1]:g}) nella banda — "
                "passo infinito o nullo, il walk andrebbe in errore.",
                code="walk-nonpositive", prefer_value=True)
        return
    mean = sum(mids) / len(mids)
    steps = {"hz": lambda v: 1.0 / v, "s": lambda v: v, "bpm": lambda v: 60.0 / v}
    step = steps[unit](mean)
    if step <= 0:
        return
    est = duration / step
    if est > MAX_WALK_POINTS:
        quanti = int(est) if math.isfinite(est) else "infiniti"
        bag.add(epath + ("base",),
                f"stack.{name}: ~{quanti} breakpoint stimati (> {MAX_WALK_POINTS}) "
                f"su duration={duration:g}s — il walk andrebbe in errore "
                "anti-runaway.",
                types.DiagnosticSeverity.Warning, code="walk-runaway",
                prefer_value=True)


def _check_versions(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Blocco ``versions:`` (batteria di studi). Le chiavi riservate
    ``onset``/``duration``/``chunk`` non sono variabili del prodotto cartesiano
    (niente guardia generatore/referenziata). Qui si valida ``chunk``, intero
    ``>= 1`` (raggruppamento diagonale), non bool ne' float, e che ci sia un
    passo: senza ``onset`` lo da' ``duration``."""
    vpath: KeyPath = ("versions",)
    versions = doc.get(vpath)
    if not isinstance(versions, dict):
        return
    if "chunk" in versions:
        cv = versions.get("chunk")
        # bool e' sottoclasse di int: va escluso esplicitamente
        if isinstance(cv, bool) or not isinstance(cv, int) or cv < 1:
            bag.add(vpath + ("chunk",),
                    "versions.chunk deve essere un intero >= 1 (raggruppamento "
                    "diagonale delle combinazioni in blocchi consecutivi), non "
                    "un bool ne' un float.",
                    code="versions-chunk", prefer_value=True)

    assi = set(versions) - set(VERSIONS_RESERVED)
    # lasciato vuoto e' un blocco che si sta scrivendo, e gli assi puo' metterli
    # una combinazione di ``for_each:``
    if versions and not assi and not any(
            p.split(".")[0] == "versions"
            and p.split(".")[1:2] not in [[k] for k in VERSIONS_RESERVED]
            for p in manopole.scritti_da_for_each(doc.data)):
        bag.add(vpath,
                "versions: servono assi oltre alle chiavi riservate "
                "'onset'/'duration'/'chunk'. Dichiara almeno un asse, es. "
                "'d: {values: [1, 2, 3]}'.",
                code="versions-no-axes")

    # vuote valgono assenti, e una combinazione di ``for_each:`` puo' metterle
    if (assi
            and all(versions.get(k) is None and not manopole.scrive_for_each(
                doc.data, f"versions.{k}") for k in ("onset", "duration"))
            and not m.has_top_duration):    # quella offre gia' di spostarsi qui
        bag.add(vpath,
                "versions: senza 'versions.onset' serve 'versions.duration' "
                "come passo per concatenare le versioni. Aggiungi 'duration: "
                "<secondi>' dentro 'versions:', oppure 'onset' per posizionarle "
                "a mano. La 'base.duration' non vale: e' la durata di uno "
                "stream, non il passo delle versioni.",
                code="versions-no-step")

    # discriminatore d'asse: ogni chiave non riservata e' un asse ortogonale.
    # Il valore ne sceglie la forma (riconoscimento banda-vs-bundle).
    for name, val in versions.items():
        if name in VERSIONS_RESERVED:
            continue
        form, seq, bundle = _versions_axis_form(val)
        if form == "mixed":
            bag.add(vpath + (name,),
                    f"versions: asse '{name}' misto — manopole a sequenza "
                    f"{sorted_keys(seq)} accanto a stati/bundle "
                    f"{sorted_keys(bundle)}. Un "
                    "asse e' o co-variante (Forma 1: dict di sequenze "
                    "values/ramp/banda/lista) o a stati (Forma 2: dict di bundle), "
                    "non entrambi.",
                    code="versions-mixed-axis")
    _check_versions_lette(bag, doc, versions)


def _check_versions_lette(bag: Bag, doc: Document,
                          versions: Dict[Any, Any]) -> None:
    """Ogni manopola di ``versions:`` dev'essere letta da un'espressione
    (``versions.parse_version_axes``): sulla sua chiave, una volta."""
    letti = _letti_dal_comando(doc, "versions")
    # letta solo dal ``let:`` di documento, dove manca: e' gia' un nome ignoto
    let = doc.get(("let",))
    dette = manopole.nomi_usati(let) - set(_let_names(let))
    for asse, val in versions.items():
        if asse in VERSIONS_RESERVED or manopole.scrive_for_each(
                doc.data, f"versions.{asse}"):
            continue
        form, seq, bundle = _versions_axis_form(val)
        # un asse malformato si ferma prima, e non per questo
        if form == "single" and isinstance(val, (dict, list)):
            nomi = [(asse,)]
        elif form == "form1" and len(seq) == len(val):
            nomi = [(asse, k) for k in seq]
        elif form == "form2" and len(bundle) == len(val):
            nomi = [(asse, stato, k) for stato in bundle for k in val[stato]]
        else:
            continue
        for kp in nomi:
            nome = kp[-1]
            if (nome in letti or nome in dette or nome == exprlang.LINEAR_ENV_KEY
                    or nome in exprlang.CONSTANT_NAMES or nome in ("i", "n")):
                continue        # quelli riservati il runtime li ferma per altro
            dette.add(nome)
            bag.add(("versions",) + kp,
                    f"versions: la manopola '{nome}' non e' referenziata da "
                    "nessuna espressione del documento. Usala in un nodo-expr "
                    f"(es. \"expr: '{nome}'\") oppure toglila dal blocco.",
                    code="versions-unreferenced")


def _is_versions_sequence(sub: Any) -> bool:
    """Un valore di sotto-chiave di un asse ``versions:`` e' una *sequenza*
    (manopola co-variante, Forma 1) se e' una lista o un dict-generatore
    (``values``/``ramp``/banda) — lo stesso riconoscimento banda-vs-bundle
    dell'engine. Un dict non-generatore e' invece un *bundle* (stato, Forma 2)."""
    if isinstance(sub, list):
        return True
    if isinstance(sub, dict) and any(mk in sub for mk in GEN_MARKERS):
        return True
    return False


def _versions_axis_form(val: Any):
    """``(forma, chiavi-sequenza, chiavi-bundle)`` di un asse ``versions:``.

    ``forma`` in ``{"single", "form1", "form2", "mixed", "empty"}``:
    - ``single``: generatore/lista singola -> asse a una manopola omonima
      (forma piatta storica);
    - ``form1``: dict di sole sequenze -> manopole co-varianti;
    - ``form2``: dict di soli bundle -> stati nominati;
    - ``mixed``: sequenze e bundle mescolati nello stesso asse (errore).
    """
    if not isinstance(val, dict) or any(mk in val for mk in GEN_MARKERS):
        return "single", [], []
    seq = [k for k, sub in val.items() if _is_versions_sequence(sub)]
    bundle = [k for k, sub in val.items()
              if isinstance(sub, dict) and not any(mk in sub for mk in GEN_MARKERS)]
    if seq and bundle:
        return "mixed", seq, bundle
    if bundle:
        return "form2", seq, bundle
    if seq:
        return "form1", seq, bundle
    return "empty", seq, bundle


def _versions_supplied(doc: Document, m: StudyModel) -> Dict[Any, Any]:
    """I nomi che ``versions:`` fornisce in ogni sua combinazione, con un
    segnaposto: di un asse a stati, solo quelli di tutti gli stati. Senza
    ``stack:`` il comando non parte, e non fornisce niente."""
    versions = doc.get(("versions",))
    if not isinstance(versions, dict) or not m.has_stack:
        return {}
    out: Dict[Any, Any] = {}
    for name, val in versions.items():
        if name in VERSIONS_RESERVED or not isinstance(val, (dict, list)):
            continue
        form, seq, bundle = _versions_axis_form(val)
        if form == "single":
            out[name] = 1.0
        elif form == "form1":
            out.update(dict.fromkeys(seq, 1.0))
        elif form == "form2":
            out.update((k, manopole.finto(v)) for k, v in val[bundle[0]].items()
                       if all(k in val[state] for state in bundle))
    return out


def _letti_dal_comando(doc: Document, blocco: str) -> set:
    """I nomi che il comando di ``blocco`` trova nelle espressioni del
    documento: non quelle del blocco stesso, e non quelle del ``let:`` di
    documento, che al load si risolve e sparisce."""
    return _nomi_letti(doc, {k: v for k, v in doc.data.items()
                             if k not in ("let", blocco)})


def _percorso_supplied(doc: Document, m: StudyModel) -> Dict[Any, Any]:
    """I nomi che ``percorso:`` fornisce in ogni sua istanza, con un
    segnaposto: le traiettorie, che danno sempre un numero. Niente se il
    comando si ferma comunque (``percorso.parse_percorso``): senza ``stack:``,
    senza una timeline, con una traiettoria che rifiuta."""
    percorso = doc.get(("percorso",))
    if not isinstance(percorso, dict) or not m.has_stack:
        return {}
    onset = percorso.get("onset")
    if "onset" in percorso:
        if {"arco", "passo"} & set(percorso) or not isinstance(onset, dict):
            return {}
        ramp, values = onset.get("ramp"), onset.get("values")
        k = percorso.get("k", len(values) if isinstance(values, list) else 1)
        if (not _is_int(k) or k < 1
                or isinstance(values, list) and k != len(values)
                or not ("k" in percorso or "values" in onset or "n" in onset
                        or isinstance(ramp, dict) and "step" in ramp)):
            return {}
    elif not {"arco", "passo"} <= set(percorso) or "k" in percorso:
        return {}
    nomi = [k for k in percorso if k not in manopole.PERCORSO_RESERVED]
    letti = _letti_dal_comando(doc, "percorso")
    if not all(k in letti and k not in ("i", "n") and _is_traiettoria(percorso[k])
               for k in nomi):
        return {}
    return dict.fromkeys(nomi, 1.0)


def _is_traiettoria(cfg: Any) -> bool:
    """Uno scalare, una banda senza ``n`` o un nodo-expr
    (``percorso._trajectory``)."""
    if not isinstance(cfg, dict):
        return _is_number(cfg)
    if "values" in cfg or "ramp" in cfg:
        return False
    return ("base" not in cfg if "expr" in cfg
            else "base" in cfg and set(cfg) <= _LET_BAND_KEYS)


def _check_gain_compensation(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Blocco top-level opzionale ``gain_compensation:`` (granstudies
    ``gainmap.parse_config``). Due sole chiavi: ``alpha`` in ``[0, 1]`` e
    ``max_shift`` ``> 0`` (dB) — i bound che il runtime da' solo al parse. La
    compensazione vale solo sui documenti multi-stream — ``stack:``,
    ``versions:`` e ``percorso:`` (granstudies#36: e' proprio il percorso, che
    di stack ne mette molti nel tempo, il caso d'uso principale) — altrove il
    blocco e' inerte (hint informativo). Le chiavi estranee (es. un refuso
    ``alfa:``) le intercetta ``_check_unknown_keys`` sul contesto chiuso."""
    gpath: KeyPath = ("gain_compensation",)
    gc = doc.get(gpath)
    if not isinstance(gc, dict):
        return
    if "alpha" in gc:
        a = _num(gc.get("alpha"))
        if a is None or not (0.0 <= a <= 1.0):
            bag.add(gpath + ("alpha",),
                    "gain_compensation.alpha deve essere un numero in [0, 1] "
                    "(0 = nessuna correzione, 1 = stream contemporanei appaiati).",
                    code="gain-compensation-alpha", prefer_value=True)
    if "max_shift" in gc:
        ms = _num(gc.get("max_shift"))
        if ms is None or ms <= 0:
            bag.add(gpath + ("max_shift",),
                    "gain_compensation.max_shift deve essere un numero > 0 "
                    "(tetto in dB alla correzione del singolo stream).",
                    code="gain-compensation-max-shift", prefer_value=True)
    multistream = (m.has_stack
                   or doc.get(("versions",)) is not None
                   or doc.get(("percorso",)) is not None)
    if not multistream:
        bag.add(gpath,
                "gain_compensation e' dichiarato ma lo studio non ha 'stack:', "
                "'versions:' ne' 'percorso:': senza documenti multi-stream la "
                "compensazione e' inerte (la correzione e' relativa, uno stream "
                "da solo non maschera nessuno).",
                types.DiagnosticSeverity.Hint, code="gain-compensation-inert")


def _check_streams(bag: Bag, doc: Document, m: StudyModel) -> None:
    streams = doc.get(("streams",))
    if not isinstance(streams, dict):
        return
    for name, cfg in streams.items():
        if not isinstance(cfg, dict):
            continue
        spath: KeyPath = ("streams", name)
        _check_stack(bag, doc, m, spath)
        _check_sweep(bag, doc, m, spath + ("sweep",))
        if isinstance(cfg.get("base"), dict):
            _check_engine_block(bag, doc, m, spath + ("base",))
        if "spread" in cfg:
            spread = _merged_spread(doc.get(("spread",)), cfg.get("spread"))
            if spread is not None:
                _check_spread(bag, doc, m, spath + ("spread",), spread, name)


def _over_entry_kp(spath: KeyPath, oe) -> KeyPath:
    """Key-path documento rappresentativo di una entry-over (per span a livello
    di path): la chiave annidata se c'e', altrimenti la prima chiave puntata."""
    key = oe.whole_key if oe.whole_key is not None else oe.doc_keys[0]
    return spath + oe.doc_key_paths[key]


def _over_marker_kp(spath: KeyPath, oe, marker: str) -> KeyPath:
    """Key-path documento del valore di un marcatore della strategy: la chiave
    puntata del frammento se il marcatore arriva da li', altrimenti il campo
    annidato sotto la chiave-path."""
    if marker in oe.marker_keys:
        return spath + oe.doc_key_paths[oe.marker_keys[marker]]
    if oe.whole_key is not None:
        return spath + oe.doc_key_paths[oe.whole_key] + (marker,)
    return _over_entry_kp(spath, oe)


def _check_global_spread(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Blocco ``spread:`` top-level (issue #34): default che le entry di
    ``streams:`` con la chiave ``spread`` ereditano via deep-merge. Da solo
    puo' essere parziale (es. solo un path in `over`, senza n proprio): la
    validazione del conteggio resta alle entry, dove avviene il merge —
    qui si controllano solo path/strategy/expr, come per uno spread normale.
    Senza ``over`` non c'e' niente da controllare qui: quel che c'e' lo giudica
    ogni entry, fuso col suo."""
    spread = doc.get(("spread",))
    if isinstance(spread, dict) and over_items(spread):
        _check_spread(bag, doc, m, ("spread",), spread, "(globale)", require_n=False)


def _check_spread(bag: Bag, doc: Document, m: StudyModel, spath: KeyPath,
                  spread: Any, entry: str, require_n: bool = True) -> None:
    if not isinstance(spread, dict):
        return
    raw_n = spread.get("n")
    scritto = doc.get(spath)
    scritto = scritto if isinstance(scritto, dict) else {}
    visto = manopole.spread_iniettato(doc, spath)
    fuori_n = manopole.in_scope_del_nodo(doc, spath, scritto.get("n"))
    n_noto = _n_noto(doc, spath, raw_n, fuori_n)
    n_decl = _check_spread_n(bag, spath, visto.get("n"), fuori_n)
    if not n_noto:
        n_decl = None       # quello a riposo non e' il conteggio che gira
    # forma annidata ``over: {...}`` + chiavi dotted ``over.<path>`` al primo
    # livello (granstudies ``_expand_spread_dotted``): stesse entry, fuse
    items = over_items(spread)
    if not items:
        bag.add(spath, f"Entry-spread '{entry}': manca 'over' "
                "({path puntato: strategy}).", code="spread-no-over")
        return

    entries = expand_over_items(items)
    owned: List[Tuple[str, int]] = []
    expr_entries: List[str] = []
    senza_n = raw_n is None
    for oe in entries.values():
        _check_over_path(bag, m, _over_entry_kp(spath, oe), oe.path)
        strat = oe.strategy
        if not isinstance(strat, dict):
            bag.add(_over_entry_kp(spath, oe),
                    f"spread.over['{oe.path}']: serve una strategy (dict: values "
                    "| ramp | banda | expr), non un valore nudo.",
                    code="spread-strategy")
            continue
        if exprlang.is_corredo(strat):
            senza_n = False     # la strategy c'era, ed e' quella sbagliata
            _report_corredo_strategy(bag, spath, oe)
            continue
        markers = [k for k in _SPREAD_MARKERS if k in strat]
        if len(markers) != 1:
            _report_strategy_count(bag, spath, oe, markers)
            continue
        mk = markers[0]
        if mk == "values":
            vals = strat.get("values")
            if isinstance(vals, list):
                owned.append((oe.path, len(vals)))
            else:
                bag.add(_over_marker_kp(spath, oe, "values"),
                        f"spread.over['{oe.path}']: 'values' deve essere una lista.",
                        code="spread-strategy", prefer_value=True)
        elif mk == "ramp":
            r = strat.get("ramp")
            _check_ramp(bag, _over_marker_kp(spath, oe, "ramp"), r,
                        f"spread.over['{oe.path}']", require_stop=False)
            if isinstance(r, dict) and {"start", "stop", "step"} <= set(r):
                c = ramp_count(r)
                if c is not None:
                    owned.append((oe.path, c))
        elif mk == "base":
            _check_band(bag, doc, _over_entry_kp(spath, oe), strat,
                        f"spread.over['{oe.path}']",
                        locate=lambda *ks, _oe=oe: (_over_entry_kp(spath, _oe) if not ks
                                                    else _over_marker_kp(spath, _oe, ks[0]) + tuple(ks[1:])))
            nn = strat.get("n")
            if isinstance(nn, int) and not isinstance(nn, bool):
                owned.append((oe.path, nn))
        elif mk == "expr":
            expr_entries.append(oe.path)

    # il gate esiste solo se l'Env di 'n' regge: con un picco malformato il
    # runtime si ferma prima, in _resolve_n, e non arriva mai a scriverlo
    if n_decl is not None and is_n_env(raw_n):
        _check_n_env_gate(bag, doc, spath, entries)

    counts = {c for _, c in owned}
    if n_decl is not None:
        counts.add(n_decl)

    # ``n`` effettivo, se si conosce: quello scritto, o quello che una strategy
    # possiede. Un default globale non genera niente da solo, e l'``n`` che
    # vale e' della entry che lo eredita.
    n_eff = (next(iter(counts)) if len(counts) == 1 and require_n
             and (n_decl is not None or raw_n is None or not n_noto) else None)
    # le manopole di voce qui non si vedono: il runtime le inietta nello stream
    # generato, dopo aver valutato lo spread
    visti = expand_over_items(over_items(visto))
    scritti = expand_over_items(over_items(scritto))
    for path in expr_entries:
        qui = scritti[path].strategy if path in scritti else None
        _check_spread_expr(bag, doc, spath, visti[path], n_eff,
                           manopole.in_scope_del_nodo(doc, spath, qui))
    _check_spread_let(bag, doc, spath, visto, n_eff, scritto.get("let"))

    if len(counts) > 1:
        det = ", ".join(f"{p}: {c}" for p, c in owned)
        if n_decl is not None:
            det = f"n: {n_decl}" + (f", {det}" if det else "")
        bag.add(spath,
                f"Entry-spread '{entry}': conteggi discordanti ({det}) — "
                "spread.n e i conteggi posseduti devono coincidere.",
                code="spread-count")
    elif not counts and require_n and senza_n:
        bag.add(spath,
                f"Entry-spread '{entry}': nessuna fonte per n — dichiara "
                "'n:' oppure una strategy che possiede il conteggio "
                "(values, ramp piena, banda con n).",
                code="spread-no-n")


def _report_corredo_strategy(bag: Bag, spath: KeyPath, oe) -> None:
    bag.add(_over_entry_kp(spath, oe),
            f"spread: il path '{oe.path}' dichiara un corredo — un corredo non "
            "e' una strategy: si dichiara in un 'let:' e si legge per indice. "
            "Rimedio: per un valore per voce scritto a mano usa 'values'; per "
            "leggere un corredo, dichiaralo nel 'let:' di gruppo e usa "
            "\"{expr: 'ratio[i]'}\".",
            code=codes.CORREDO)


def _report_strategy_count(bag: Bag, spath: KeyPath, oe, markers: List[str]) -> None:
    if markers:
        srcs = ", ".join(str(oe.marker_keys.get(mk, oe.whole_key or oe.path))
                         for mk in markers)
        bag.add(_over_entry_kp(spath, oe),
                f"spread.over['{oe.path}']: piu' strategy sullo stesso path "
                f"({srcs}) — esattamente una tra values | ramp | banda | expr.",
                code="spread-strategy")
    else:
        bag.add(_over_entry_kp(spath, oe),
                f"spread.over['{oe.path}']: serve esattamente una strategy tra "
                "values | ramp | banda (base/range) | expr (nessuna trovata).",
                code="spread-strategy")


def _n_noto(doc: Document, spath: KeyPath, raw_n: Any,
            fuori: Manopole) -> bool:
    """``n`` vale quello che c'e' scritto: nessuna espressione su un nome che si
    muove, nessuna combinazione di ``for_each:`` che riscrive lo spread."""
    return (fuori.note(manopole.nomi_usati({"n": raw_n}))
            and not manopole.scrive_for_each(doc.data, ".".join(map(str, spath)))
            and not manopole.scrive_for_each(doc.data, "spread"))


def _check_spread_n(bag: Bag, spath: KeyPath, raw_n: Any,
                    fuori: Manopole) -> Optional[int]:
    """``spread.n`` normalizzato: intero >= 1, Env (il picco), o nodo-expr
    valutato (percorso-v1).

    Nel nodo-expr il runtime non inietta ``i``/``n`` (li possiede lo spread) e
    nemmeno le manopole di voce di ``spread.let``, che al momento in cui ``n``
    si calcola non esistono ancora. Inietta invece le manopole di **documento e
    di gruppo**: ``n: {expr: "k"}`` con ``k`` nel ``let:`` funziona, ed e' la
    forma con cui ``n: {expr: "len(ratio)"}`` lega la popolazione a un corredo.
    ``raw_n`` le ha gia' nel suo ``let`` (``manopole.spread_iniettato``).
    """
    if raw_n is None:
        return None
    if is_n_env(raw_n):
        return _check_spread_n_env(bag, spath, raw_n)
    if exprlang.is_expr_node(raw_n):
        try:
            text, let = exprlang.parse_expr_node(raw_n)
        except ValueError as e:
            bag.add(spath + ("n",), str(e), code="expr", prefer_value=True)
            return None
        try:
            out = exprlang.eval_expr(text, {**fuori.valori, **let})
        except ValueError as e:
            ereditato = bag.doc.get(spath + ("n",)) is None
            if fuori.crede(e, let) and not (ereditato and bag.detto(str(e))):
                bag.add(spath + ("n",), str(e), code="expr", prefer_value=True)
            return None
        if not fuori.note(manopole.nomi_usati(raw_n)):
            return None
        if isinstance(out, float) and out.is_integer():
            out = int(out)
        if not isinstance(out, int) or isinstance(out, bool) or out < 1:
            bag.add(spath + ("n",),
                    f"spread.n: l'espressione deve dare un intero >= 1 "
                    f"(valutato {out!r}).",
                    code="bad-n", prefer_value=True)
            return None
        return out
    if not isinstance(raw_n, int) or isinstance(raw_n, bool) or raw_n < 1:
        bag.add(spath + ("n",),
                "spread.n deve essere un intero >= 1, un envelope o un nodo-expr.",
                code="bad-n", prefer_value=True)
        return None
    return raw_n


def _check_spread_n_env(bag: Bag, spath: KeyPath, raw_n: Any) -> Optional[int]:
    """``spread.n`` come Env: il numero di voci *udibili* varia nel tempo.

    Il conteggio che entra nel confronto coi posseduti di ``over`` e' il
    **picco** arrotondato in su (runtime ``spread._n_env_peak``): le voci si
    generano tutte fino al massimo di ``n(t)`` e un gate su ``base.volume`` le
    accende e spegne."""
    values = n_env_values(raw_n)
    if values is None:
        bag.add(spath + ("n",),
                "spread.n come envelope: i punti vogliono valori numerici "
                "(quante voci a quell'istante) — la forma compatta a cicli qui "
                "non vale.",
                code="bad-n", prefer_value=True)
        return None
    peak = max(values)
    if math.ceil(peak) < 1:
        bag.add(spath + ("n",),
                f"spread.n come envelope: il picco deve arrivare almeno a 1 "
                f"voce (massimo {peak:g}) — non ci sarebbe niente da generare.",
                code="bad-n", prefer_value=True)
        return None
    return math.ceil(peak)


def _check_n_env_gate(bag: Bag, doc: Document, spath: KeyPath,
                      entries: Dict[str, Any]) -> None:
    """Conflitti sul volume quando ``n`` e' un Env (runtime ``_plan_entry`` /
    ``_gate_envelopes``): il gate ``clamp(n(t) - i, 0, 1)`` **genera**
    ``base.volume`` per ogni voce, quindi il volume scritto a mano e il gate
    scriverebbero lo stesso campo.

    Solo dentro una entry di ``streams:``: il blocco ``spread:`` globale e' un
    default parziale, il gate lo monta la entry che lo eredita (e che puo'
    ridichiarare ``n`` scalare)."""
    if spath[:1] != ("streams",):
        return
    if "base.volume" in entries:
        bag.add(_over_entry_kp(spath, entries["base.volume"]),
                "spread: 'n' come envelope e 'over.base.volume' scrivono "
                "entrambi il volume delle voci — tieni uno dei due, il gate di "
                "'n' o gli envelope scritti a mano in 'over'.",
                code="spread-n-gate")
        return
    volume, vkp = _gate_volume(doc, spath)
    # assente vale 0 dB, e un numero puo' metterlo ogni combinazione
    if (volume is None or _num(volume) is not None
            or any(manopole.scrive_for_each(doc.data, ".".join(map(str, kp)))
                   for kp in (vkp, spath[:-1] + ("base", "volume")))):
        return
    # di un nodo-expr il risultato non conta: le manopole entrano solo nel suo
    # ``let``, e il runtime qui trova ancora il nodo
    cosa = ("un'espressione" if exprlang.is_expr_node(volume)
            else "un envelope")
    bag.add(vkp,
            "spread: 'n' come envelope genera il gate su 'volume', ma il volume "
            f"dichiarato e' {cosa} — il gate lo sovrascriverebbe. Il livello "
            "'voce accesa' dev'essere uno scalare; per un profilo di volume "
            "proprio usa 'n' scalare e scrivi gli envelope in 'over.base.volume'.",
            code="spread-n-gate", prefer_value=True)


def _gate_volume(doc: Document, spath: KeyPath) -> Tuple[Any, KeyPath]:
    """Il livello 'voce accesa' del gate e dov'e' scritto: il ``base.volume``
    della entry se la entry lo dichiara, altrimenti quello del documento
    (runtime ``_plan_entry``, che riceve ``base_volume`` da ``resolve_streams``)."""
    entry_base = doc.get(spath[:-1] + ("base",))
    if isinstance(entry_base, dict) and "volume" in entry_base:
        return entry_base["volume"], spath[:-1] + ("base", "volume")
    return doc.get(("base", "volume")), ("base", "volume")


_LET_BAND_KEYS = frozenset({"base", "range", "seed", "distribution", "drift"})


def _check_spread_let(bag: Bag, doc: Document, spath: KeyPath, spread: Any,
                      n: Optional[int], scritto: Any) -> None:
    """Manopole di voce ``spread.let``: solo ``expr`` (con ``i``/``n``) e banda
    (``base``); ``values``/``ramp`` sono errore (conteggio ridondante con
    ``over``). Le expr si valutano per ogni voce, con le manopole in scope.
    ``scritto`` e' il ``let`` della entry, senza quello del globale."""
    voice = spread.get("let") if isinstance(spread, dict) else None
    if not isinstance(voice, dict):
        return
    for var, node in voice.items():
        kp = spath + ("let", var)
        if not isinstance(node, dict):
            continue  # scalare/envelope disegnato costante per voce: ammesso
        bad = [mk for mk in ("values", "ramp") if mk in node]
        if bad:
            bag.add(kp,
                    f"spread.let['{var}']: {sorted(bad)} non ammesso — in "
                    "spread.let solo 'expr' (con i/n) e banda ('base'); il "
                    "conteggio e' dello spread (sarebbe ridondante con 'over').",
                    code="spread-let-form")
            continue
        if "base" in node:
            _check_band(bag, doc, kp, node, f"spread.let['{var}']")
            continue
        if exprlang.is_expr_node(node):
            _check_strategy_expr(
                bag, doc, spath, f"let:{var}", node, n,
                manopole.in_scope_del_nodo(
                    doc, spath, scritto.get(var)
                    if isinstance(scritto, dict) else None),
                _scritto_o_spread(doc, spath, kp), kp + ("expr",),
                kp + ("let",))


def _check_spread_expr(bag: Bag, doc: Document, spath: KeyPath, oe,
                       n: Optional[int], scope: Manopole) -> None:
    """Valida la strategy expr di un path di ``over``."""
    expr_kp = _scritto_o_spread(doc, spath, _over_marker_kp(spath, oe, "expr"))
    _check_strategy_expr(bag, doc, spath, oe.path, oe.strategy, n, scope,
                         expr_kp, expr_kp, _over_marker_kp(spath, oe, "let"))


def _check_strategy_expr(bag: Bag, doc: Document, spath: KeyPath, nome: str,
                         strat: Dict[str, Any], n: Optional[int],
                         scope: Manopole, node_kp: KeyPath, expr_kp: KeyPath,
                         let_kp: KeyPath) -> None:
    """Una strategy expr, di ``over`` o di ``spread.let`` (``nome`` e' allora
    ``let:<manopola>``), come il runtime la legge in ``spread._strategy``:
    estrae le bande-let (pescaggi random per-stream) prima del parse, poi
    valuta l'espressione per ogni voce."""
    dove = (f"spread.let['{nome[4:]}']" if nome.startswith("let:")
            else f"spread.over['{nome}']")
    node = strat
    rand_let: Dict[str, Any] = {}
    let = strat.get("let")
    if isinstance(let, dict):
        for var, v in let.items():
            if isinstance(v, dict) and any(k in v for k in GEN_MARKERS):
                rand_let[var] = v
                _check_let_band(bag, let_kp, var, v, dove)
        node = {**strat, "let": {k: v for k, v in let.items()
                                 if k not in rand_let}}

    reserved = sorted({"i", "n"} & set(let if isinstance(let, dict) else ()))
    if reserved:
        msg = (f"{dove} expr: {reserved} riservati (indice e "
               "conteggio degli stream generati) — ridefinirli in 'let' e' errore.")
        # il nome puo' venire da una manopola iniettata: allora il nodo non ha
        # un ``let`` suo su cui dirlo
        qui = let_kp if doc.entry(doc.written_path(let_kp)) else node_kp
        if not (node_kp == spath and bag.detto(msg)):
            bag.add(qui, msg, code="expr-reserved")
        return
    # un pescaggio-banda vale uno scalare, ma non si sa quale
    _check_voci(bag, node_kp, expr_kp, nome, node, n,
                scope.con(dict.fromkeys(rand_let, 1.0)))


def _scritto_o_spread(doc: Document, spath: KeyPath, kp: KeyPath) -> KeyPath:
    """``kp``, o la chiave ``spread`` della entry se ``kp`` viene dal blocco
    globale: il rilievo cade sullo stream che lo eredita."""
    return kp if doc.entry(doc.written_path(kp)) is not None else spath


def _check_voci(bag: Bag, node_kp: KeyPath, expr_kp: KeyPath, nome: str,
                node: Dict[str, Any], n: Optional[int], scope: Manopole) -> None:
    """Un'espressione di spread, valutata per ogni voce come
    ``spread._strategy_values``: si ferma alla prima che rompe, e la nomina.

    Con ``n`` ignoto resta la voce 0, che c'e' sempre. Un errore che dipende da
    un nome di cui non si sa il valore non si riporta, e uno ereditato dal
    globale nemmeno, se sta gia' la'. ``node`` ha gia' le manopole nei ``let``
    (``manopole.spread_iniettato``)."""
    try:
        text, let = exprlang.parse_expr_node(node)
    except ValueError as e:
        bag.add(node_kp, str(e), code="expr", prefer_value=True)
        return
    if n is None:
        scope = scope.con({"n": 2})
    voci = min(n or 1, MAX_VOCI) if "i" in manopole.nomi_usati(node) else 1
    for i in range(voci):
        try:
            exprlang.eval_expr(text, {**scope.valori, **let, "i": i,
                                      "n": n or 2})
        except ValueError as e:
            if i and isinstance(e, exprlang.PotenzaFuoriScala):
                return      # la guardia e' nostra: il runtime calcola
            if not scope.crede(e, let):
                continue
            if node_kp[2:] == ("spread",) and bag.detto(str(e)):
                return
            voce = f"spread: {nome}, voce {i + 1} di {n}: " if n else ""
            bag.add(expr_kp if bag.doc.entry(bag.doc.written_path(expr_kp))
                    else node_kp, voce + str(e), code="expr", prefer_value=True)
            return


def _check_let_band(bag: Bag, kp: KeyPath, var: str, node: Dict[str, Any],
                    dove: str) -> None:
    """Regole della banda-let (runtime ``spread._let_band``): unico generatore
    ammesso la banda (``base``), senza ``n`` proprio, solo chiavi-banda."""
    markers = sorted(k for k in GEN_MARKERS if k in node)
    if markers != ["base"]:
        bag.add(kp,
                f"{dove} expr, 'let.{var}' usa {markers} — in "
                "'let' l'unico generatore ammesso e' la banda ('base').",
                code="expr-let-band")
        return
    if "n" in node:
        bag.add(kp,
                f"{dove} expr, 'let.{var}' dichiara 'n' — il "
                "conteggio e' dello spread, la banda-let pesca un valore per stream.",
                code="expr-let-band")
        return
    extra = set(node) - _LET_BAND_KEYS
    if extra:
        bag.add(kp,
                f"{dove} expr, 'let.{var}': chiavi non ammesse "
                f"{sorted_keys(extra)} (solo {sorted(_LET_BAND_KEYS)}).",
                code="expr-let-band")


def _check_over_path(bag: Bag, m: StudyModel, opath: KeyPath, dotted: str) -> None:
    parts = dotted.split(".")
    head = parts[0]
    if head not in ("base", "axes", "stack", "sweep"):
        sug = _suggest(head, ["base", "axes", "stack", "sweep"])
        extra = (f" Forse intendevi '{'.'.join([sug, *parts[1:]])}'?" if sug else "")
        bag.add(opath,
                f"spread.over: path '{dotted}' non punta a base./axes./stack./sweep.{extra}",
                types.DiagnosticSeverity.Warning, code="over-path")
        return
    if head in ("axes", "stack") and len(parts) >= 2 and m.axes:
        axis, _, amb = EI.split_axis_key(".".join(parts[1:]), frozenset(m.axes))
        if amb is not None:
            _report_ambiguous_axis(bag, opath, dotted, amb)
            return
        # un asse dotted non dichiarato ma noto al registro engine e' legale
        # (un override puo' introdurlo): niente diagnostica
        if axis not in m.axes and axis not in EI.known_paths():
            sug = _suggest(axis, list(m.axes))
            extra = f" Forse '{sug}'?" if sug else ""
            bag.add(opath,
                    f"spread.over: asse sconosciuto '{axis}' in '{dotted}'.{extra}",
                    code="unknown-axis")


def _report_ambiguous_axis(bag: Bag, kp: KeyPath, dotted: str,
                           amb: Sequence[str]) -> None:
    """Due assi dichiarati con prefisso comune attraversati dalla stessa chiave
    puntata: indecidibile, come il ``SpecError`` di granstudies
    ``split_axis_key`` — l'hint e' la forma annidata, sempre valida."""
    names = " o ".join(repr(n) for n in amb)
    bag.add(kp,
            f"Chiave puntata '{dotted}' ambigua: il nome d'asse puo' essere "
            f"{names}. Usa la forma annidata (axes: {{<nome.asse>: {{...}}}}) "
            "per sciogliere l'ambiguita'.",
            code="ambiguous-axis")


# ---------------------------------------------------------------------------
# Blocco engine (base / streams.*.base)


def _check_engine_block(bag: Bag, doc: Document, m: StudyModel,
                        bpath: KeyPath) -> None:
    base = doc.get(bpath)
    if not isinstance(base, dict):
        return
    if "density" in base and "fill_factor" in base:
        bag.add(bpath + ("fill_factor",),
                "'density' e 'fill_factor' sono mutuamente esclusivi "
                "(fill_factor ha priorita').",
                types.DiagnosticSeverity.Warning, code="density-fill")
    merged = _merged_engine_block(doc, bpath)
    _check_iot_exclusive(bag, bpath, base, merged)
    _check_position_exclusive(bag, bpath, base, merged)
    _check_maps(bag, bpath, base, merged)
    _check_engine_expressions(bag, bpath, base, merged)
    tm = base.get("time_mode")
    if tm is not None and tm not in EI.TIME_MODES:
        bag.add(bpath + ("time_mode",),
                f"time_mode '{tm}' non valido (absolute | normalized).",
                code="bad-enum", prefer_value=True)
    # la banda dei ``_range``: forma e ancora, due vocabolari chiusi
    for key, vocab in (("distribution_mode", EI.DISTRIBUTION_MODES),
                       ("range_anchor", EI.RANGE_ANCHORS)):
        v = base.get(key)
        if v is None or v in vocab:
            continue
        sug = _suggest(str(v), vocab) if isinstance(v, str) else None
        extra = f" Forse '{sug}'?" if sug else ""
        bag.add(bpath + (key,),
                f"{key} '{v}' non valido ({' | '.join(vocab)}).{extra}",
                code="bad-enum", prefer_value=True,
                data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
    if "seed" in base:
        bag.add(bpath + ("seed",),
                "seed per-stream: l'engine lo ignora — StreamConfig.from_yaml "
                "sovrascrive sempre la chiave col seed top-level. Per un seed "
                "del run usa 'seed:' a livello di documento; per far condividere "
                "la stessa sequenza a piu' stream usa 'rng_group'.",
                types.DiagnosticSeverity.Warning,
                code="seed-per-stream-ignored")
    rng_group = base.get("rng_group")
    # Un nodo-expr e' un dict ma non e' un generatore: _resolve_expr_nodes lo
    # risolve prima che l'engine veda il valore (idioma dello studio: un `let`
    # che nomina il gruppo, condiviso fra le scale).
    if (isinstance(rng_group, (list, dict))
            and not exprlang.is_expr_node(rng_group)):
        bag.add(bpath + ("rng_group",),
                "rng_group e' un'identita' testuale (PGE #169), non un "
                "parametro sintetizzabile: liste e generatori non sono "
                "ammessi — l'engine ne userebbe la resa testuale come nome "
                "del gruppo.",
                code="rng-group-type", prefer_value=True)
    pitch = base.get("pitch")
    if isinstance(pitch, dict):
        units = [k for k in ("semitones", "quarter_tone", "eighth_tone", "cents",
                             "edo", "ratio") if k in pitch]
        if len(units) > 1:
            bag.add(bpath + ("pitch",),
                    f"pitch: piu' chiavi-unita' {units} nello stesso blocco — "
                    "una sola (modello unit-driven).",
                    code="pitch-units")
        if "value" in pitch and "edo" not in pitch:
            bag.add(bpath + ("pitch", "value"),
                    "pitch.value e' ammesso solo con 'edo: N'.",
                    code="pitch-value")
    _check_deviation_probability(bag, bpath, base)
    grain = base.get("grain")
    if isinstance(grain, dict):
        _check_window_value(bag, bpath + ("grain", "envelope"), grain.get("envelope"))
        _check_read_direction(bag, bpath, grain, _map_variables(merged))
        if "reverse" in grain and grain.get("reverse") is not None:
            bag.add(bpath + ("grain", "reverse"),
                    "grain.reverse: chiave presente vuota = reverse forzato; "
                    "'true'/'false'/'auto' e' errore.",
                    code="grain-reverse", prefer_value=True,
                    data={"fix": {"kind": "clear-value",
                                  "path": list(bpath + ("grain", "reverse"))}})
        axis_governs_duration = any(
            ax.path == "grain.duration" for ax in m.axes.values())
        # Il vincolo vale per OGNI unita' non-secondi, non solo per i campioni:
        # senza ``grain.duration`` esplicita la base resta in secondi mentre
        # ``duration_range`` (e i valori d'asse) sono nell'unita' dichiarata.
        declared_unit = grain.get("duration_unit")
        if declared_unit is not None and declared_unit not in EI.DURATION_UNITS:
            sug = (_suggest(str(declared_unit), EI.DURATION_UNITS)
                   if isinstance(declared_unit, str) else None)
            extra = f" Forse '{sug}'?" if sug else ""
            bag.add(bpath + ("grain", "duration_unit"),
                    f"duration_unit '{declared_unit}' non ammessa "
                    f"({' | '.join(EI.DURATION_UNITS)}).{extra}",
                    code="bad-duration-unit", prefer_value=True,
                    data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
        if (isinstance(declared_unit, str) and declared_unit != "seconds"
                and declared_unit in EI.DURATION_UNITS
                and "duration" not in grain and not axis_governs_duration):
            label = EI.GRAIN_UNIT_LABELS.get(declared_unit, declared_unit)
            bag.add(bpath + ("grain", "duration_unit"),
                    f"Con duration_unit: {declared_unit} la grain.duration va "
                    "sempre indicata esplicitamente (il default "
                    f"{EI.PARAMS['grain.duration'].default:g} e' in secondi, non "
                    f"in {label}).",
                    code="grain-unit-duration")
        _check_range_unit_value(bag, bpath, grain)
    pointer = base.get("pointer")
    if isinstance(pointer, dict):
        _check_loop_unit_value(bag, bpath, pointer)
        if "loop_end" in pointer and "loop_dur" in pointer:
            bag.add(bpath + ("pointer", "loop_dur"),
                    "loop_end e loop_dur sono mutuamente esclusivi "
                    "(loop_end ha priorita').",
                    types.DiagnosticSeverity.Warning, code="loop-excl")
        le, ls = _num(pointer.get("loop_end")), _num(pointer.get("loop_start"))
        if le is not None and ls is not None and le <= ls:
            bag.add(bpath + ("pointer", "loop_end"),
                    f"loop_end ({le:g}) <= loop_start ({ls:g}): per un loop a "
                    "cavallo della fine del file usa loop_dur.",
                    code="loop-order", prefer_value=True)
    # bounds sui parametri noti (scalari ed envelope)
    units = _units_of(doc, m, bpath)
    for dotted, info in EI.PARAMS.items():
        parts = tuple(dotted.split("."))
        if parts[0] in ("onset", "duration") and len(parts) == 1:
            continue
        # ``grain.read_direction`` ha un dominio (l'insieme {-1, +1}), non un
        # intervallo: il controllo generico tacerebbe su 0 e su 0.3 — che i
        # bounds ammettono — e parlerebbe una seconda volta su 5, dove
        # ``_check_read_direction`` ha gia' detto la cosa piu' precisa. I
        # bounds restano nel registro perche' li' li legge spread.over.
        if dotted == "grain.read_direction":
            continue
        v = doc.get(bpath + parts)
        if v is None:
            continue
        _check_param_bounds(bag, bpath + parts, dotted, v, m, units)
    # per ultimo: tace dove una regola sopra ha gia' parlato
    for parts, value in _engine_envelopes(base, merged):
        _check_envelope_form(bag, doc, bpath, parts, value, merged)


# ---------------------------------------------------------------------------
# La forma degli envelope di un blocco engine (PGE #211 e #288, gl-ls #53)


#: Le chiavi con un envelope che ``EI.PARAMS`` non elenca, e quelle che elenca e
#: che un envelope non sono: nomi di finestra, un flag, e tre valori che il
#: motore vuole scalari. ``grain.read_direction`` ha un giro suo.
_ENVELOPE_KEYS = tuple(
    p for p in EI.PARAMS
    if p not in {"onset", "duration", "pointer.start", "grain.envelope",
                 "grain.reverse", "grain.read_direction"}
) + ("pitch.value", "pitch.range", "grain.envelope.curve")

#: Una chiave che il motore non legge se c'e' l'altra.
_SHADOWED_BY = {"density": ("fill_factor",),
                "pointer.loop_dur": ("pointer", "loop_end")}

#: Le chiavi di un blocco ``voices.<asse>`` che non sono kwarg della strategy.
_VOICE_BLOCK_KEYS = {
    "pitch": {"strategy", "unit"}, "pointer": {"strategy", "normalized"},
    "onset_offset": {"strategy"}, "pan": {"strategy"},
}
_CHORD_PROGRESSION_KEYS = {"progression", "interp", "voice_leading"}


def _engine_envelopes(local: Dict[str, Any], merged: Dict[str, Any]
                      ) -> Iterator[Tuple[Tuple[str, ...], Any]]:
    """``(chiavi, valore)`` di ogni lista o dict che in questo blocco il motore
    costruisce come envelope. Cosa legge lo dice il blocco ``merged``, cosa e'
    scritto qui il ``local``."""
    def dentro(node: Any, parts: Tuple[str, ...]) -> Any:
        for k in parts:
            node = node.get(k) if isinstance(node, dict) else None
        return node

    trovati: List[Tuple[Tuple[str, ...], Any]] = []
    for dotted in _ENVELOPE_KEYS:
        altra = _SHADOWED_BY.get(dotted)
        if altra and _declared(merged, *altra):
            continue
        parts = tuple(dotted.split("."))
        trovati.append((parts, dentro(local, parts)))
    verso = _declared(merged, "grain", "read_direction")
    if verso:
        trovati.append((("grain", "read_direction"),
                        dentro(local, ("grain", "read_direction"))))
    dp = local.get("deviation_probability")
    if isinstance(dp, dict) and not _looks_like_envelope(dp):
        for k in EI.DEVIATION_PROBABILITY_KEYS:
            # il gate della finestra non legge envelope, e dei due versi si
            # legge quello dichiarato
            if k == "envelope" or k == ("reverse" if verso else "read_direction"):
                continue
            trovati.append((("deviation_probability", k), dp.get(k)))
    else:
        trovati.append((("deviation_probability",), dp))
    maps = local.get("maps")
    for nome in maps if isinstance(maps, dict) else ():
        trovati += [(("maps", nome, k), dentro(maps, (nome, k)))
                    for k in ("r", "clock")]
    for asse, fuori in _VOICE_BLOCK_KEYS.items():
        blocco = dentro(local, ("voices", asse))
        if not isinstance(blocco, dict):
            continue
        strategy = dentro(merged, ("voices", asse, "strategy"))
        if strategy == "chord_progression":
            fuori = fuori | _CHORD_PROGRESSION_KEYS
        elif strategy == "stochastic":      # identita' RNG, la mette il motore
            fuori = fuori | {"seed", "stream_id"}
        trovati += [(("voices", asse, k), v) for k, v in blocco.items()
                    if k not in fuori]
    for parts, value in trovati:
        if isinstance(value, (list, dict)) and not _generator_node(value):
            yield parts, value


def _check_envelope_form(bag: Bag, doc: Document, bpath: KeyPath,
                         parts: Tuple[str, ...], value: Any,
                         merged: Dict[str, Any]) -> None:
    """I guard di forma sul valore di una chiave engine.

    Un dict si legge fuso, come arriva al motore: ``type`` nel documento e
    ``points`` nello stream (o il contrario) fanno un envelope. Si segnala solo
    cio' che e' scritto qui."""
    path = bpath + parts
    dotted = ".".join(str(k) for k in parts)
    letto: Any = value
    if isinstance(value, dict):
        letto = merged
        for k in parts:
            letto = letto[k]
        if _generator_node(letto.get("points")):
            return
        if "points" not in letto and _points_from_streams(doc, bpath, parts):
            return
    letto = _load_time_numbers(letto)
    if parts == ("grain", "read_direction"):
        # il motore ci mette sopra il suo ``type: step``
        letto = {**(letto if isinstance(letto, dict) else {"points": letto}),
                 "type": EI.READ_DIRECTION_INTERP}
    problems = [p for p in FORM.envelope_problems(letto)
                if not isinstance(value, dict) or not p.path or p.path[0] in value]
    if isinstance(value, list):
        problems = [p._replace(path=p.path[1:]) if p.path[:1] == ("points",)
                    else p for p in problems]
    _report_form(bag, path, problems, dotted)


def _report_form(bag: Bag, path: KeyPath, problems: Sequence[FORM.Problem],
                 label: str) -> None:
    """I problemi di forma del valore ``path``, tolti quelli su cui un'altra
    regola ha gia' detto qualcosa di piu' preciso."""
    for p in [p for p in problems if not bag.has_error_at(path + p.path, path)]:
        bag.add(path + p.path, f"{label}: {p.message}", code=p.code,
                prefer_value=True)


def _load_time_numbers(v: Any) -> Any:
    """Il valore dopo il caricamento del motore, che valuta i conti fra
    parentesi (``"(10/2)"``) anche dentro liste e dict."""
    if isinstance(v, list):
        return [_load_time_numbers(x) for x in v]
    if isinstance(v, dict):
        return {k: _load_time_numbers(x) for k, x in v.items()}
    return EX.load_time_value(v) if isinstance(v, str) else v


def _points_from_streams(doc: Document, bpath: KeyPath,
                         parts: Tuple[str, ...]) -> bool:
    """Al dict del ``base:`` di documento i ``points`` li mette uno stream."""
    streams = doc.get(("streams",))
    if bpath != ("base",) or not isinstance(streams, dict):
        return False
    return any(_declared(doc.get(("streams", s, "base")), *parts, "points")
               for s in streams)


# ---------------------------------------------------------------------------
# Mappe caotiche (PGE #307): ``maps:``, le espressioni del motore, ``grain.iot``
# e ``pointer.position``.


def _merged_engine_block(doc: Document, bpath: KeyPath) -> Dict[str, Any]:
    """Il blocco engine come lo vede l'engine: quello di una entry di
    ``streams:`` e' il deep-merge sul ``base:`` del documento. Il root e' se
    stesso."""
    local = doc.get(bpath)
    local = local if isinstance(local, dict) else {}
    if bpath == ("base",):
        return local
    root = doc.get(("base",))
    return _deep_merge(root, local) if isinstance(root, dict) else local


def _declared(block: Any, *keys: str) -> bool:
    """La chiave e' **presente** nel blocco (anche vuota): l'esclusivita' dei
    modi si decide per presenza, non per valore."""
    node = block
    for k in keys[:-1]:
        if not isinstance(node, dict):
            return False
        node = node.get(k)
    return isinstance(node, dict) and keys[-1] in node


def _check_iot_exclusive(bag: Bag, bpath: KeyPath, local: Dict[str, Any],
                         merged: Dict[str, Any]) -> None:
    """``grain.iot`` con ``density``/``fill_factor``/``distribution`` e' un
    errore dell'engine (``IOT_EXCLUSIVE_KEYS``), non una priorita'. Vale sullo
    stream merged: ``density`` in ``base:`` e ``grain.iot`` in una entry di
    ``streams:`` sono lo stesso stream. Il blocco che lo dice e' quello che
    porta almeno una delle chiavi in conflitto: senza, l'ha gia' detto il
    ``base:`` del documento."""
    if not _declared(merged, "grain", "iot"):
        return
    conflitti = [k for k in EI.IOT_EXCLUSIVE_KEYS if k in merged]
    if not conflitti:
        return
    local_iot = _declared(local, "grain", "iot")
    local_conf = [k for k in conflitti if k in local]
    if not local_iot and not local_conf:
        return
    where = bpath + (("grain", "iot") if local_iot else (local_conf[0],))
    bag.add(where,
            "grain.iot e' l'attesa fino al grano successivo: con lei la "
            "densita' non si decide, emerge dagli onset, e non puo' stare "
            f"insieme a {', '.join(conflitti)}. Tieni grain.iot, oppure "
            "density / fill_factor (con distribution), non entrambe.",
            code="iot-exclusive")


def _check_position_exclusive(bag: Bag, bpath: KeyPath, local: Dict[str, Any],
                              merged: Dict[str, Any]) -> None:
    """``pointer.position`` con ``speed_ratio``/``start`` e' un errore
    dell'engine (``POSITION_EXCLUSIVE_KEYS``): due leggi di moto diverse."""
    if not _declared(merged, "pointer", "position"):
        return
    pointer = merged.get("pointer")
    conflitti = [k for k in EI.POSITION_EXCLUSIVE_KEYS if k in pointer]
    if not conflitti:
        return
    lp = local.get("pointer") if isinstance(local.get("pointer"), dict) else {}
    local_conf = [k for k in conflitti if k in lp]
    if "position" not in lp and not local_conf:
        return
    where = bpath + ("pointer", "position" if "position" in lp else local_conf[0])
    bag.add(where,
            "pointer.position e' la posizione di lettura nella finestra "
            "attiva, da 0 a 1: prende il posto della legge di moto, e non "
            f"puo' stare insieme a {', '.join('pointer.' + k for k in conflitti)}. "
            "Tieni position, oppure start / speed_ratio, non entrambe.",
            code="position-exclusive")


def _check_axes_exclusive(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Un asse che scrive l'altro modo produce stream che l'engine rifiuta:
    un asse su ``density`` in uno studio il cui ``base:`` ha ``grain.iot``,
    o su ``pointer.start`` accanto a ``pointer.position``."""
    base = doc.get(("base",))
    if not isinstance(base, dict):
        return
    pointer = base.get("pointer") if isinstance(base.get("pointer"), dict) else {}
    for name, ax in m.axes.items():
        p = getattr(ax, "path", None)
        if not isinstance(p, str):
            continue
        cfg = doc.get(("axes", name))
        kp = ("axes", name) + (("path",) if isinstance(cfg, dict)
                                and "path" in cfg else ())
        if p in EI.IOT_EXCLUSIVE_KEYS and _declared(base, "grain", "iot"):
            bag.add(kp, f"Asse '{name}' su '{p}': il base: dichiara grain.iot, "
                    f"e grain.iot con {p} e' un errore dell'engine. Ogni "
                    "stream dell'asse verrebbe rifiutato.",
                    code="iot-exclusive", prefer_value="path" in kp)
        elif p == "grain.iot":
            conf = [k for k in EI.IOT_EXCLUSIVE_KEYS if k in base]
            if conf:
                bag.add(kp, f"Asse '{name}' su grain.iot: il base: dichiara "
                        f"{', '.join(conf)}, che con grain.iot e' un errore "
                        "dell'engine.", code="iot-exclusive",
                        prefer_value="path" in kp)
        elif (p in tuple(f"pointer.{k}" for k in EI.POSITION_EXCLUSIVE_KEYS)
              and "position" in pointer):
            bag.add(kp, f"Asse '{name}' su '{p}': il base: dichiara "
                    f"pointer.position, e {p} accanto a position e' un errore "
                    "dell'engine.", code="position-exclusive",
                    prefer_value="path" in kp)
        elif p == "pointer.position":
            conf = [k for k in EI.POSITION_EXCLUSIVE_KEYS if k in pointer]
            if conf:
                bag.add(kp, f"Asse '{name}' su pointer.position: il base: "
                        f"dichiara {', '.join('pointer.' + k for k in conf)}, "
                        "che con position e' un errore dell'engine.",
                        code="position-exclusive", prefer_value="path" in kp)


def _map_variables(merged: Dict[str, Any]) -> Tuple[str, ...]:
    """I nomi che un'espressione dello stream puo' leggere
    (``MapSet.variables``): le mappe, ``<nome>.y`` per quelle a due
    variabili, e ``t``."""
    maps = merged.get("maps")
    names: List[str] = []
    if isinstance(maps, dict):
        for name, spec in maps.items():
            if not isinstance(name, str):
                continue
            names.append(name)
            if _map_two_variables(spec):
                names.append(f"{name}.y")
    names.append(EX.TIME_NAME)
    return tuple(names)


def _map_two_variables(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    t = spec.get("type")
    if t == EI.MAP_TYPE_CUSTOM:
        return spec.get("y") is not None
    k = EI.MAP_KINDS.get(t) if isinstance(t, str) else None
    return k is not None and k.variables == 2


def _is_finite_num(v: Any) -> bool:
    n = _num(v)
    return n is not None and math.isfinite(n)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _env_ys(v: Any) -> Optional[List[float]]:
    """Le Y numeriche di un envelope semplice (lista di punti o
    ``{points}``); None se non e' una forma da leggere qui."""
    pts = v.get("points") if isinstance(v, dict) else v
    if not isinstance(pts, list):
        return None
    ys = []
    for p in pts:
        if isinstance(p, (list, tuple)) and len(p) in (2, 3):
            y = _num(p[1])
            if y is not None:
                ys.append(y)
    return ys


def _check_maps(bag: Bag, bpath: KeyPath, local: Dict[str, Any],
                merged: Dict[str, Any]) -> None:
    """Le regole che l'engine applica a ``maps:`` al caricamento
    (``MapConfigError``), sul blocco merged; dice ogni mappa dove e' scritta."""
    if "maps" not in local:
        return
    raw = local.get("maps")
    mpath = bpath + ("maps",)
    if not isinstance(raw, dict):
        bag.add(mpath, "maps e' un dizionario: nome della mappa -> mappa "
                "(es. maps: {m1: {type: logistic, r: 3.5}}).",
                code="map-config", prefer_value=True)
        return
    merged_maps = merged.get("maps") if isinstance(merged.get("maps"), dict) else raw
    if not merged_maps:
        bag.add(mpath, "maps: nessuna mappa dichiarata; se non servono, togli "
                "la chiave.", code="map-config")
        return
    import re as _re
    reserved = EI.reserved_map_names()
    for name in raw:
        kp = mpath + (name,)
        if not isinstance(name, str) or not _re.match(EI.MAP_NAME_PATTERN, name):
            bag.add(kp, f"maps.{name}: il nome di una mappa e' fatto di lettere, "
                    "cifre e '_', e non comincia con una cifra.",
                    code="map-name")
            continue
        if name in reserved:
            bag.add(kp, f"maps.{name}: nome riservato — in un'espressione vuol "
                    "dire gia' un'altra cosa (riservati: "
                    f"{', '.join(sorted(reserved))}).", code="map-name")
            continue
        _check_map(bag, kp, name, merged_maps.get(name))


def _check_map(bag: Bag, kp: KeyPath, name: str, spec: Any) -> None:
    campo = f"maps.{name}"
    if not isinstance(spec, dict):
        bag.add(kp, f"{campo}: una mappa e' un dizionario (type, r, ...).",
                code="map-config", prefer_value=True)
        return
    tipo = spec.get("type")
    if tipo is None:
        bag.add(kp, f"{campo}: manca il tipo della mappa (tipi: "
                f"{', '.join(EI.MAP_TYPE_VALUES)}).", code="map-config")
        return
    two = False
    reads_r = True
    if tipo == EI.MAP_TYPE_CUSTOM:
        reads_r, two = _check_map_custom(bag, kp, campo, spec)
    elif not isinstance(tipo, str) or tipo not in EI.MAP_KINDS:
        sug = _suggest(str(tipo), EI.MAP_TYPE_VALUES) if isinstance(tipo, str) else None
        extra = f" Forse '{sug}'?" if sug else ""
        bag.add(kp + ("type",), f"{campo}.type: tipo sconosciuto '{tipo}' "
                f"(tipi: {', '.join(EI.MAP_TYPE_VALUES)}).{extra}",
                code="bad-enum", prefer_value=True,
                data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)
        return
    else:
        two = EI.MAP_KINDS[tipo].variables == 2
        for key in ("x", "y"):
            if key in spec:
                bag.add(kp + (key,), f"{campo}.{key}: si scrive solo con type: "
                        f"custom — {tipo} ha gia' la sua equazione, e non si "
                        "capirebbe quale delle due vale.", code="map-config")
    r = spec.get("r")
    if r is None:
        if reads_r:
            kind = EI.MAP_KINDS.get(tipo)
            hint = (f" Per {tipo}: da {kind.r_range[0]:g} a {kind.r_range[1]:g}."
                    if kind else " L'equazione lo legge: un numero o un envelope.")
            bag.add(kp, f"{campo}: manca r, il parametro della mappa.{hint}",
                    code="map-config")
    elif isinstance(r, (list, dict)):
        ys = _env_ys(r)
        if ys is not None and any(not math.isfinite(y) for y in ys):
            bag.add(kp + ("r",), f"{campo}.r: atteso un envelope di numeri finiti.",
                    code="map-config", prefer_value=True)
    elif not _is_finite_num(r):
        bag.add(kp + ("r",), f"{campo}.r: atteso un numero finito o un envelope.",
                code="map-config", prefer_value=True)
    for key in ("x0", "y0"):
        if key in spec and not _is_finite_num(spec.get(key)):
            bag.add(kp + (key,), f"{campo}.{key}: atteso un numero finito.",
                    code="map-config", prefer_value=True)
    if "y0" in spec and not two:
        bag.add(kp + ("y0",), f"{campo}.y0: la mappa ha una variabile sola, y0 "
                "non entra nel passo — lo stato iniziale e' x0.",
                code="map-config")
    if "iterate" in spec:
        if "clock" in spec:
            bag.add(kp + ("iterate",), f"{campo}: clock e iterate insieme — una "
                    "mappa o avanza con un clock, o si rilegge da x0 a ogni "
                    "lettura (iterate). Tieni una delle due chiavi.",
                    code="map-config")
        n = spec.get("iterate")
        if not _is_int(n) or not 1 <= n <= EI.MAP_ITERATE_MAX:
            bag.add(kp + ("iterate",), f"{campo}.iterate: atteso un intero da 1 a "
                    f"{EI.MAP_ITERATE_MAX} (i passi fatti da x0 a ogni lettura).",
                    code="map-config", prefer_value=True)
        if "transient" in spec:
            bag.add(kp + ("transient",), f"{campo}.transient: con iterate non "
                    "c'e' un transitorio, a ogni lettura si riparte da x0.",
                    code="map-config")
        return
    _check_map_clock(bag, kp, campo, spec)
    if "transient" in spec:
        tr = spec.get("transient")
        if not _is_int(tr) or not 0 <= tr <= EI.MAP_TRANSIENT_MAX:
            bag.add(kp + ("transient",), f"{campo}.transient: atteso un intero da "
                    f"0 a {EI.MAP_TRANSIENT_MAX} (i passi scartati prima del "
                    "primo grano).", code="map-config", prefer_value=True)


def _check_map_clock(bag: Bag, kp: KeyPath, campo: str, spec: Dict[str, Any]) -> None:
    if "clock" not in spec:
        return
    c = spec.get("clock")
    sr = EI.OUTPUT_SR
    why = (f"`{EI.MAP_CLOCK_GRAIN}` (un passo per grano), oppure i passi al "
           f"secondo: un numero positivo o un envelope, al piu' {sr} (uno per "
           "campione)")
    if c == EI.MAP_CLOCK_GRAIN:
        return
    if isinstance(c, (list, dict)):
        ys = _env_ys(c) or []
        if any(not (math.isfinite(y) and 0 < y <= sr) for y in ys):
            bag.add(kp + ("clock",), f"{campo}.clock: il clock dev'essere "
                    f"positivo, finito e al piu' {sr} in ogni punto "
                    f"dell'envelope ({why}).", code="map-config")
        return
    n = _num(c)
    if n is None or not (math.isfinite(n) and 0 < n <= sr):
        bag.add(kp + ("clock",), f"{campo}.clock: clock non valido — {why}.",
                code="map-config", prefer_value=True)


def _check_map_custom(bag: Bag, kp: KeyPath, campo: str,
                      spec: Dict[str, Any]) -> Tuple[bool, bool]:
    """``(legge_r, due_variabili)`` di una ``type: custom``, segnalando cio'
    che l'engine rifiuta delle sue equazioni."""
    letti: set = set()
    if spec.get("x") is None:
        bag.add(kp, f"{campo}: manca x, l'equazione della mappa (con type: "
                "custom il passo si scrive: x: sin(r*x)*cos(x); variabili x, "
                "y, r).", code="map-config")
        return False, False
    fx = _map_equation(bag, kp + ("x",), f"{campo}.x", spec.get("x"))
    if fx is not None:
        letti |= set(fx)
    two = spec.get("y") is not None
    if "y" in spec and not two:
        bag.add(kp + ("y",), f"{campo}.y: y e' scritta ma vuota — scrivi "
                "l'equazione della seconda variabile, o togli la chiave.",
                code="map-config")
    if two:
        fy = _map_equation(bag, kp + ("y",), f"{campo}.y", spec.get("y"))
        if fy is not None:
            letti |= set(fy)
    elif fx is not None and "y" in fx:
        bag.add(kp + ("x",), f"{campo}.x: l'equazione legge y, ma la mappa non "
                "ha una seconda variabile — aggiungi y: (es. y: 0.3*x), o togli "
                "y da x:.", code="map-config", prefer_value=True)
    return "r" in letti, two


def _map_equation(bag: Bag, kp: KeyPath, campo: str, v: Any) -> Optional[Tuple[str, ...]]:
    if _num(v) is not None:
        return ()
    if not isinstance(v, str):
        bag.add(kp, f"{campo}: un'equazione e' un testo, nel linguaggio delle "
                "espressioni, con le variabili x, y, r (es. sin(r*x)*cos(x)).",
                code="map-config", prefer_value=True)
        return None
    c = EX.compile_expression(v, EX.MAP_EQUATION_VARIABLES)
    if not c.ok:
        hint = f" {c.problem.hint}." if c.problem.hint else ""
        bag.add(kp, f"{campo}: equazione non valida, {c.problem.reason}.{hint}",
                code="engine-expr", prefer_value=True)
        return None
    return c.names


def _engine_strings(node: Any, prefix: Tuple[str, ...] = ()):
    """``(path dotted, key-path, testo)`` delle stringhe di un blocco engine,
    sui valori dei campi (non dentro le liste: un breakpoint non e' un
    campo). ``maps`` e' fuori: le sue equazioni le guarda ``_check_maps``."""
    if not isinstance(node, dict):
        return
    for k, v in node.items():
        if not isinstance(k, str):
            continue
        if not prefix and k == "maps":
            continue
        kp = prefix + (k,)
        if isinstance(v, str):
            yield ".".join(kp), kp, v
        elif isinstance(v, dict) and not exprlang.is_expr_node(v):
            yield from _engine_strings(v, kp)


def _check_engine_expressions(bag: Bag, bpath: KeyPath, local: Dict[str, Any],
                              merged: Dict[str, Any]) -> None:
    """Le espressioni del motore scritte nel blocco: valide dove valgono
    (``EXPRESSION_FIELDS``), sui nomi che lo stream mette a disposizione; un
    errore altrove, dove il motore le rifiuta."""
    variables = _map_variables(merged)
    declared = frozenset(n for n in variables if "." not in n)
    for dotted, kp, text in _engine_strings(local):
        where = bpath + kp
        if dotted in EX.EXPRESSION_FIELDS:
            if EX.outer_parenthesized(text):
                if EX.load_time_constant(text):
                    continue  # il caricamento la valuta in una costante
                c = EX.compile_expression(text, variables)
                if not c.ok:
                    hint = f" {c.problem.hint}." if c.problem.hint else ""
                    bag.add(where, f"Espressione non valida per '{dotted}': "
                            f"{c.problem.reason}.{hint}",
                            code="engine-expr", prefer_value=True)
                continue
            # Senza parentesi esterne la stringa passa prima dalla
            # valutazione al caricamento: `-(90/2)` diventa un numero, e
            # `(10/2)/10` e' la meta' valutata, un altro errore del motore.
            if not isinstance(EX.load_time_value(text), str):
                continue
            proposta = EX.half_evaluated_proposal(text)
            if proposta is not None:
                bag.add(where, f"'{dotted}': '{text}' sta per meta' fuori "
                        "dalle parentesi esterne, e il caricamento ne "
                        "valuterebbe solo un pezzo: e' un errore dell'engine. "
                        f"Scrivila tutta fra parentesi, {proposta}.",
                        code="engine-expr", prefer_value=True,
                        data={"fix": {"kind": "rename-value", "new": proposta}})
                continue
            c = EX.compile_expression(text, variables)
            if c.ok:
                bag.add(where, f"'{dotted}': un'espressione si scrive fra "
                        f"parentesi — es. ({text.strip()}).",
                        code="engine-expr", prefer_value=True,
                        data={"fix": {"kind": "rename-value",
                                      "new": f"({text.strip()})"}})
            continue
        if not EX.outer_parenthesized(text):
            continue
        names = EX.names_in(text)
        if not (names & declared) and EX.load_time_constant(text):
            continue  # costante valutata al caricamento, vale ovunque
        hint = EX.EXPRESSION_REFUSALS.get(dotted, EX.GENERIC_REFUSAL)
        bag.add(where, f"'{dotted}': qui un'espressione non vale, il campo "
                f"vuole un numero o un envelope — {hint}.",
                code="engine-expr-refused", prefer_value=True)


# ---------------------------------------------------------------------------
# Superficie engine PGE v7-v9: le chiavi che l'editor deve saper leggere


def _generator_node(v: Any) -> bool:
    """True se il valore non e' un envelope ma qualcosa che lo *produce*.

    Un nodo-expr o un generatore dello studio diventa un envelope prima che
    l'engine lo veda (``_resolve_expr_nodes``, la pipeline dello spread):
    giudicarlo con le regole dell'engine significherebbe rifiutare uno YAML
    che il runtime accetta.
    """
    if not isinstance(v, dict):
        return False
    return (exprlang.is_expr_node(v) or exprlang.is_corredo(v)
            or exprlang.LINEAR_ENV_KEY in v
            or any(mk in v for mk in ("values", "ramp", "base", "range", "expr")))


# ---------------------------------------------------------------------------
# ``deviation_probability``: la rinomina di PGE #204 e la stretta di v8


def _looks_like_envelope(v: Any) -> bool:
    """Specchio di ``Envelope.is_envelope_like``: cio' che l'engine legge come
    envelope.

    Un dict lo e' se ha ``points``; una lista se e' una forma compatta, un BP
    group, o se contiene almeno un elemento che uno di quelli lo e' — un
    breakpoint ``[t, v]``, un ``[t, v, type]``, un dict ``{t, v}``, un gruppo o
    un ciclo. Una lista **vuota** non lo e', e nemmeno una lista di scalari:
    sono le due scritture che da PGE v8 diventano un errore invece di ricadere
    su ``AlwaysGate``.
    """
    if isinstance(v, dict):
        return "points" in v
    if not isinstance(v, (list, tuple)) or not v:
        return False
    if is_bp_group(v) or FORM.attempts_compact(v):
        return True
    for item in v:
        if is_compact_env(item) or is_bp_group(item):
            return True
        if isinstance(item, (list, tuple)) and len(item) == 2:
            return True
        if (isinstance(item, (list, tuple)) and len(item) == 3
                and _num(item[0]) is not None and _num(item[1]) is not None
                and isinstance(item[2], str)):
            return True
        if isinstance(item, dict) and "t" in item and "v" in item:
            return True
    return False


def _dp_body(bag: Bag, path: KeyPath, v: Any, dove: str) -> None:
    """Un corpo che dev'essere una probabilita' o un envelope.

    Da PGE v8 un corpo che non si costruisce come envelope e'
    ``InvalidFieldValueError``; prima ricadeva su ``AlwaysGate``, cioe' il
    100% dei grani — il gate piu' lontano da quanto scritto. Qui si segnalano
    i corpi che non sono un envelope in nessuna lettura; quelli che lo sembrano
    e non si costruiscono li dice ``_check_envelope_form``.
    """
    if v is None or v is False or isinstance(v, bool):
        return
    if _num(v) is not None or _generator_node(v):
        return
    if _looks_like_envelope(v):
        return
    bag.add(path,
            f"{dove}: il corpo {v!r} non e' ne' una probabilita' (0-100) ne' "
            "un envelope in una delle forme note (lista di breakpoint "
            "[[t, v], ...], dict {points: ...}, BP group, forma compatta). Da "
            "PGE v8 e' un errore: prima ricadeva su un gate al 100% dei "
            "grani, l'opposto del silenzio che sembra chiedere.",
            code="deviation-probability-corpo", prefer_value=True)


def _check_deviation_probability(bag: Bag, bpath: KeyPath,
                                 base: Dict[str, Any]) -> None:
    """La chiave morta, la chiave vuota, e il corpo che non si costruisce.

    ``dephase`` e' stata rinominata da PGE v7.0.0 (#204) **senza alias di
    compatibilita'**: oggi l'engine non la legge e non se ne lamenta, quindi
    lo stream perde in silenzio la probabilita' che si voleva dichiarare. E'
    un errore, non un avviso di deprecazione: non e' una scrittura vecchia che
    funziona ancora, e' una scrittura che non funziona piu'.
    """
    if "dephase" in base:
        bag.add(bpath + ("dephase",),
                "'dephase' e' stata rinominata 'deviation_probability' da PGE "
                "v7.0.0 (#204), senza alias di compatibilita': l'engine non "
                "legge piu' questa chiave e non se ne lamenta, quindi lo "
                "stream perde in silenzio la probabilita' dichiarata qui.",
                code="dephase-rinominata",
                data={"fix": {"kind": "rename",
                              "new": "deviation_probability"}})
    if "deviation_probability" not in base:
        return
    dpath = bpath + ("deviation_probability",)
    dp = base["deviation_probability"]
    if dp is None:
        # Scritta e lasciata vuota: e' la scrittura che piu' somiglia a «non
        # voglio deviazione» e fa l'opposto. L'engine la documenta e non la
        # segnala; gira, quindi warning e non errore.
        bag.add(dpath,
                "'deviation_probability' scritta e lasciata vuota non e' "
                "'assente': e' la modalita' a jitter implicito, ~1% dei grani. "
                "Per spegnere le deviazioni togli la chiave o scrivi 'false'; "
                "per una probabilita' esplicita mettici un numero 0-100.",
                types.DiagnosticSeverity.Warning,
                code="deviation-probability-implicita")
        return
    if _generator_node(dp) or _looks_like_envelope(dp):
        return
    if isinstance(dp, dict):
        # Forma per-parametro: ogni chiave porta il proprio corpo, e i nomi
        # fuori dal vocabolario li segnala gia' _check_unknown_keys.
        for key, val in dp.items():
            _dp_body(bag, dpath + (key,), val,
                     f"deviation_probability.{key}")
        return
    _dp_body(bag, dpath, dp, "deviation_probability")


# ---------------------------------------------------------------------------
# ``grain.read_direction``: il verso di lettura interno al grano (PGE #207)


def _rd_value(bag: Bag, path: KeyPath, v: Any) -> None:
    """Un valore dichiarato — scalare o Y di un breakpoint — vale -1 o +1.

    Non c'e' arrotondamento al segno: accettare una scrittura e renderizzarne
    un'altra e' peggio del rifiuto, e lo 0 non ha una risposta non arbitraria.
    ``true`` non e' ``+1``, benche' in Python ``True == 1``.
    """
    n = None if isinstance(v, bool) else _num(v)
    if n is not None and n in EI.READ_DIRECTION_VALUES:
        return
    bag.add(path,
            f"grain.read_direction: valore {v!r} non ammesso — il verso ha due "
            "stati, -1 (indietro) e +1 (avanti). Lo 0 non ha un segno e un "
            "valore intermedio non e' un verso: niente arrotondamento al "
            "segno. Per il verso che segue la testina, ometti la chiave "
            "(modalita' 'auto').",
            code="read-direction-valore", prefer_value=True)


def _rd_interp(bag: Bag, path: KeyPath, interp: Any) -> None:
    """Un interp dichiarato — dovunque sia dichiarato — vale ``step``."""
    if interp is None or interp == EI.READ_DIRECTION_INTERP:
        return
    bag.add(path,
            f"grain.read_direction: interpolazione '{interp}' non ammessa. "
            "Il verso ha due stati, non una rampa fra i due: 'step' e' gia' "
            "implicito (l'envelope si scrive come una spezzata qualsiasi) ed "
            "e' l'unico tipo dichiarabile.",
            code="read-direction-interp", prefer_value=True)


def _rd_points(bag: Bag, path: KeyPath, points: Any) -> None:
    """Una lista di elementi envelope, qualunque forma abbiano."""
    if not isinstance(points, (list, tuple)):
        return
    for i, item in enumerate(points):
        _rd_item(bag, path + (i,), item)


def _rd_item(bag: Bag, path: KeyPath, item: Any) -> None:
    if FORM.attempts_compact(item):
        _rd_compact(bag, path, item)
        return
    if looks_like_bp_group(item):
        _rd_group(bag, path, item)
        return
    if isinstance(item, dict):
        if _generator_node(item):
            return
        if "v" in item:                      # breakpoint dict {t, v, type?}
            _rd_interp(bag, path, item.get("type"))
            _rd_value(bag, path, item["v"])
        return
    if isinstance(item, (list, tuple)) and len(item) in (2, 3):
        # ``[t, v]`` e ``[t, v, type]``: il tag per-punto governa il segmento
        # uscente ed e' soggetto alla stessa regola dell'interp globale.
        if len(item) == 3:
            _rd_interp(bag, path + (2,), item[2])
        _rd_value(bag, path + (1,), item[1])


def _rd_group(bag: Bag, path: KeyPath, group: Any) -> None:
    """BP group ``[points, interp]``: l'interp e' quello della macrozona."""
    _rd_interp(bag, path + (1,), group[1])
    _rd_points(bag, path + (0,), group[0])


def _rd_compact(bag: Bag, path: KeyPath, compact: Any) -> None:
    """Forma compatta: l'interp e' il quarto posizionale, i valori nel pattern."""
    if len(compact) > 3:
        _rd_interp(bag, path + (3,), compact[3])
    _rd_points(bag, path + (0,), compact[0])


def _check_read_direction(bag: Bag, bpath: KeyPath, grain: Dict[str, Any],
                          variables: Tuple[str, ...] = ()) -> None:
    """Le tre regole che scendono dalla natura della chiave (PGE #207).

    Il dominio e' l'**insieme** {-1, +1}, ``step`` e' l'interpolazione imposta
    e implicita, e la chiave e' **alternativa** a ``grain.reverse``. L'engine
    le fa rispettare sempre come errore esplicito, mai come correzione
    silenziosa: qui si dicono un passo prima, mentre si scrive.
    """
    if "read_direction" not in grain:
        return
    rpath = bpath + ("grain", "read_direction")
    if "reverse" in grain:
        bag.add(rpath,
                "grain.read_direction e grain.reverse governano la stessa "
                "grandezza con semantiche opposte: insieme sono un errore, "
                "non una priorita'. Tieni read_direction (-1 indietro, +1 "
                "avanti) oppure reverse, e per il verso che segue "
                "pointer.speed_ratio toglile entrambe.",
                code="read-direction-coppia")
    raw = grain["read_direction"]
    if raw is None or _generator_node(raw):
        return
    # un'espressione del motore (PGE #313): il verso a ogni grano lo da' la
    # mappa, e la dice ``_check_engine_expressions``. Una parola (``reverse``)
    # resta l'errore del valore.
    if isinstance(raw, str) and (
            EX.outer_parenthesized(raw)
            or EX.compile_expression(raw, variables).ok):
        return
    if isinstance(raw, dict):
        _rd_interp(bag, rpath + ("type",), raw.get("type"))
        _rd_points(bag, rpath + ("points",), raw.get("points"))
        return
    if isinstance(raw, (list, tuple)):
        if FORM.attempts_compact(raw):
            _rd_compact(bag, rpath, raw)
        elif looks_like_bp_group(raw):
            _rd_group(bag, rpath, raw)
        else:
            _rd_points(bag, rpath, raw)
        return
    _rd_value(bag, rpath, raw)


# ---------------------------------------------------------------------------
# ``pointer.loop_unit``: vocabolario chiuso e migrazione PGE v9 (engine #222)


def _check_loop_unit_value(bag: Bag, bpath: KeyPath, pointer: Dict[str, Any]) -> None:
    """Il valore di ``loop_unit``, quando la chiave e' scritta.

    Il vocabolario e' chiuso — ``seconds`` | ``absolute`` | ``normalized`` — e
    fuori di li' l'engine alza ``InvalidFieldValueError``
    (``PointerController._pre_normalize_loop_params``). Prima di PGE v9 «tutto
    cio' che non e' normalized» valeva assoluto, quindi ``normalised``,
    ``Normalized`` e ``loop_unite`` passavano muti: e' il refuso che questa
    regola esiste per nominare.

    La chiave **scritta e lasciata vuota** e' il secondo caso, e ha un rimedio
    diverso: era falsy, quindi ereditarieta' da ``time_mode``; ora e' un valore
    fuori vocabolario come un altro, ma chi l'ha scritta voleva dire
    ``normalized``.
    """
    if "loop_unit" not in pointer:
        return
    unit = pointer["loop_unit"]
    lpath = bpath + ("pointer", "loop_unit")
    vocabolario = " | ".join(EI.LOOP_UNITS)
    if unit is None:
        bag.add(lpath,
                "loop_unit scritta e lasciata vuota: da PGE v9 non e' piu' "
                "'eredita da time_mode', e' un valore fuori vocabolario "
                f"({vocabolario}). Per la lettura di prima scrivi "
                "'loop_unit: normalized'.",
                code="loop-unit-vuota",
                data={"fix": {"kind": "fill-value", "new": "normalized",
                              "path": list(lpath)}})
        return
    if unit in EI.LOOP_UNITS:
        return
    sug = _suggest(str(unit), EI.LOOP_UNITS)
    extra = f" Forse '{sug}'?" if sug else ""
    bag.add(lpath,
            f"loop_unit '{unit}' non ammessa ({vocabolario}).{extra} Prima di "
            "PGE v9 tutto cio' che non era 'normalized' valeva assoluto, "
            "quindi un refuso passava muto: ora e' un errore.",
            code="loop-unit-sconosciuta", prefer_value=True,
            data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)


def _loop_unit_moves(value: Any) -> bool:
    """True se leggere il valore in secondi invece che come frazione lo sposta.

    Specchio di ``_rescaling_would_change`` nel ``PointerController`` (e del
    gemello in granstudies): uno zero e' zero sotto qualunque fattore di scala,
    e senza quel filtro il rilievo cadrebbe su ogni stream che scrive
    ``start: 0`` — la forma piu' comune del corpus. Envelope, blocchi compatti
    e generatori non si valutano: qui non si calcola, si avvisa.
    """
    if value is None or isinstance(value, bool):
        return False
    n = _num(value)
    if n is not None:
        return n != 0
    return isinstance(value, (list, dict))


_POINTER_DOTTED = "base.pointer."


def _dotted_positions(node: Any) -> frozenset:
    """Le posizioni raggiunte da una chiave puntata ``base.pointer.<k>``.

    La posizione non e' sempre scritta dentro un blocco ``pointer:``: puo'
    arrivare da ``spread.over``, da ``versions:`` o da ``percorso:``, che la
    nominano col path puntato. Cercarla ovunque costa una visita e copre le tre
    forme senza conoscerle una per una.

    Un segmento in coda al nome della posizione e' ammesso — la grafia
    ``base.pointer.start.values`` del corpus, dove il marcatore del generatore
    e' appeso al path. Il gemello runtime pretende invece che la coda sia
    *esattamente* la posizione, quindi qui la copertura e' un soprainsieme:
    nella direzione sicura, perche' quei valori l'engine li legge davvero in
    secondi.
    """
    found: set = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and key.startswith(_POINTER_DOTTED):
                coda = key[len(_POINTER_DOTTED):]
                if coda.split(".")[0] in EI.LOOP_UNIT_SCOPE:
                    found.add(coda.split(".")[0])
            found |= _dotted_positions(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            found |= _dotted_positions(value)
    return frozenset(found)


def _check_loop_unit(bag: Bag, doc: Document) -> None:
    """Le posizioni nel sample lasciate senza unita' sotto ``normalized``.

    Da PGE v9 (engine #222) ``pointer.loop_unit`` **non eredita** piu' da
    ``time_mode``: assente vale ``seconds``. Uno stream ``normalized`` che
    dichiara una posizione senza ``loop_unit`` non e' un errore — l'engine non
    ferma niente — ma con ogni probabilita' dice un numero diverso da quello
    che chi l'ha scritto intendeva: ``0.3`` era il 30% del sample, ora sono 0.3
    secondi. Il sintomo classico da warning.

    E' il gemello in editor di ``granstudies.diagnostics.check_loop_unit`` (e
    dell'avviso ``[LOOP_UNIT]`` che l'engine stampa a render time): stesso
    codice, ``codes.LOOP_UNIT_IMPLICITO``, perche' e' la stessa diagnostica
    detta prima — quella dell'engine arriva in mezzo al log di uno sweep da
    trenta varianti, questa mentre lo study si scrive.

    Si guarda il ``pointer`` **efficace** di ogni stream (base di documento
    merged con l'override), che e' anche l'unico modo di vedere il caso di
    ``studies/stack``: ``loop_unit`` nel base, la sola ``start`` nello stream.
    Si rileva sul pointer merged e si attribuisce sull'override, cosi' uno
    stream che riporta a zero una posizione del base non eredita un rilievo che
    non gli appartiene, e un difetto del base non si moltiplica per gli stream
    che lo ereditano.

    Limite accettato, come nel runtime: un ``loop_unit`` scritto per path
    puntato non viene visto e produce un falso positivo. E' la direzione
    sicura, e la forma non esiste nel corpus — ``loop_unit`` e' un
    meta-parametro, non un asse.
    """
    data = doc.data
    if not isinstance(data, dict):
        return
    base = data.get("base") if isinstance(data.get("base"), dict) else {}
    base_ptr = base.get("pointer") if isinstance(base.get("pointer"), dict) else {}
    streams = data.get("streams") if isinstance(data.get("streams"), dict) else {}
    # Le posizioni dichiarate fuori dagli stream (spread globale, versions,
    # percorso, for_each) valgono per tutti, come il base. Il magazzino privato
    # no: la pipeline non lo legge.
    puntate_doc = _dotted_positions(
        {k: v for k, v in data.items()
         if k != "streams" and not schema.is_private_key(k)})
    # ``streams:`` assente = un solo stream, quello del base (resolve_streams).
    voci = list(streams.items()) or [(None, {})]
    visti: set = set()
    for name, entry in voci:
        entry = entry if isinstance(entry, dict) else {}
        override = entry.get("base") if isinstance(entry.get("base"), dict) else {}
        ov_ptr = (override.get("pointer")
                  if isinstance(override.get("pointer"), dict) else {})
        if override.get("time_mode", base.get("time_mode")) != "normalized":
            continue
        pointer = {**base_ptr, **ov_ptr}
        if "loop_unit" in pointer:
            continue   # dichiarata: valida o no, lo dice _check_loop_unit_value
        puntate_entry = _dotted_positions(entry)
        chiavi = {k for k in EI.LOOP_UNIT_SCOPE
                  if _loop_unit_moves(pointer.get(k))} | puntate_doc | puntate_entry
        if not chiavi:
            continue
        proprie = {k for k in chiavi if k in ov_ptr} | puntate_entry
        site: KeyPath = (("streams", name, "base", "pointer")
                         if proprie and name is not None else ("base", "pointer"))
        if site in visti:
            continue
        visti.add(site)
        quali = ", ".join(sorted(chiavi))
        bag.add(_loop_unit_anchor(doc, site),
                f"'pointer' dichiara {quali} sotto 'time_mode: normalized' "
                "senza 'loop_unit': da PGE v9 quei valori sono letti in "
                "secondi assoluti, non come frazione della durata del sample. "
                "Aggiungi 'loop_unit: normalized' per la lettura di prima, "
                "'loop_unit: seconds' per confermare i secondi.",
                types.DiagnosticSeverity.Warning,
                code=codes.LOOP_UNIT_IMPLICITO,
                data={"fix": {"kind": "add-loop-unit", "path": list(site)}}
                if isinstance(doc.get(site), dict) and doc.get(site) else None)


def _check_range_unit_value(bag: Bag, bpath: KeyPath,
                            grain: Dict[str, Any]) -> None:
    """Il valore di ``grain.duration_range_unit``, quando la chiave e' scritta
    nel blocco (PGE #267).

    Vocabolario chiuso — ``absolute`` | ``relative`` — validato dall'engine
    (``ParameterOrchestrator._range_unit_from_spec``) con
    ``InvalidFieldValueError``. La chiave **vuota** e' un caso a se': l'engine
    distingue assente da nullo (``_KEY_ABSENT``) proprio per non leggerla come
    il default, che e' il silenzio piu' muto possibile — nel file non resta
    niente da cui accorgersi che la riga non e' stata letta."""
    if "duration_range_unit" not in grain:
        return
    unit = grain["duration_range_unit"]
    upath = bpath + ("grain", "duration_range_unit")
    vocabolario = " | ".join(EI.RANGE_UNITS)
    if unit is None:
        bag.add(upath,
                "duration_range_unit scritta e lasciata vuota: l'engine non la "
                f"legge come il default '{EI.RANGE_UNIT_DEFAULT}', la rifiuta "
                f"({vocabolario}). Scrivi l'unita', o togli la riga per la "
                "banda assoluta.",
                code="range-unit-vuota")
        return
    if unit in EI.RANGE_UNITS:
        return
    sug = (_suggest(str(unit), list(EI.RANGE_UNITS))
           if isinstance(unit, str) else None)
    extra = f" Forse '{sug}'?" if sug else ""
    bag.add(upath,
            f"duration_range_unit '{unit}' non ammessa ({vocabolario}).{extra}",
            code="range-unit-sconosciuta", prefer_value=True,
            data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)


def _dotted_reaches(node: Any, target: str) -> bool:
    """Una chiave puntata ``target`` (o un suo discendente, come
    ``base.grain.duration_range.values``) compare da qualche parte in
    ``node``: ``spread.over``, ``versions:``, ``percorso:``, ``for_each``."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and (key == target
                                         or key.startswith(target + ".")):
                return True
            if _dotted_reaches(value, target):
                return True
    elif isinstance(node, (list, tuple)):
        return any(_dotted_reaches(v, target) for v in node)
    return False


def _check_range_unit_band(bag: Bag, doc: Document, m: StudyModel) -> None:
    """``relative`` senza una banda da leggere come frazione.

    L'engine pretende la ``duration_range`` esplicita sotto ``relative``
    (``MissingFieldError``): senza, varrebbe il jitter implicito, che e'
    assoluto, e la chiave non direbbe niente. Si guarda il ``grain``
    **efficace** di ogni stream (base di documento merged con l'override),
    come ``_check_loop_unit``: una banda dichiarata nello stream basta per lo
    stream, e un difetto del base si rileva una volta sola, sulla sua chiave,
    nominando gli stream che lo ereditano.

    La banda puo' arrivare anche da fuori del blocco: un asse il cui path e'
    la banda, o una chiave puntata ``base.grain.duration_range`` (``spread.over``,
    ``versions:``, ``percorso:``, ``for_each``). Limite accettato: un'unita'
    mossa da un asse o da una chiave puntata non si vede, e la lettura resta
    quella statica del blocco."""
    data = doc.data
    if not isinstance(data, dict):
        return
    band_dotted = "base." + "grain.duration_range"
    base = data.get("base") if isinstance(data.get("base"), dict) else {}
    base_grain = base.get("grain") if isinstance(base.get("grain"), dict) else {}
    streams = data.get("streams") if isinstance(data.get("streams"), dict) else {}
    fuori = (any(ax.path == "grain.duration_range" for ax in m.axes.values())
             or _dotted_reaches({k: v for k, v in data.items()
                                 if k != "streams" and not schema.is_private_key(k)},
                                band_dotted))
    if fuori:
        return
    voci = list(streams.items()) or [(None, {})]
    siti: Dict[KeyPath, List[str]] = {}
    for name, entry in voci:
        entry = entry if isinstance(entry, dict) else {}
        override = entry.get("base") if isinstance(entry.get("base"), dict) else {}
        ov_grain = (override.get("grain")
                    if isinstance(override.get("grain"), dict) else {})
        if "duration_range_unit" in ov_grain:
            unit = ov_grain["duration_range_unit"]
            site: KeyPath = ("streams", name, "base", "grain", "duration_range_unit")
        else:
            unit = base_grain.get("duration_range_unit")
            site = ("base", "grain", "duration_range_unit")
        if not EI.range_unit_is_relative(unit):
            continue
        if {**base_grain, **ov_grain}.get("duration_range") is not None:
            continue
        if _dotted_reaches(entry, band_dotted):
            continue
        names = siti.setdefault(site, [])
        if name is not None and site[0] == "base":
            names.append(str(name))
    for site, names in siti.items():
        chi = (f" Lo ereditano senza banda: {', '.join(names)}." if names else "")
        bag.add(site,
                "duration_range_unit: relative senza una 'duration_range': la "
                "banda va dichiarata esplicitamente come frazione della durata "
                "base (senza, varrebbe il jitter implicito, che e' assoluto) — "
                f"l'engine si ferma al parse.{chi}",
                code="range-unit-senza-banda")


def _loop_unit_anchor(doc: Document, site: KeyPath) -> KeyPath:
    """Dove appendere il rilievo: il blocco ``pointer:`` se esiste.

    Puo' non esistere: con la posizione scritta per path puntato non c'e'
    nessun ``pointer:`` da segnare, e ripiegare sul ``base:`` che la ospita
    dice comunque *di chi* e' il rilievo (l'ultimo ripiego, la riga 0, sarebbe
    un rilievo senza casa).
    """
    for kp in (site, site[:-1], ("base",)):
        if doc.entry(kp) is not None:
            return kp
    return site


def _check_param_bounds(bag: Bag, path: KeyPath, dotted: str, v: Any,
                        m: StudyModel, units: _Units = _Units()) -> None:
    if _num(v) is not None:
        _check_bounds_value(bag, path, dotted, v, dotted, units)
        return
    # BP group, diretto o misto (PGE #64): i punti del gruppo vengono validati
    # e confrontati coi bounds la' dentro, sui loro tempi assoluti. Senza
    # questo ramo un gruppo passava muto e i suoi Y non venivano mai visti.
    if _check_bp_groups(bag, path, v, dotted, dotted, units):
        return
    pts: Optional[list] = None
    ppath = path
    if isinstance(v, list) and v and all(
        isinstance(p, (list, tuple)) and len(p) in (2, 3) for p in v
    ):
        pts = v
    elif isinstance(v, dict) and isinstance(v.get("points"), list):
        pts = v["points"]
        ppath = path + ("points",)
        if _check_bp_groups(bag, ppath, pts, dotted, dotted, units):
            return
    if not pts:
        return
    for i, p in enumerate(pts):
        # un ciclo compatto fra i breakpoint ha 3 elementi come [t, v, type]: il
        # secondo e' il suo end_time, non un valore
        if (isinstance(p, (list, tuple)) and len(p) in (2, 3)
                and not isinstance(p[0], (list, tuple))):
            y = _num(p[1])
            if y is not None:
                _check_bounds_value(bag, ppath + (i,), dotted, y,
                                    f"{dotted} t={p[0]!r}", units)


def _check_window_value(bag: Bag, path: KeyPath, env: Any) -> None:
    def check_name(p: KeyPath, name: Any) -> None:
        if isinstance(name, str) and name not in EI.WINDOWS:
            sug = _suggest(name, sorted(EI.WINDOWS))
            extra = f" Forse '{sug}'?" if sug else ""
            bag.add(p, f"Finestra '{name}' sconosciuta.{extra}",
                    code="unknown-window", prefer_value=True,
                    data={"fix": {"kind": "rename-value", "new": sug}} if sug else None)

    if env is None:
        return
    if isinstance(env, str):
        check_name(path, env)
    elif isinstance(env, list):
        for i, name in enumerate(env):
            check_name(path + (i,), name)
    elif isinstance(env, dict):
        check_name(path + ("from",), env.get("from"))
        check_name(path + ("to",), env.get("to"))
        states = env.get("states")
        if isinstance(states, list):
            for i, st in enumerate(states):
                if isinstance(st, (list, tuple)) and len(st) == 2:
                    check_name(path + ("states", i), st[1])


# ---------------------------------------------------------------------------
# Chiavi sconosciute (pass generico sui contesti chiusi)


def _dotted_override_zone(path: KeyPath) -> bool:
    """Zona dove il runtime espande le chiavi puntate: dentro un override di
    stream, fuori dal ramo ``spread`` (granstudies ``_expand_dotted_keys``
    gira dopo ``expand_spreads``, quindi il blocco spread non la vede; le
    chiavi puntate di ``over`` sono path interi con la loro notazione)."""
    return (len(path) >= 2 and path[0] == "streams"
            and (len(path) < 3 or path[2] != "spread"))


def _check_dotted_key(bag: Bag, m: StudyModel, base: KeyPath, key: str) -> None:
    """Valida una chiave puntata di override segmento per segmento, ognuno
    nel contesto della forma annidata equivalente (``axes.density.ramp.step``:
    ``axes`` in stream_override, ``density`` nome libero, ``ramp`` in axis,
    ``step`` in ramp). Sotto ``axes.``/``stack.`` il primo identificatore e'
    un nome d'asse eventualmente dotted: il confine e' risolto col
    boundary-match (assi dichiarati > registro engine > primo segmento) e il
    nome resta un segmento unico."""
    parts, amb = _dotted_key_parts(m, key)
    if amb is not None:
        _report_ambiguous_axis(bag, base + (key,), key, amb)
        return
    problem = _unknown_segment(m, base, parts)
    if problem is None:
        return
    seg, ctx, fixed = problem
    extra = f" Forse intendevi '{fixed}'?" if fixed else ""
    bag.add(base + (key,),
            f"Chiave puntata '{key}': segmento '{seg}' non previsto nel "
            f"contesto '{ctx}'.{extra}",
            types.DiagnosticSeverity.Warning, code="unknown-key",
            data={"fix": {"kind": "rename", "new": fixed}} if fixed else None)


def _dotted_key_parts(m: StudyModel, key: str
                      ) -> Tuple[List[str], Optional[Tuple[str, ...]]]:
    """I segmenti di una chiave puntata, col nome d'asse tenuto intero.

    Sotto ``axes.``/``stack.`` il primo identificatore e' un nome d'asse
    eventualmente dotted, e il suo confine si risolve col boundary-match
    (assi dichiarati > registro engine > primo segmento). Il secondo elemento
    porta i nomi in conflitto quando il confine e' indecidibile."""
    parts: List[str] = key.split(".")
    if parts[0] in ("axes", "stack") and len(parts) > 1:
        axis, tail, amb = EI.split_axis_key(".".join(parts[1:]),
                                            frozenset(m.axes))
        if amb is not None:
            return parts, amb
        parts = [parts[0], axis, *tail]
    return parts, None


def _unknown_segment(m: StudyModel, base: KeyPath, parts: List[str]
                     ) -> Optional[Tuple[str, str, Optional[str]]]:
    """Il primo segmento che il contesto della forma annidata non prevede.

    ``(segmento, contesto, chiave corretta o None)``, oppure None se ogni
    segmento regge. Un contesto a nomi liberi (``axes``, ``stack``, ...) non
    giudica il suo segmento."""
    axis_names = frozenset(m.axes)
    for i, seg in enumerate(parts):
        ctx = schema.context_for_path(base + tuple(parts[:i]), axis_names)
        if ctx not in schema.CLOSED_CONTEXTS:
            continue
        allowed = [k.name for k in schema.keys_for(ctx)]
        if seg in allowed:
            continue
        sug = _suggest(seg, allowed)
        fixed = ".".join(parts[:i] + [sug] + parts[i + 1:]) if sug else None
        return seg, ctx, fixed
    return None


# ---------------------------------------------------------------------------
# ``for_each:``: una cartella per combinazione (gl-ls #48, #57)


def _check_for_each(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Il blocco ``for_each:`` (granstudies ``for_each.py``).

    Nessuna chiave e' riservata: la forma di un asse la dice il **valore**
    (``for_each.axis_form``). Una lista o un generatore e' una manopola
    singola, e allora la chiave e' un path puntato nel documento; un dict senza
    marcatori e' un asse a stati nominati, la chiave e' un nome libero e i path
    sono quelli dentro gli stati.

    I path si seguono sul documento vero, con la regola di ``_set_path``
    (``for_each.assign``), non sullo schema: ``stack.seed`` e' una chiave del
    linguaggio, ma senza un blocco ``stack:`` la patch si ferma. Lo schema
    parla dopo, e solo della foglia che la patch **crea**: il runtime la lascia
    passare qualunque nome abbia, e un refuso li' non muove niente in silenzio.
    Per questo e' un warning, mentre cio' che il runtime rifiuta e' un errore.

    Ogni stato si applica da solo: due assi che si toccano sono gia' un errore
    (``_for_each_collisions``), quindi nessun asse puo' preparare la sezione
    di cui un altro ha bisogno."""
    fpath: KeyPath = (FE.BLOCK,)
    block = doc.get(fpath)
    if block is None:
        return
    if not isinstance(block, dict) or not block:
        bag.add(fpath,
                "'for_each' e' un mapping di assi non vuoto, uno per riga: "
                "'base.distribution: [0, 0.5, 1]' (la chiave e' il path da "
                "patchare) oppure 'griglia: {fitta: {<path>: <valore>}}' (nome "
                "libero, stati nominati). Senza assi, togli il blocco.",
                code="for-each-type")
        return
    # (asse, etichetta nella cartella, path che tocca)
    parsed: List[Tuple[str, str, List[Tuple[KeyPath, str]]]] = []
    for name, cfg in block.items():
        kp = fpath + (name,)
        if not isinstance(name, str):
            bag.add(_fe_anchor(doc, kp), _fe_not_a_string(name, "il nome dell'asse"),
                    code="for-each-path")
            continue
        estranee, bundle = FE.generator_named_states(cfg)
        if estranee or bundle:
            problema = (f"ma ha anche {estranee}, che un generatore non conosce"
                        if estranee else
                        f"ma {bundle} vale un dict di override, cioe' uno stato")
            bag.add(kp,
                    f"for_each: l'asse '{name}' e' letto come generatore (c'e' "
                    f"una chiave fra {' | '.join(GEN_MARKERS)}) {problema}. In un "
                    "asse a stati nominati nessuno stato puo' chiamarsi "
                    f"{' | '.join(GEN_MARKERS)}: rinominalo.",
                    code="for-each-state")
            continue
        form = FE.axis_form(cfg)
        if form == "invalid":
            bag.add(kp,
                    f"for_each: l'asse '{name}' dev'essere una lista, un "
                    "generatore (values | ramp | banda) o un dict di stati "
                    "nominati.", code="for-each-type")
            continue
        if form == "knob":
            parsed.append((name, FE.axis_label(name),
                           [(kp, name)] if _fe_knob(bag, doc, m, kp, name, cfg)
                           else []))
        else:
            parsed.append((name, FE.slug(name),
                           _fe_states(bag, doc, m, kp, name, cfg)))
    _for_each_collisions(bag, parsed)


def _fe_anchor(doc: Document, kp: KeyPath) -> KeyPath:
    """Dove sta ``kp`` nel testo, o il contenitore piu' vicino che si ritrova.
    Le posizioni indicizzano le chiavi com'erano scritte, i dati come le ha
    lette YAML: ``on:`` e' ``"on"`` di la' e ``True`` di qua."""
    out = kp[:1]
    for key in kp[1:]:
        written = doc.written_key(out, key)
        if written is None:
            break
        out += (written,)
    return out


def _fe_not_a_string(name: Any, cosa: str) -> str:
    return (f"for_each: {cosa} {name!r} non e' una stringa (YAML l'ha letto come "
            f"{type(name).__name__}): scrivilo fra virgolette.")


def _fe_knob(bag: Bag, doc: Document, m: StudyModel, kp: KeyPath, name: str,
             cfg: Any) -> bool:
    """Un asse a manopola singola: i valori, il path, i bounds. ``True`` se il
    path e' una stringa ben formata, cioe' se partecipa alle collisioni."""
    if not _fe_segments(bag, kp, name, "for_each"):
        return False
    values, vpath = (cfg, kp) if isinstance(cfg, list) else (
        cfg.get("values"), kp + ("values",))
    problem = _fe_values_problem(name, cfg, values)
    if problem is not None:
        bag.add(kp, f"for_each: l'asse '{name}' {problem}", code="for-each-values")
        return True
    if isinstance(values, list):
        _fe_twins(bag, name, [(vpath + (i,), FE.value_label(v), repr(v))
                              for i, v in enumerate(values)])
    patched = _fe_document(doc)
    # i valori di una manopola sono scalari: uno vale l'altro per dire se la
    # patch regge
    sample = values[0] if isinstance(values, list) else 0.0
    if not _fe_patch(bag, m, kp, name, sample, patched, "for_each"):
        return True
    _fe_second_generator(bag, doc, m, kp, name, patched, "for_each")
    dotted = name[len("base."):] if name.startswith("base.") else None
    if dotted in EI.PARAMS and isinstance(values, list):
        units = _units_of(doc, m, ("base",))
        for i, v in enumerate(values):
            _check_bounds_value(bag, vpath + (i,), dotted, v,
                                f"for_each['{name}'][{i}]", units)
    return True


def _fe_values_problem(name: str, cfg: Any, values: Any) -> Optional[str]:
    """Perche' i valori di una manopola non diventano nomi di cartella."""
    if isinstance(cfg, dict):
        markers = [mk for mk in GEN_MARKERS if mk in cfg]
        if len(markers) > 1:
            return (f"ha piu' generatori {markers}: ne serve uno fra "
                    f"{' | '.join(GEN_MARKERS)}.")
        if markers == ["ramp"]:
            r = cfg["ramp"]
            missing = [k for k in ("start", "stop", "step")
                       if not isinstance(r, dict) or k not in r]
            return (f"ha una 'ramp' incompleta: manca {missing}."
                    if missing else None)
        if markers == ["base"]:
            return (None if "n" in cfg else
                    "ha una banda senza 'n': qui i valori si contano, e nessuna "
                    "camminata-X lo fa al posto suo.")
        if not isinstance(values, list):
            return (f"vuole una lista in 'values' (trovato {values!r}), anche "
                    f"per un valore solo: 'values: [{values}]'.")
    if not values:
        return "non produce nessun valore."
    for v in values:
        if isinstance(v, float) and not math.isfinite(v):
            return f"ha un valore non finito ({v!r})."
        if isinstance(v, (list, dict)):
            return ("ha un valore non scalare, che non puo' diventare un nome di "
                    "cartella. Dagli un nome tu, con un asse a stati nominati: "
                    f"'{FE.axis_label(name)}: {{rada: {{{name}: [...]}}}}'.")
    return None


def _fe_states(bag: Bag, doc: Document, m: StudyModel, kp: KeyPath, name: str,
               cfg: Dict[Any, Any]) -> List[Tuple[KeyPath, str]]:
    """Gli stati di un asse, ognuno applicato a una copia del documento.
    Ritorna i path che l'asse tocca."""
    touched: List[Tuple[KeyPath, str]] = []
    _fe_twins(bag, name, [(kp + (stato,), FE.slug(str(stato)), f"'{stato}'")
                          for stato in cfg])
    for stato, bundle in cfg.items():
        skp = kp + (stato,)
        dove = f"for_each: asse '{name}', stato '{stato}'"
        if not isinstance(bundle, dict):
            bag.add(_fe_anchor(doc, skp),
                    f"{dove}: uno stato e' un bundle di override '{{path "
                    f"puntato: valore}}', es. '{stato}: {{base.distribution: "
                    "0.5}'. Vuoto ({}) e' lecito: e' lo stato che non tocca "
                    "niente.", code="for-each-state")
            continue
        patched = _fe_document(doc)
        for path, value in bundle.items():
            pkp = _fe_anchor(doc, skp + (path,))
            if not isinstance(path, str):
                bag.add(pkp, _fe_not_a_string(path, "il path"),
                        code="for-each-path")
                continue
            if not _fe_segments(bag, pkp, path, dove):
                continue
            touched.append((pkp, path))
            if _fe_patch(bag, m, pkp, path, value, patched, dove):
                _fe_second_generator(bag, doc, m, pkp, path, patched, dove)
    return touched


def _fe_document(doc: Document) -> Dict[str, Any]:
    """Una copia del documento senza ``for_each:``, su cui provare le patch."""
    return copy.deepcopy({k: v for k, v in doc.data.items() if k != FE.BLOCK})


def _fe_segments(bag: Bag, kp: KeyPath, path: str, dove: str) -> bool:
    if all(path.split(".")):
        return True
    bag.add(kp, f"{dove}: '{path}' non e' un path del documento (segmento "
            "vuoto, un punto di troppo).", code="for-each-path")
    return False


def _fe_patch(bag: Bag, m: StudyModel, kp: KeyPath, path: str, value: Any,
              patched: Dict[str, Any], dove: str) -> bool:
    """Applica una patch a ``patched`` e dice cosa non va. ``True`` se ha
    scritto in un posto che qualcuno legge."""
    got = FE.assign(patched, path, value)
    if got.problem == "ambiguous":
        bag.add(kp,
                f"{dove}: il path '{path}' e' ambiguo, "
                f"{'sotto ' + repr(got.where) if got.where else 'alla radice'} la "
                f"chiave puo' essere {' o '.join(repr(n) for n in got.names)}. "
                "Rinomina una delle due, o assegna l'intero sotto-albero dal "
                "livello sopra.", code="ambiguous-axis")
        return False
    if got.problem == "scalar":
        bag.add(kp, f"{dove}: il path '{path}' scende dentro '{got.where}', che "
                "nel documento non e' un mapping.", code="for-each-path")
        return False
    if got.problem == "section":
        bag.add(kp,
                f"{dove}: '{path}' e' una sezione del documento e il valore "
                f"{value!r} non e' un dict: la patch la cancellerebbe. Il path di "
                f"una manopola scende dentro la sezione ('{path}.<chiave>').",
                code="for-each-path")
        return False
    if not got.problem and not got.created:
        # la chiave c'e' gia' nel documento: se non va, l'ha gia' detto la
        # diagnostica di quella riga
        return not _for_each_dead_target(bag, m, kp, path, list(got.keys), dove)
    parts = list(got.keys) if got.created else _dotted_key_parts(m, path)[0]
    if got.created and _for_each_dead_target(bag, m, kp, path, parts, dove):
        return False
    unknown = _unknown_segment(m, (), parts)
    if unknown is None:
        if got.created:
            return True
        bag.add(kp,
                f"{dove}: il path '{path}' non esiste nel documento: manca "
                f"'{got.where}'. Una patch crea una chiave, non la sezione che "
                f"la contiene: dichiara '{got.where}' nel documento, o assegnala "
                "intera con un dict in uno stato.",
                code="for-each-path")
        return False
    seg, ctx, fixed = unknown
    # dimenticare ``base.`` e' l'errore piu' probabile: il nome e' un
    # parametro engine, ma nel documento vive dentro ``base:``
    if seg == parts[0] and _unknown_segment(m, ("base",), path.split(".")) is None:
        fixed = f"base.{path}"
    extra = f" Forse intendevi '{fixed}'?" if fixed else ""
    esito = ("la patch scriverebbe una chiave che nessuno legge, e le "
             "combinazioni uscirebbero identiche" if got.created
             else f"'{got.where}' non c'e'")
    bag.add(kp,
            f"{dove}: '{path}' non e' un path del documento — il segmento "
            f"'{seg}' non e' previsto nel contesto '{ctx}', {esito}.{extra}",
            types.DiagnosticSeverity.Warning if got.created
            else types.DiagnosticSeverity.Error,
            code="for-each-path",
            data={"fix": {"kind": "rename", "new": fixed}} if fixed else None)
    return False


def _fe_second_generator(bag: Bag, doc: Document, m: StudyModel, kp: KeyPath,
                         path: str, patched: Dict[str, Any], dove: str) -> None:
    """La patch **assegna** la chiave che nomina, non cambia forma all'asse:
    ``axes.density.ramp`` su un asse a ``values`` gli affianca un secondo
    generatore, e il parse rifiuta la combinazione. Il documento scritto e'
    sano, quindi nessun altro controllo lo vede."""
    if not path.startswith("axes."):
        return
    for name, cfg in (patched.get("axes") or {}).items():
        if (not isinstance(name, str) or not isinstance(cfg, dict)
                or not path.startswith(f"axes.{name}.")):
            continue
        prima = doc.get(("axes", name))
        gia = [mk for mk in GEN_MARKERS if isinstance(prima, dict) and mk in prima]
        markers = [mk for mk in GEN_MARKERS if mk in cfg]
        if (len(markers) > 1 and len(gia) == 1
                and not _generator_from_streams(doc, m, name)):
            bag.add(kp,
                    f"{dove}: '{path}' affianca un secondo generatore all'asse "
                    f"'{name}', che nel documento ha gia' '{gia[0]}': il parse "
                    "rifiuta questa combinazione. Per cambiare forma all'asse "
                    f"assegnalo intero: 'axes.{name}: {{...}}'.",
                    code="for-each-generator")


def _fe_twins(bag: Bag, name: str, items: List[Tuple[KeyPath, str, str]]) -> None:
    """Due valori (o due stati) con la stessa etichetta, a meno delle
    maiuscole: due combinazioni in una cartella sola."""
    seen: Dict[str, str] = {}
    for kp, label, come in items:
        key = label.casefold()
        if key not in seen:
            seen[key] = come
            continue
        bag.add(_fe_anchor(bag.doc, kp),
                f"for_each: l'asse '{name}' da' la stessa cartella "
                f"('...={label}') a {seen[key]} e {come}: togli il doppione, o dai i "
                "nomi tu con un asse a stati nominati.",
                code="for-each-collision", prefer_value=isinstance(kp[-1], int))


def _for_each_collisions(
    bag: Bag, axes: List[Tuple[str, str, List[Tuple[KeyPath, str]]]]
) -> None:
    """Fra assi diversi: la stessa etichetta, o path che si toccano.

    Il valore si assegna, non si fonde: con due path uguali o uno dentro
    l'altro quello finale dipenderebbe dall'ordine di dichiarazione. Un rilievo
    per asse."""
    for i, (name, label, touched) in enumerate(axes):
        for prima, altra, toccati in axes[:i]:
            if label == altra:
                bag.add((FE.BLOCK, name),
                        f"for_each: gli assi '{prima}' e '{name}' danno la stessa "
                        f"etichetta '{label}' nel nome della cartella. Un asse a "
                        "stati nominati porta il nome che gli dai.",
                        code="for-each-collision")
                break
            hit = next(((kp, p, q) for kp, p in touched for _kq, q in toccati
                        if FE.overlap(p, q)), None)
            if hit is None:
                continue
            kp, p, q = hit
            quali = (f"entrambi '{p}'" if p == q
                     else f"'{q}' e '{p}', uno dentro l'altro")
            bag.add(kp,
                    f"for_each: gli assi '{prima}' e '{name}' toccano {quali}: il "
                    "valore finale dipenderebbe dall'ordine. Uniscili in un solo "
                    "asse a stati nominati.", code="for-each-collision")
            break


# Le chiavi che lo schema tiene solo per diagnosticarle (``kind="deprecated"``),
# con la grafia che le sostituisce come segmento di path: la ``duration:``
# top-level e' vietata (granstudies #42), ``dephase`` e' morta (PGE #204).
_DEAD_SEGMENTS = {("root", "duration"): "base.duration",
                  ("engine_stream", "dephase"): "deviation_probability"}


def _for_each_dead_target(bag: Bag, m: StudyModel, kp: KeyPath, key: str,
                          parts: List[str], dove: str) -> bool:
    """Un path di ``for_each`` che arriva a una chiave vietata o morta.

    Il path regge segmento per segmento — lo schema quelle chiavi le conosce,
    per poterle spiegare — ma la patch scriverebbe dove il runtime rifiuta
    (``duration`` top-level) o dove l'engine non legge piu' (``dephase``).
    ``True`` se la diagnostica e' stata emessa."""
    axis_names = frozenset(m.axes)
    for i, seg in enumerate(parts):
        ctx = schema.context_for_path(tuple(parts[:i]), axis_names)
        k = schema.key_in(ctx, seg)
        if k is None or k.kind != "deprecated":
            continue
        new_seg = _DEAD_SEGMENTS.get((ctx, seg))
        fixed = ".".join(parts[:i] + [new_seg] + parts[i + 1:]) if new_seg else None
        extra = f" Forse intendevi '{fixed}'?" if fixed else ""
        bag.add(kp,
                f"{dove}: '{key}' arriva a '{seg}', che il documento non "
                f"accetta piu' (vedi l'hover della chiave).{extra}",
                code="for-each-path",
                data={"fix": {"kind": "rename", "new": fixed}} if fixed else None)
        return True
    return False


def _check_unknown_keys(bag: Bag, doc: Document, m: StudyModel) -> None:
    axis_names = frozenset(m.axes)
    for entry in list(doc.iter_entries()):
        if entry.kind != "mapping":
            continue
        ctx = schema.context_for_path(entry.path, axis_names)
        value = doc.get(entry.path)
        if not isinstance(value, dict):
            continue
        # asse ``versions:`` a Forma 1 (manopole co-varianti) / Forma 2 (stati):
        # le sotto-chiavi sono nomi liberi, non le chiavi di un generatore Env,
        # quindi non vanno trattate come chiavi sconosciute del contesto env.
        if (len(entry.path) == 2 and entry.path[0] == "versions"
                and entry.path[1] not in VERSIONS_RESERVED
                and not any(mk in value for mk in GEN_MARKERS)):
            continue
        # figli diretti di axes:/stack: negli override: nomi d'asse letterali,
        # ma una chiave puntata (es. 'density.baseline') segue il boundary del
        # nome d'asse — qui si intercetta solo l'ambiguita'
        if ctx in ("axes", "stack") and _dotted_override_zone(entry.path):
            for key in value:
                if isinstance(key, str) and "." in key and all(key.split(".")):
                    _, _, amb = EI.split_axis_key(key, axis_names)
                    if amb is not None:
                        _report_ambiguous_axis(bag, entry.path + (key,), key, amb)
        # ``deviation_probability`` e' due cose in una: un envelope globale
        # (``{points: ...}``, o un generatore che lo produce) e la forma
        # per-parametro. Solo la seconda ha un vocabolario chiuso.
        if ctx == "deviation_probability" and (
                "points" in value or _generator_node(value)):
            continue
        if ctx not in schema.CLOSED_CONTEXTS:
            continue
        allowed = [k.name for k in schema.keys_for(ctx)]
        for key in value:
            if not isinstance(key, str) or key in allowed:
                continue
            # magazzino privato al root (``_assi:``): la pipeline lo ignora
            if not entry.path and schema.is_private_key(key):
                continue
            # i contesti env/axis condividono il vocabolario banda: gia' coperti
            if ctx == "walk" or (ctx == "axis" and key in ("rand", "cps")):
                continue  # errori dedicati altrove
            if ctx == "spread_strategy" and exprlang.is_corredo(value) and \
                    key in (exprlang.CORREDO_KEY, exprlang.CYCLE_KEY):
                continue  # un corredo fuori posto: lo dice _check_spread
            if ctx == "spread" and split_spread_over_key(key) is not None:
                continue  # dotted over.<path>: path e strategy in _check_spread
            if "." in key and _dotted_override_zone(entry.path) and all(key.split(".")):
                _check_dotted_key(bag, m, entry.path, key)
                continue
            sug = _suggest(key, allowed)
            extra = f" Forse intendevi '{sug}'?" if sug else ""
            bag.add(entry.path + (key,),
                    f"Chiave '{key}' non prevista nel contesto '{ctx}'.{extra}",
                    types.DiagnosticSeverity.Warning, code="unknown-key",
                    data={"fix": {"kind": "rename", "new": sug}} if sug else None)


# ---------------------------------------------------------------------------
# Manopole ``let:`` a tre livelli (documento / gruppo / voce)

def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _referenced_names(doc: Document) -> set:
    """L'unione dei nomi referenziati da qualunque espressione del documento
    (i candidati a manopole effettivamente usate)."""
    return _nomi_letti(doc, doc.data)


def _nomi_letti(doc: Document, node: Any) -> set:
    """I nomi letti dalle espressioni di ``node`` e da quelle che una
    combinazione di ``for_each:`` puo' scrivere: li' ogni testo vale, perche'
    ``base.pan.expr: ['k', 'k * 2']`` e' una lista."""
    testi = list(exprlang.expr_texts(node))
    coda = [doc.data.get(FE.BLOCK)]
    while coda:
        x = coda.pop()
        if isinstance(x, str):
            testi.append(x)
        elif isinstance(x, (dict, list)):
            coda += x.values() if isinstance(x, dict) else x
    return {n for text in testi for n in exprlang.names_in(text)}


def _let_names(node: Any) -> List[str]:
    return [k for k in node] if isinstance(node, dict) else []


def _check_let_blocks(bag: Bag, doc: Document, m: StudyModel) -> None:
    """Manopole ``let:`` di documento / gruppo / voce: ombreggiamento fra i
    livelli, collisione con le variabili di ``versions:``, manopole non
    referenziate e vincoli della forma compatta a cicli. Lo *schema* dei valori
    (nomi liberi, Env ricorsivo) e la valutazione delle expr derivate passano da
    schema/``_check_expr_nodes``."""
    data = doc.data
    if not isinstance(data, dict):
        return
    used = _referenced_names(doc)

    doc_let = data.get("let")
    doc_names = set(_let_names(doc_let))
    if isinstance(doc_let, dict):
        for var, val in doc_let.items():
            if var not in used:
                _unreferenced(bag, ("let", var), var, "documento")
            _check_compact_knob(bag, ("let", var), val, f"let['{var}']")

    versions = data.get("versions")
    versions_vars = {
        k for k in versions if k not in VERSIONS_RESERVED
    } if isinstance(versions, dict) else set()

    streams = data.get("streams")
    if not isinstance(streams, dict):
        return
    for sname, scfg in streams.items():
        if not isinstance(scfg, dict):
            continue
        group_let = scfg.get("let")
        group_names = set(_let_names(group_let))
        gpath: KeyPath = ("streams", sname, "let")
        if isinstance(group_let, dict):
            # la vede solo la sua entry, com'e' scritta: non un altro stream,
            # e nemmeno lo ``spread:`` globale (``group_let._guard_referenced``)
            suoi = _nomi_letti(doc, scfg)
            for var, val in group_let.items():
                if var in doc_names:
                    _shadow(bag, gpath + (var,), var, "documento")
                elif var not in suoi:
                    _unreferenced(bag, gpath + (var,), var, f"gruppo '{sname}'",
                                  altrove=var in used)
                _check_compact_knob(bag, gpath + (var,), val,
                                    f"streams['{sname}'].let['{var}']")

        spread = scfg.get("spread")
        voice_let = spread.get("let") if isinstance(spread, dict) else None
        vpath: KeyPath = ("streams", sname, "spread", "let")
        if isinstance(voice_let, dict):
            for var in voice_let:
                if var in group_names:
                    _shadow(bag, vpath + (var,), var, f"gruppo '{sname}'")
                elif var in doc_names:
                    _shadow(bag, vpath + (var,), var, "documento")
                elif var in versions_vars:
                    bag.add(vpath + (var,),
                            f"spread.let: la manopola '{var}' e' omonima di una "
                            "variabile di 'versions:' — collisione fra assi "
                            "ortogonali e manopole di voce.",
                            code="let-versions-collision")
                elif var not in used:
                    _unreferenced(bag, vpath + (var,), var,
                                  f"spread.let di '{sname}'")


def _shadow(bag: Bag, path: KeyPath, var: str, ancestor: str) -> None:
    bag.add(path,
            f"let: la manopola '{var}' ridichiara un nome gia' in scope nel "
            f"livello superiore ({ancestor}) della sua linea — l'ombreggiamento "
            "fra livelli e' vietato (due gruppi fratelli possono invece "
            "condividere un nome).",
            code="let-shadow")


def _unreferenced(bag: Bag, path: KeyPath, var: str, where: str,
                  altrove: bool = False) -> None:
    bag.add(path,
            f"let: la manopola '{var}' ({where}) non e' referenziata da nessuna "
            "espressione — una manopola non usata e' inerte (come una variabile "
            "di 'versions:' non referenziata)."
            + (" Chi legge un'omonima fuori da questo stream non legge questa."
               if altrove else ""),
            code="let-unreferenced")


def _check_compact_knob(bag: Bag, path: KeyPath, spec: Any, label: str) -> None:
    """Forma compatta a cicli in un Env dello studio (runtime
    ``value_generators.expand_compact``).

    Vale ovunque il runtime attraversi la seam ``expand_env``: le manopole di
    ``let:``, ma anche ogni Env di banda e di camminata (``base``/``range``/
    ``drift.step``) che passa da ``expand_params``. Non e' una regola del
    ``let:``, e' una regola della forma.

    Due vincoli sono dello studio. ``end_time`` dev'essere 1: l'Env vive su un
    asse normalizzato in [0, 1], non sui secondi. I punti del pattern devono
    essere coppie ``[x%, y]``: il tipo d'interpolazione per-punto (3-tuple
    dell'engine) non ha rappresentazione nelle forme statiche di Env di studio,
    dove ``type`` e' globale. Tutto il resto lo giudica il motore: lo studio
    espande con il suo builder, e la regola e' la stessa dei blocchi ``base:``
    (``envelope_form.builder_problems``).

    Una forma che il runtime non riconosce come compatta per uno slot sbagliato
    (``n_reps: true``, un pattern vuoto) passa invariata e cade al primo uso,
    con un errore che lo slot non lo nomina: qui si dice subito quale."""
    if not FORM.attempts_compact(spec):
        return
    end_time = _num(spec[1])
    if end_time is not None and end_time != 1:
        bag.add(path + (1,),
                f"{label}: forma compatta, 'end_time' deve essere 1 (ricevuto "
                f"{end_time:g}) — l'Env vive su un asse normalizzato in "
                "[0, 1], non in secondi.",
                code="compact-end-time", prefer_value=True,
                data={"fix": {"kind": "rename-value", "new": "1"}})
    for i, p in enumerate([] if looks_like_bp_group(spec[0]) else spec[0]):
        if isinstance(p, list) and len(p) != 2:
            bag.add(path + (0, i),
                    f"{label}: forma compatta, i punti del pattern devono "
                    f"essere coppie [x%, y] (ricevuto {list(p)!r}) — il tipo "
                    "per-punto non esiste in un Env di studio, usa 'type' "
                    "globale (quarto elemento della forma compatta).",
                    code="compact-point", prefer_value=True)
    _report_form(bag, path, list(FORM.builder_problems(spec)), label)


# ---------------------------------------------------------------------------
# Nodi-expr: stessa diagnostica del runtime


def _reads_versions(doc: Document, p: KeyPath) -> bool:
    """Il nodo a ``p``, fuori da ``spread:``, si valuta dopo che ``versions:``
    o ``percorso:`` ha messo i suoi valori.

    Non il ``let:`` di documento, che si risolve al load. E nemmeno quello di
    gruppo se c'e' una entry-spread: il comando scrive prima gli stream espansi
    del documento a riposo, e per farlo risolve i gruppi
    (``granstudies.__main__._write_expanded_streams``)."""
    if p[0] in ("let", "versions", "percorso", "for_each"):
        return False
    return not (p[0] == "streams" and p[2:3] == ("let",)
                and any("spread" in cfg for _n, cfg in _streams_items(doc)))


#: Come si dice che un comando mette il valore che a riposo manca.
_NO_REST = {
    "versions": "'versions' funziona, perche' ogni versione ne mette uno",
    "percorso": "'percorso' funziona, perche' ogni istanza ne mette uno",
}
_NO_REST_TUTTI = ("'versions' e 'percorso' funzionano, perche' ogni versione e "
                  "ogni istanza ne mettono uno")


def _senza_riposo(scope: Manopole, comando: str, fornite: Dict[Any, Any],
                  text: str, let: Dict[Any, Any]) -> Optional[ValueError]:
    """L'espressione coi nomi che ``comando`` mette ogni volta: l'errore che
    resta, o None. Un valore ce l'hanno, e qui non si sa quale."""
    scope = scope.con({k: v for k, v in fornite.items() if k not in scope.valori})
    if comando == "percorso":       # una traiettoria e' un numero: il tipo si sa
        scope = replace(scope, mosse=scope.mosse - set(fornite))
    try:
        exprlang.eval_expr(text, {**scope.valori, **let})
    except ValueError as e:
        if scope.crede(e, let):
            return e
    return None


def _check_expr_nodes(bag: Bag, doc: Document, m: StudyModel) -> None:
    supplied = {"versions": _versions_supplied(doc, m),
                "percorso": _percorso_supplied(doc, m)}
    # (nodo, errore a riposo, {comando che lo legge: i nomi che ci mette})
    mancano: List[Tuple[KeyPath, ValueError, Dict[str, set]]] = []
    for entry in list(doc.iter_entries()):
        if entry.kind != "mapping":
            continue
        # i nodi-expr dentro un blocco spread (spread.n e spread.over.*, in
        # forma annidata o puntata) sono validati da _check_spread, che gestisce
        # le bande-let e lo scope i/n: qui si saltano per non duplicarli.
        p = entry.path
        if len(p) >= 3 and p[0] == "streams" and p[2] == "spread":
            continue
        if p and p[0] == "spread":
            continue
        # il magazzino privato non si valuta: un nome li' dentro e' in scope
        # solo dove l'alias lo porta, e li' la expr si valuta gia'
        if p and schema.is_private_key(p[0]):
            continue
        # slot strutturali di un asse (baseline, values[i]): un nodo-expr li'
        # non e' ammesso *a prescindere* dal fatto che l'espressione regga —
        # lo dice _check_structural_slot, e validarla qui aggiungerebbe solo
        # rumore sopra il messaggio che conta.
        if _is_structural_slot_path(p):
            continue
        # un nodo-expr annidato dentro il 'let' di un altro nodo-expr non e'
        # standalone: lo valida (parse ricorsivo) e lo risolve (lazy, con i
        # fratelli in scope) il nodo contenitore — qui darebbe falsi 'nome
        # ignoto' sui riferimenti ai fratelli. Il match e' su 'let' come chiave
        # contenitore (il cui genitore e' un nodo-expr), non come nome di
        # variabile: cosi' una variabile chiamata 'let' non e' un falso skip.
        if any(
            seg == "let" and i + 1 < len(p) and exprlang.is_expr_node(doc.get(p[:i]))
            for i, seg in enumerate(p)
        ):
            continue
        value = doc.get(p)
        if not exprlang.is_expr_node(value):
            continue
        scope = manopole.in_scope(doc, p)
        # l'iniezione per nome vince sul ``let`` del nodo; dentro un blocco
        # ``let:`` invece i fratelli gli stanno sotto (``resolve_knobs``)
        fratello = p[:-1] == ("let",) or (len(p) == 4 and p[0] == "streams"
                                          and p[2] == "let")
        sopra = ({} if len(p) == 2 else manopole.di_documento(doc).valori
                 ) if fratello else scope.valori
        try:
            text, let = exprlang.parse_expr_node(exprlang.inject(value, sopra))
        except ValueError as e:
            bag.add(p, str(e), code="expr", prefer_value=False)
            continue
        # le manopole di documento/gruppo in scope entrano nella valutazione,
        # cosi' un riferimento a una manopola di ``let:`` non e' un 'nome ignoto'
        try:
            exprlang.eval_expr(text, {**scope.valori, **let})
        except ValueError as e:
            comandi = ([c for c, nomi in supplied.items() if e.nome in nomi]
                       if isinstance(e, exprlang.NomeIgnoto)
                       and _reads_versions(doc, p) else [])
            restano = {c: _senza_riposo(scope, c, supplied[c], text, let)
                       for c in comandi}
            usate = manopole.nomi_usati(value) - set(let) - set(scope.valori)
            genera = {c: (usate | {e.nome}) & set(supplied[c])
                      for c, resta in restano.items() if resta is None}
            if genera:
                mancano.append((p, e, genera))
                continue
            errore = next(iter(restano.values()), e)
            if scope.crede(errore, let):
                bag.add(p + ("expr",), str(errore), code="expr", prefer_value=True)

    # un comando genera solo se legge tutti i nodi
    funzionano = [c for c in supplied if all(c in g for _p, _e, g in mancano)]
    told: set = set()
    for p, e, genera in mancano:
        if not funzionano:
            bag.add(p + ("expr",), str(e), code="expr", prefer_value=True)
            continue
        for nome in sorted(genera[funzionano[0]] - told):
            told.add(nome)
            come = (_NO_REST_TUTTI if len(funzionano) > 1
                    else _NO_REST[funzionano[0]])
            bag.add(p + ("expr",),
                    f"'{nome}' non ha un valore a riposo: {come}; 'stack' "
                    "legge il documento a riposo e si ferma («nome ignoto»). "
                    f"Dichiaralo in 'let:', es. 'let: {{{nome}: ...}}'.",
                    types.DiagnosticSeverity.Warning,
                    code=f"{funzionano[0]}-no-rest", prefer_value=True)


# ---------------------------------------------------------------------------
# Il corredo e i due ruoli di una lista
#
# Port delle guardie di granulation-studies #47-#54. Sono quasi tutte statiche:
# l'editor le da' mentre si scrive, dove il runtime le darebbe solo al load.
# I messaggi sono portati alla lettera — due diagnostiche che dicono la stessa
# cosa con parole diverse sono un bug di prodotto.

# Chiavi che marcano un generatore Y. Il vocabolario e' condiviso dalle due
# famiglie di ruolo: dice **da dove vengono i numeri**, non come si leggono.
_Y_GENERATOR_KEYS = frozenset({"values", "ramp", "base"})


def _is_generator_node(v: Any) -> bool:
    return isinstance(v, dict) and any(k in v for k in _Y_GENERATOR_KEYS)


def _check_corredi(bag: Bag, doc: Document, m: StudyModel) -> None:
    """I corredi, il wrapper di ruolo e i loro spostamenti."""
    _check_let_corredi(bag, doc, ("let",), doc.get(("let",)), voce=False)
    for nome, cfg in _streams_items(doc):
        base = ("streams", nome)
        _check_let_corredi(bag, doc, base + ("let",), cfg.get("let"), voce=False)
        spread = (_merged_spread(doc.get(("spread",)), cfg["spread"])
                  if "spread" in cfg else None)
        if isinstance(spread, dict):
            _check_let_corredi(bag, doc, base + ("spread", "let"),
                               spread.get("let"), voce=True)
    _check_linear_env_ruolo(bag, doc)
    _check_corredi_mossi(bag, doc)
    _check_corredi_consumo(bag, doc)


def _streams_items(doc: Document):
    streams = doc.get(("streams",))
    if not isinstance(streams, dict):
        return []
    return [(k, v) for k, v in streams.items() if isinstance(v, dict)]


def _check_let_corredi(bag: Bag, doc: Document, kp: KeyPath, blocco: Any,
                       *, voce: bool) -> None:
    """Le dichiarazioni di un blocco ``let:``: corredi, politica, ruolo."""
    if not isinstance(blocco, dict):
        return
    # un ``let:`` di gruppo riceve le manopole di documento prima di risolversi
    sopra = manopole.di_documento(doc).valori if len(kp) > 1 else {}
    for nome, val in blocco.items():
        qui = kp + (nome,)
        if exprlang.is_corredo(val):
            if voce:
                # A livello di voce ``i`` e' gia' fissato: una lista qui non
                # avrebbe nessun indice da cui essere letta.
                bag.add(qui,
                        f"spread.let: '{nome}' dichiara un corredo — a livello "
                        "di voce 'i' e' gia' fissato, quindi una lista qui non "
                        "avrebbe nessun indice da cui essere letta.",
                        code=codes.CORREDO, prefer_value=True)
                continue
            if manopole.scrive_for_each(doc.data, ".".join(map(str, qui))):
                # i numeri li mette ogni combinazione: qui conta la sola forma
                problema = generatori.corredo_problem(nome, val)
                if problema:
                    bag.add(qui, problema, code=codes.CORREDO, prefer_value=True)
                continue
            try:
                generatori.parse_corredo(exprlang.inject(val, sopra), nome, seed=0)
            except generatori.NonRisolvibile:
                pass
            except ValueError as e:
                bag.add(qui, str(e), code=codes.CORREDO, prefer_value=True)
            continue
        if isinstance(val, dict) and exprlang.CYCLE_KEY in val \
                and not exprlang.is_expr_node(val):
            bag.add(qui,
                    f"let: '{nome}' dichiara 'cycle' senza 'list' — 'cycle' e' "
                    "la politica di un corredo (accordo o pattern), non un "
                    "valore a se'.",
                    code=codes.CORREDO, prefer_value=True)
            continue
        if voce:
            continue
        # Famiglia 1 in posizione di Famiglia 2: in un ``let:`` la posizione
        # non disambigua i due ruoli di una lista, quindi va marcato.
        if _is_generator_node(val) and not exprlang.is_expr_node(val):
            bag.add(qui, _migrazione_linear_env(val), code=codes.LINEAR_ENV_MIGRAZIONE,
                    prefer_value=True)


def _migrazione_linear_env(spec: Dict[str, Any]) -> str:
    """L'errore per un generatore nudo in posizione di Famiglia 2."""
    marker = next(k for k in spec if k in _Y_GENERATOR_KEYS)
    if marker == "values":
        rimedio = "'{values: [...]}' -> '{linear_env: [...]}'"
    elif marker == "ramp":
        rimedio = "'{ramp: {...}}' -> '{linear_env: {ramp: {...}}}'"
    else:
        rimedio = ("'{n: .., base: .., range: ..}' -> "
                   "'{linear_env: {n: .., base: .., range: ..}}'")
    return (f"'{marker}:' qui si legge **per tempo** — i valori diventano i "
            "breakpoint di un envelope su tempi equispaziati, non una serie "
            f"letta per indice. Marca il ruolo con 'linear_env:'. {rimedio}.")


def _check_corredi_mossi(bag: Bag, doc: Document) -> None:
    """``versions:`` e ``percorso:`` muovono il **valore**, mai il tipo.

    Uno stato che sostituisce un corredo deve fornire un corredo, e della
    stessa politica di ``cycle``: altrimenti la validita' dello studio
    cambierebbe da una versione all'altra, e un fuori range comparirebbe solo
    in alcune combinazioni del prodotto cartesiano.

    Contano i corredi di documento e quelli di gruppo, per nome: fra due gruppi
    che ne dichiarano uno omonimo vince l'ultimo
    (``document_let._declared_corredi``).
    """
    dichiarati: Dict[Any, Any] = {}
    for kp in [("let",)] + [("streams", s, "let") for s, _c in _streams_items(doc)]:
        blocco = doc.get(kp)
        for nome, val in blocco.items() if isinstance(blocco, dict) else ():
            if manopole.scrive_for_each(doc.data, ".".join(
                    map(str, kp + (nome, exprlang.CYCLE_KEY)))):
                dichiarati.pop(nome, None)      # tipo e politica: non si sa
            elif exprlang.is_corredo(val):
                dichiarati[nome] = val
    if not dichiarati:
        return
    _walk_versions(bag, doc.get(("versions",)), dichiarati, ("versions",))
    percorso = doc.get(("percorso",))
    if isinstance(percorso, dict):
        for nome in percorso:
            if nome in dichiarati and nome not in VERSIONS_RESERVED:
                bag.add(("percorso", nome),
                        f"percorso: '{nome}' e' dichiarato come corredo nel "
                        "'let:' — una traiettoria e' una legge sul tempo, non "
                        "una lista, e il tipo lo fissa la dichiarazione.",
                        code=codes.CORREDO_MOSSO, prefer_value=True)


def _walk_versions(bag: Bag, nodo: Any, dichiarati: Dict[str, Any],
                   kp: KeyPath) -> None:
    if not isinstance(nodo, dict):
        return
    for nome, val in nodo.items():
        if len(kp) == 1 and nome in VERSIONS_RESERVED:
            continue
        qui = kp + (nome,)
        if nome in dichiarati:
            if not manopole.scrive_for_each(bag.doc.data, ".".join(
                    map(str, qui + (exprlang.CYCLE_KEY,)))):
                _check_sostituzione(bag, nome, dichiarati[nome], val, qui)
            continue
        _walk_versions(bag, val, dichiarati, qui)


def _check_sostituzione(bag: Bag, nome: str, dichiarato: Any, mosso: Any,
                        kp: KeyPath) -> None:
    if not exprlang.is_corredo(mosso):
        bag.add(kp,
                f"versions: '{nome}' e' dichiarato come corredo nel 'let:', ma "
                f"questo stato lo sostituisce con {mosso!r} — 'versions:' muove "
                "il valore di una manopola, mai il suo tipo.",
                code=codes.CORREDO_MOSSO, prefer_value=True)
        return
    if exprlang.is_cyclic(mosso) != exprlang.is_cyclic(dichiarato):
        atteso = ("un pattern (cycle: true)" if exprlang.is_cyclic(dichiarato)
                  else "un accordo")
        bag.add(kp,
                f"versions: '{nome}' e' dichiarato come {atteso} nel 'let:', "
                "ma questo stato ne cambia la politica di 'cycle' — la "
                "dichiarazione fissa il tipo, 'versions:' muove solo il valore.",
                code=codes.CORREDO_MOSSO, prefer_value=True)


def _check_corredi_consumo(bag: Bag, doc: Document) -> None:
    """Il corredo sotto-consumato: **warning**, non errore.

    Legittimo — si sta ascoltando un sottoinsieme dell'accordo — ma anche il
    sintomo piu' comune di un refuso. Il rilievo e' per corredo, non per
    gruppo, e riguarda solo i corredi che quel gruppo legge **per voce**: uno
    letto col solo indice costante (``ratio[0]``, la fondamentale) non e'
    sotto-consumato da nessun ``n``.

    Gli indici davvero letti si **calcolano**, valutando l'espressione
    dell'indice per ogni voce: dire «gli elementi da indice n» vale solo per
    l'indice identita', e con ``ratio[i + 2]`` sarebbe esattamente rovesciato.
    """
    for nome, cfg in _streams_items(doc):
        spread = cfg.get("spread")
        if not isinstance(spread, dict):
            continue
        spath: KeyPath = ("streams", nome, "spread")
        scope = manopole.di_gruppo(doc, nome)
        gruppo = cfg["let"] if isinstance(cfg.get("let"), dict) else {}
        documento = doc.get(("let",))
        dichiarati = {**(documento if isinstance(documento, dict) else {}),
                      **gruppo}
        visibili = {k: scope.valori[k] for k, v in dichiarati.items()
                    if exprlang.is_corredo(v) and k not in scope.finte}
        if not visibili or not _n_noto(doc, spath, spread.get("n"), scope):
            continue
        n = _check_spread_n(Bag(doc), spath, exprlang.inject(
            spread.get("n"), scope.valori), scope)
        if n is None:
            continue
        for var, corredo in visibili.items():
            elems = exprlang.corredo_values(corredo)
            if not isinstance(elems, list) or len(elems) <= n:
                continue
            fonti = _indici_di(spread, var)
            if not any(_dipende_da_i(s) for s in fonti):
                continue
            kp = (("streams", nome, "let", var) if var in gruppo
                  else ("let", var))
            inutilizzati = _inutilizzati(fonti, corredo, n, scope)
            if inutilizzati is None:
                coda = "il corredo non e' consumato tutto."
            else:
                coda = ("gli elementi agli indici %s non sono usati."
                        % ", ".join(str(k) for k in inutilizzati))
            bag.add(kp,
                    f"il corredo '{var}' del gruppo '{nome}' ha {len(elems)} "
                    f"elementi, ma lo spread genera {n} voci: {coda}",
                    types.DiagnosticSeverity.Warning,
                    code=codes.CORREDO_SOTTO_CONSUMATO, prefer_value=True)


def _indici_di(spread: Dict[str, Any], var: str) -> List[str]:
    """I testi degli indici con cui lo spread legge ``var``."""
    import ast as _ast

    out: List[str] = []
    for testo in exprlang.expr_texts(spread):
        try:
            tree = _ast.parse(testo, mode="eval")
        except SyntaxError:
            continue
        for node in _ast.walk(tree):
            if (isinstance(node, _ast.Subscript)
                    and isinstance(node.value, _ast.Name)
                    and node.value.id == var):
                out.append(_ast.unparse(node.slice))
    return out


def _dipende_da_i(sorgente: str) -> bool:
    import ast as _ast

    try:
        tree = _ast.parse(sorgente, mode="eval")
    except SyntaxError:
        return False
    return any(isinstance(x, _ast.Name) and x.id == "i" for x in _ast.walk(tree))


def _inutilizzati(fonti: List[str], corredo: Dict[str, Any], n: int,
                  scope: Manopole) -> Optional[List[int]]:
    """Gli indici che le ``n`` voci non toccano, o ``None`` se non e' decidibile.

    Meglio tacere su *quali* elementi che affermare il falso.
    """
    elems = exprlang.corredo_values(corredo)
    size = len(elems)
    if not scope.note({x for s in fonti for x in exprlang.names_in(s)}):
        return None
    letti: set = set()
    for voce in range(n):
        for sorgente in fonti:
            try:
                idx = exprlang.eval_expr(
                    sorgente, {**scope.valori, "i": voce, "n": n})
            except ValueError:
                return None
            if not _is_number(idx) or float(idx) != int(idx):
                return None
            idx = int(idx)
            pos = (idx % size if exprlang.is_cyclic(corredo)
                   else idx + size if idx < 0 else idx)
            if not 0 <= pos < size:
                return None
            letti.add(pos)
    return sorted(set(range(size)) - letti)


# I posti in cui una lista si legge **per indice** (Famiglia 1): la posizione k
# e' l'elemento k. Li' il wrapper di ruolo della Famiglia 2 non ha senso, e il
# runtime lo rifiuta esplicitamente.
def _check_linear_env_ruolo(bag: Bag, doc: Document) -> None:
    """``linear_env:`` in posizione di Famiglia 1: il ruolo sbagliato.

    Simmetrico a ``_migrazione_linear_env``. Senza questa guardia il wrapper
    verrebbe letto come il nome di una manopola o come un generatore ignoto, e
    l'errore uscirebbe piu' avanti e altrove.
    """
    def segnala(kp: KeyPath, dove: str) -> None:
        bag.add(kp,
                f"'linear_env:' marca una forma nel tempo (i valori diventano "
                f"i breakpoint di un envelope), ma {dove} la lista si legge "
                "**per indice** — la posizione k e' l'elemento k. Dichiara il "
                "generatore direttamente: 'values', 'ramp' o una banda.",
                code=codes.LINEAR_ENV_RUOLO, prefer_value=True)

    axes = doc.get(("axes",))
    if isinstance(axes, dict):
        for nome, cfg in axes.items():
            if nome not in AXES_RESERVED and isinstance(cfg, dict) \
                    and exprlang.LINEAR_ENV_KEY in cfg:
                segnala(("axes", nome, exprlang.LINEAR_ENV_KEY),
                        f"sull'asse '{nome}'")

    for nome, cfg in _streams_items(doc):
        spread = cfg.get("spread")
        if not isinstance(spread, dict):
            continue
        for path, strategy in expand_over_items(over_items(spread)).items():
            if isinstance(strategy, dict) and exprlang.LINEAR_ENV_KEY in strategy:
                segnala(("streams", nome, "spread", "over", path),
                        f"in 'spread.over.{path}'")

    versions = doc.get(("versions",))
    if isinstance(versions, dict):
        for asse, cfg in versions.items():
            if asse in VERSIONS_RESERVED:
                continue
            if isinstance(cfg, dict) and exprlang.LINEAR_ENV_KEY in cfg:
                segnala(("versions", asse), f"nell'asse di versions '{asse}'")
                continue
            if not isinstance(cfg, dict):
                continue
            for stato, val in cfg.items():
                if isinstance(val, dict) and exprlang.LINEAR_ENV_KEY in val:
                    segnala(("versions", asse, stato),
                            f"nell'entry '{stato}' dell'asse '{asse}'")
