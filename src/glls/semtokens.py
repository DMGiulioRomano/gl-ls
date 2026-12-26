"""Token semantici: la struttura del linguaggio sopra l'highlight YAML.

Classi: sezioni axes/axis/stack (struct, ovunque compaiano) e base radice,
blocchi let (modifier, a ogni livello), sezione streams (namespace),
chiave spread (decorator), altre chiavi radice (keyword), nomi d'asse
(type), nomi di stream (class), chiavi engine (property), marcatori di
generatore/banda (macro), valori enum (enumMember), path puntati
(property), contenuto dei nodi-expr tokenizzato (variable/operator/number).
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from . import engine_info as EI
from . import for_each as FE
from . import schema
from .model import (AXES_RESERVED, STACK_RESERVED, StudyModel, is_bp_group,
                    is_compact_env, split_over_key, split_spread_over_key)
from .yamlpos import Document

TOKEN_TYPES = [
    "keyword",     # 0: sezioni del linguaggio
    "type",        # 1: nomi d'asse
    "class",       # 2: nomi di stream
    "property",    # 3: chiavi engine / path puntati
    "macro",       # 4: marcatori generatore/banda/env
    "enumMember",  # 5: valori enum (finestre, unit, interpolation, ...)
    "variable",    # 6: nomi dentro expr
    "operator",    # 7: operatori dentro expr
    "number",      # 8: numeri dentro expr
    "string",      # 9: espressione expr (fallback)
    "struct",      # 10: sezioni axes/stack/base
    "namespace",   # 11: sezione streams
    "decorator",   # 12: chiave spread
    "modifier",    # 13: chiave let (a ogni livello)
]
_T = {name: i for i, name in enumerate(TOKEN_TYPES)}

_ENUM_VALUES = (
    set(EI.WINDOWS) | set(EI.X_UNITS) | set(EI.INTERPOLATIONS)
    | set(EI.SWEEP_MODES) | set(EI.DISTRIBUTIONS) | set(EI.TIME_MODES)
    | set(EI.CLIP_STRATEGIES) | set(EI.DURATION_UNITS) | set(EI.CHORDS)
    | set(EI.DISTRIBUTION_MODES) | set(EI.RANGE_ANCHORS)
)

_EXPR_TOKEN = re.compile(r"(?P<num>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*)|(?P<op>\*\*|[+\-*/()])")


def _classify_key(path, ctx: str, name: str) -> Optional[int]:
    # un magazzino privato (``_assi:``) non e' una sezione del linguaggio:
    # resta col colore del YAML
    if ctx == "root" and schema.is_private_key(name):
        return None
    # i path di uno stato di ``for_each``, come i path puntati di ``over``. Il
    # nome dell'asse dipende dal valore: lo classifica ``_for_each_axis``
    if ctx == "for_each_state":
        return _T["property"]
    # ``let``, ``axes``/``axis`` e ``stack`` tengono lo stesso colore ovunque
    # compaiano come chiave del linguaggio; dentro ``let:`` e ``streams:`` i
    # nomi sono liberi (una manopola o uno stream di nome ``stack`` resta tale).
    if ctx not in ("let", "streams"):
        if name == "let":
            return _T["modifier"]
        if name in ("axes", "axis", "stack"):
            return _T["struct"]
    if name == "spread":
        return _T["decorator"]
    if ctx == "root":
        if name in ("axes", "stack", "base"):
            return _T["struct"]
        if name == "streams":
            return _T["namespace"]
        return _T["keyword"]
    if ctx == "stream_override" or name == "over":
        return _T["keyword"]
    if ctx == "axes" and name not in AXES_RESERVED:
        return _T["type"]
    if ctx == "stack" and name not in STACK_RESERVED:
        return _T["type"]
    if ctx == "streams":
        return _T["class"]
    if ctx == "over":
        return _T["property"]
    k = schema.key_in(ctx, name)
    if k is not None:
        if k.kind == "macro":
            return _T["macro"]
        if k.kind == "keyword":
            return _T["keyword"]
        return _T["property"]
    return None


def _for_each_axis(doc: Document, path) -> int:
    """Una manopola singola e' un path, un asse a stati un nome d'asse."""
    return _T["type" if FE.axis_form(doc.get(path)) == "states" else "property"]


def _compact_slot(doc: Document, path) -> Optional[int]:
    """Token dei posizionali di una forma compatta ``[pattern, end_time,
    n_reps, interp?, time_dist?, wrap?]``.

    Non sono breakpoint — leggerli come tali (numeri del pattern) confonde la
    colorazione: ``end_time``/``n_reps`` prendono ``number``, i tre opzionali
    (``interp``, ``time_dist``, ``wrap``) ``enumMember``, perche' pescano da un
    insieme chiuso di valori. Il pattern in posizione 0 resta com'e'."""
    if not path or not isinstance(path[-1], int) or path[-1] == 0:
        return None
    if not is_compact_env(doc.get(path[:-1])):
        return None
    return _T["number"] if path[-1] in (1, 2) else _T["enumMember"]


def _bp_group_slot(doc: Document, path) -> Optional[int]:
    """Token dell'``interp`` di un BP group ``[points, interp]`` (PGE #64).

    Pesca da un insieme chiuso come i posizionali della forma compatta, quindi
    prende ``enumMember``; il run di punti in posizione 0 resta com'e'."""
    if not path or not isinstance(path[-1], int) or path[-1] != 1:
        return None
    if not is_bp_group(doc.get(path[:-1])):
        return None
    return _T["enumMember"]


def tokens(doc: Document, m: StudyModel) -> List[int]:
    raw: List[Tuple[int, int, int, int]] = []  # line, col, length, type
    lines = doc.text.splitlines()

    for entry in doc.iter_entries():
        path = entry.path
        if not path:
            continue
        # chiavi
        if entry.key_span is not None and isinstance(path[-1], str):
            ctx = schema.context_for_path(path[:-1], frozenset(m.axes))
            key = path[-1]
            ks = entry.key_span
            # dotted ``over.<path>`` al primo livello di spread: 'over' come
            # keyword, il resto come una chiave del contesto over
            offset, okey = 0, key
            if ctx == "spread":
                rest = split_spread_over_key(key)
                if rest is not None and ks.start_line == ks.end_line:
                    raw.append((ks.start_line, ks.start_col, len("over"),
                                _T["keyword"]))
                    offset, okey = len("over."), rest
            split = (split_over_key(okey, doc.get(path))
                     if ctx == "over" or offset else None)
            if offset and split is None and ks.start_line == ks.end_line:
                raw.append((ks.start_line, ks.start_col + offset, len(okey),
                            _T["property"]))
            elif split is not None and ks.start_line == ks.end_line:
                # chiave puntata splittata: path come property, marcatore come
                # macro (il '.' di separazione resta senza token)
                head, marker = split
                raw.append((ks.start_line, ks.start_col + offset, len(head),
                            _T["property"]))
                raw.append((ks.start_line, ks.start_col + offset + len(head) + 1,
                            len(marker),
                            _T["modifier"] if marker == "let" else _T["macro"]))
            else:
                tok = (_for_each_axis(doc, path) if ctx == "for_each"
                       else _classify_key(path, ctx, key))
                if tok is not None and ks.start_line == ks.end_line:
                    raw.append((ks.start_line, ks.start_col,
                                ks.end_col - ks.start_col, tok))
        # valori scalari
        if entry.kind == "scalar" and entry.scalar_raw:
            value = entry.scalar_raw
            vs = entry.value_span
            if vs.start_line != vs.end_line:
                continue
            parent_key = path[-1] if isinstance(path[-1], str) else (
                path[-2] if len(path) >= 2 and isinstance(path[-2], str) else None
            )
            slot = _compact_slot(doc, path) or _bp_group_slot(doc, path)
            if parent_key == "expr" or _engine_expression(doc, path):
                raw.extend(_expr_tokens(lines, vs.start_line, vs.start_col,
                                        vs.end_col))
            elif slot is not None:
                raw.append((vs.start_line, vs.start_col,
                            vs.end_col - vs.start_col, slot))
            elif value in _ENUM_VALUES and isinstance(path[-1], str):
                raw.append((vs.start_line, vs.start_col,
                            vs.end_col - vs.start_col, _T["enumMember"]))
            elif isinstance(path[-1], int) and value in set(m.axes):
                # item di orderings
                raw.append((vs.start_line, vs.start_col,
                            vs.end_col - vs.start_col, _T["type"]))

    raw.sort(key=lambda t: (t[0], t[1]))
    data: List[int] = []
    prev_line, prev_col = 0, 0
    for line, col, length, tok in raw:
        if length <= 0:
            continue
        d_line = line - prev_line
        d_col = col - prev_col if d_line == 0 else col
        data.extend([d_line, d_col, length, tok, 0])
        prev_line, prev_col = line, col
    return data


def _engine_expression(doc: Document, path) -> bool:
    """Un'espressione del motore (PGE #307): stringa fra parentesi in un campo
    engine in cui vale, o l'equazione ``x``/``y`` di una mappa ``custom``.
    Stessi token di un nodo-expr, ma riconosciuta dal posto, non dalla
    chiave ``expr``."""
    from . import engine_expr as EX
    value = doc.get(path)
    if not isinstance(value, str) or not all(isinstance(p, str) for p in path):
        return False
    if len(path) >= 2 and path[0] == "base":
        rest = path[1:]
    elif len(path) >= 4 and path[0] == "streams" and path[2] == "base":
        rest = path[3:]
    else:
        return False
    if len(rest) == 3 and rest[0] == "maps" and rest[2] in ("x", "y"):
        return True
    return (".".join(rest) in EX.EXPRESSION_FIELDS
            and EX.outer_parenthesized(value))


def _expr_tokens(lines: List[str], line: int, start: int, end: int):
    if line >= len(lines):
        return
    text = lines[line][start:end]
    for mo in _EXPR_TOKEN.finditer(text):
        if mo.group("num"):
            tok = _T["number"]
        elif mo.group("name"):
            tok = _T["variable"]
        else:
            tok = _T["operator"]
        yield (line, start + mo.start(), mo.end() - mo.start(), tok)
