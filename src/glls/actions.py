"""Code action: i ricalcoli che altrimenti si fanno a mano con la calcolatrice.

- **Conversione unita' della camminata-X** (`stack.<asse>`): hz <-> s <-> bpm
  con ricalcolo di ``base``/``range`` nello spazio di destinazione (il
  passaggio rate<->periodo inverte i bordi della banda).
- **Riscala al cambio di duration**: quando ``base.duration`` cambia, i
  breakpoint a tempi assoluti negli envelope di ``base.*`` vengono riscalati
  del fattore nuovo/vecchio (i normalized si riscalano da soli).
- **Conversione time_mode** absolute <-> normalized con ricalcolo dei tempi.
- **Quick fix** dalle diagnostiche (rename, rimozioni, migrazione rand:/cps:,
  migrazione della ``duration:`` top-level dove ora vive).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import yaml
from lsprotocol import types

from . import engine_info as EI
from .convert import (ConversionError, as_num as _num, convert_band,
                      fmt_num, yaml_flow)
from .model import STACK_RESERVED, StudyModel
from .yamlpos import Document, Entry, KeyPath, Span


def _pos(line: int, col: int) -> types.Position:
    return types.Position(line, col)


def _edit(span: Span, new_text: str) -> types.TextEdit:
    return types.TextEdit(
        range=types.Range(start=_pos(span.start_line, span.start_col),
                          end=_pos(span.end_line, span.end_col)),
        new_text=new_text,
    )


def _insert(line: int, col: int, text: str) -> types.TextEdit:
    return types.TextEdit(
        range=types.Range(start=_pos(line, col), end=_pos(line, col)),
        new_text=text,
    )


def _insert_row(doc: Document, line: int, text: str) -> types.TextEdit:
    """``text`` come riga nuova davanti alla riga ``line``, che puo' essere
    quella dopo l'ultima anche se il documento non finisce con un a capo."""
    rows = doc.text.split("\n")
    if line < len(rows):
        return _insert(line, 0, text + "\n")
    return _insert(len(rows) - 1, len(rows[-1]), "\n" + text)


def _block_end(doc: Document, entry: Entry) -> int:
    """La prima riga dopo quelle che il valore occupa.

    Righe vuote e commenti che seguono restano fuori: stanno davanti alla
    chiave dopo, e di solito parlano di lei."""
    s = doc.written_span(entry)
    if s.end_col == 0 and s.end_line > s.start_line:
        return s.end_line      # scalare a blocco: l'a capo finale e' suo
    return s.end_line + 1


def _first_key(doc: Document, path: KeyPath,
               text: str) -> Optional[types.TextEdit]:
    """``text`` (``chiave: valore``) come prima chiave del mapping ``path``.

    Segue lo stile in cui il blocco e' scritto: una riga alla colonna delle sue
    chiavi, o un posto fra le graffe. None dove non si puo' scrivere: sotto un
    alias (il testo e' dell'ancora), dopo un ``null`` esplicito, su cio' che
    non e' un mapping."""
    entry = doc.entry(path)
    if entry is None or doc.through_alias(path):
        return None
    if entry.kind == "mapping":
        first = min((e.key_span for e in doc.iter_entries()
                     if e.path[:-1] == path and e.key_span is not None),
                    key=lambda s: (s.start_line, s.start_col), default=None)
        if not entry.flow:
            return first and _insert(first.start_line, 0,
                                     " " * first.start_col + text + "\n")
        if first is not None:
            return _insert(first.start_line, first.start_col, text + ", ")
        s = entry.value_span
        opening = next(to for kind, at, to in doc.tokens()
                       if kind is yaml.FlowMappingStartToken
                       and at >= (s.start_line, s.start_col))
        return _insert(*opening, text)
    if (entry.kind == "scalar" and entry.scalar_raw == ""
            and doc.get(path) is None and entry.key_span is not None
            and not doc.in_flow(path)):
        ks = entry.key_span     # ``base:`` senza niente
        return _insert_row(doc, ks.end_line + 1,
                           " " * (ks.start_col + 2) + text)
    return None


def _flow_item(doc: Document, entry: Entry) -> Span:
    """``chiave: valore`` fra graffe, con la virgola che lo separa."""
    ks, vs = entry.key_span or entry.value_span, doc.written_span(entry)
    start, end = (ks.start_line, ks.start_col), (vs.end_line, vs.end_col)
    before = [m for m in doc.tokens() if m[1] < start]
    after = [m for m in doc.tokens() if m[1] >= end]
    if len(after) > 1 and after[0][0] is yaml.FlowEntryToken:
        end = after[1][1]
    elif before and before[-1][0] is yaml.FlowEntryToken:
        start = before[-1][1]
    return Span(*start, *end)


def _action(title: str, uri: str, edits: List[types.TextEdit],
            kind: types.CodeActionKind,
            diagnostics: Optional[List[types.Diagnostic]] = None
            ) -> types.CodeAction:
    return types.CodeAction(
        title=title, kind=kind,
        edit=types.WorkspaceEdit(changes={uri: edits}),
        diagnostics=diagnostics or None,
    )


def _intersects(span: Span, rng: types.Range) -> bool:
    return not (
        span.end_line < rng.start.line
        or span.start_line > rng.end.line
    )


# ---------------------------------------------------------------------------
# Conversione unita' della camminata-X


def unit_actions(doc: Document, m: StudyModel, uri: str,
                 rng: types.Range) -> List[types.CodeAction]:
    out: List[types.CodeAction] = []
    for name, walk in m.walks.items():
        entry = doc.entry(("stack", name))
        if entry is None:
            continue
        key_span = entry.key_span or entry.value_span
        whole = Span(key_span.start_line, key_span.start_col,
                     entry.value_span.end_line, entry.value_span.end_col)
        if not _intersects(whole, rng):
            continue
        for dst in sorted(EI.X_UNITS):
            if dst == walk.unit:
                continue
            edits = _convert_walk_edits(doc, ("stack", name), walk.cfg,
                                        walk.unit, dst)
            if edits is None:
                continue
            out.append(_action(
                f"gl-ls: converti la camminata '{name}' in unit: {dst} "
                f"(ricalcola base/range da {walk.unit})",
                uri, edits, types.CodeActionKind.RefactorRewrite,
            ))
    return out


def _convert_walk_edits(doc: Document, epath: KeyPath, cfg: Dict[str, Any],
                        src: str, dst: str) -> Optional[List[types.TextEdit]]:
    try:
        new_base, new_range = convert_band(cfg.get("base"), cfg.get("range"),
                                           src, dst)
    except ConversionError:
        return None
    edits: List[types.TextEdit] = []
    base_entry = doc.entry(epath + ("base",))
    if base_entry is None or doc.through_alias(epath):
        return None
    in_flow = doc.in_flow(base_entry.path)
    ks = base_entry.key_span or base_entry.value_span
    indent = " " * ks.start_col
    base_text = yaml_flow(new_base)

    range_entry = doc.entry(epath + ("range",))
    if new_range is not None:
        if range_entry is not None:
            edits.append(_edit(doc.written_span(range_entry), yaml_flow(new_range)))
        elif in_flow:
            base_text += f", range: {yaml_flow(new_range)}"
        else:
            edits.append(_insert_row(doc, _block_end(doc, base_entry),
                                     f"{indent}range: {yaml_flow(new_range)}"))
    edits.append(_edit(doc.written_span(base_entry), base_text))

    unit_entry = doc.entry(epath + ("unit",))
    if unit_entry is not None:
        edits.append(_edit(doc.written_span(unit_entry), dst))
    elif in_flow:
        edits.append(_insert(ks.start_line, ks.start_col, f"unit: {dst}, "))
    else:
        edits.append(_insert(ks.start_line, 0, f"{indent}unit: {dst}\n"))
    return edits


# ---------------------------------------------------------------------------
# Riscala al cambio di duration


def _envelope_time_edits(doc: Document, root: KeyPath, factor: float,
                         stream_time_mode: str,
                         include_normalized: bool = False) -> List[types.TextEdit]:
    """TextEdit che riscalano i tempi X degli envelope sotto ``root``.

    Considera: liste di breakpoint ``[t, v]``/``[t, v, type]``, dict con
    ``points`` (rispettando il ``time_mode`` locale), ``end_time`` dei blocchi
    compatti nelle liste miste. ``include_normalized`` serve alla conversione
    absolute<->normalized (che riscala anche i normalized).
    """
    edits: List[types.TextEdit] = []
    skip_words = ("envelope", "let", "values")
    for entry in doc.iter_entries():
        path = entry.path
        if len(path) <= len(root) or path[:len(root)] != tuple(root):
            continue
        rel = path[len(root):]
        if any(isinstance(p, str) and p in skip_words for p in rel):
            continue
        value = doc.get(path)
        if not isinstance(value, list) or not value:
            continue
        local_mode = stream_time_mode
        parent = doc.get(path[:-1])
        if isinstance(path[-1], str) and path[-1] == "points" and isinstance(parent, dict):
            lm = parent.get("time_mode") or parent.get("time_unit")
            if lm in ("absolute", "normalized"):
                local_mode = lm
        elif isinstance(path[-1], str):
            # envelope in forma lista diretta: vale il time_mode dello stream
            pass
        else:
            continue  # gli elementi interni li gestiamo dal padre
        if local_mode == "normalized" and not include_normalized:
            continue
        edits.extend(_scale_env_list(doc, path, value, factor))
    return edits


def _scale_env_list(doc: Document, path: KeyPath, value: list,
                    factor: float) -> List[types.TextEdit]:
    edits: List[types.TextEdit] = []
    for i, item in enumerate(value):
        if not isinstance(item, list) or not item:
            continue
        # breakpoint [t, v] o [t, v, type]
        if len(item) in (2, 3) and _num(item[0]) is not None and _num(item[1]) is not None:
            t_entry = doc.entry(path + (i, 0))
            if t_entry is not None:
                edits.append(_edit(t_entry.value_span,
                                   fmt_num(_num(item[0]) * factor)))
        # blocco compatto [pattern, end_time, n_reps, ...]
        elif (len(item) >= 3 and isinstance(item[0], list)
              and _num(item[1]) is not None and isinstance(item[2], int)):
            et_entry = doc.entry(path + (i, 1))
            if et_entry is not None:
                edits.append(_edit(et_entry.value_span,
                                   fmt_num(_num(item[1]) * factor)))
    return edits



def duration_actions(doc: Document, m: StudyModel, uri: str, rng: types.Range,
                     pending: Dict[KeyPath, Tuple[float, float]]
                     ) -> List[types.CodeAction]:
    """Riscala i tempi assoluti quando una duration e' cambiata (memoria server).

    La chiave di ``pending`` e' il key-path della durata cambiata, e serve per
    due cose diverse: ancorare l'azione alla riga giusta e — soprattutto —
    decidere **quali** envelope vivono su quella durata. Riscalare tutti i
    blocchi ``base:`` del documento era corretto quando la durata era una
    sola; con la durata per-stream (granstudies #42) sposta i breakpoint di
    stream la cui timeline non e' cambiata affatto."""
    out: List[types.CodeAction] = []
    for dpath, (old, new) in pending.items():
        if old <= 0 or new <= 0 or old == new:
            continue
        entry = doc.entry(dpath)
        if entry is None:
            continue
        span = Span(
            (entry.key_span or entry.value_span).start_line, 0,
            entry.value_span.end_line, entry.value_span.end_col,
        )
        if not _intersects(span, rng):
            continue
        factor = new / old
        edits: List[types.TextEdit] = []
        for base_root in _roots_inheriting(doc, m, dpath):
            edits.extend(_envelope_time_edits(doc, base_root, factor,
                                              _root_time_mode(doc, base_root,
                                                              m.time_mode)))
        if not edits:
            continue
        out.append(_action(
            f"gl-ls: riscala i breakpoint assoluti degli envelope "
            f"({fmt_num(old)}s → {fmt_num(new)}s, ×{fmt_num(round(factor, 6))})",
            uri, edits, types.CodeActionKind.RefactorRewrite,
        ))
    return out


def _root_time_mode(doc: Document, root: KeyPath, default: str) -> str:
    """time_mode effettivo di un blocco base (l'override per-stream vince)."""
    tm = doc.get(root + ("time_mode",))
    return tm if tm in ("absolute", "normalized") else default


def _roots_inheriting(doc: Document, m: StudyModel,
                      changed: KeyPath) -> List[KeyPath]:
    """I blocchi ``base:`` i cui envelope vivono sulla durata cambiata.

    E' la catena di ``StudyModel.duration_for`` letta al contrario: invece di
    «da dove viene la durata di questo stream», «di chi e' la durata che ho in
    mano». Due casi:

    - ``streams.<nome>.duration`` (o la sua ``base.duration``): riguarda quel
      solo stream, e nessun altro;
    - ``base.duration``: e' il **default** di documento, quindi vale per il
      blocco ``base:`` e per gli stream che non ne dichiarano una propria. Uno
      stream con la sua ``duration:`` non eredita niente e va lasciato stare —
      riscalarlo sposterebbe breakpoint su una timeline che non si e' mossa.
    """
    if changed[:1] == ("streams",) and len(changed) >= 2:
        root: KeyPath = ("streams", changed[1], "base")
        return [root] if isinstance(doc.get(root), dict) else []
    roots: List[KeyPath] = []
    if isinstance(doc.get(("base",)), dict):
        roots.append(("base",))
    streams = doc.get(("streams",))
    if isinstance(streams, dict):
        for name, cfg in streams.items():
            si = m.streams.get(name)
            if si is not None and si.declares_duration:
                continue
            if isinstance(cfg, dict) and isinstance(cfg.get("base"), dict):
                roots.append(("streams", name, "base"))
    return roots


# ---------------------------------------------------------------------------
# Conversione time_mode absolute <-> normalized


def time_mode_actions(doc: Document, m: StudyModel, uri: str,
                      rng: types.Range) -> List[types.CodeAction]:
    out: List[types.CodeAction] = []
    base_entry = doc.entry(("base",))
    if base_entry is None or doc.through_alias(("base",)):
        return out
    dur = m.duration_for()
    if not dur or dur <= 0:
        return out
    tm_entry = doc.entry(("base", "time_mode"))
    anchor = tm_entry or doc.entry(("base", "duration"))
    if anchor is None:
        return out
    span = anchor.key_span or anchor.value_span
    if not _intersects(Span(span.start_line, 0, anchor.value_span.end_line,
                            anchor.value_span.end_col), rng):
        return out

    if m.time_mode == "absolute":
        dst, factor = "normalized", 1.0 / dur
    else:
        dst, factor = "absolute", dur
    edits = _envelope_time_edits(doc, ("base",), factor, m.time_mode,
                                 include_normalized=(m.time_mode == "normalized"))
    if tm_entry is not None:
        edits.append(_edit(tm_entry.value_span, dst))
    else:
        edit = _first_key(doc, ("base",), f"time_mode: {dst}")
        if edit is None:
            return out
        edits.append(edit)
    if not edits:
        return out
    out.append(_action(
        f"gl-ls: converti gli envelope di base a time_mode: {dst} "
        f"(ricalcola i tempi su duration {fmt_num(dur)}s)",
        uri, edits, types.CodeActionKind.RefactorRewrite,
    ))
    return out


# ---------------------------------------------------------------------------
# Quick fix dalle diagnostiche


def quickfixes(doc: Document, uri: str,
               diagnostics: List[types.Diagnostic]) -> List[types.CodeAction]:
    out: List[types.CodeAction] = []
    for diag in diagnostics:
        data = diag.data if isinstance(diag.data, dict) else None
        fix = data.get("fix") if data else None
        if not isinstance(fix, dict):
            continue
        kind = fix.get("kind")
        if kind == "rename" and fix.get("new"):
            out.append(_action(f"Rinomina in '{fix['new']}'", uri,
                               [types.TextEdit(range=diag.range, new_text=str(fix["new"]))],
                               types.CodeActionKind.QuickFix, [diag]))
        elif kind == "rename-value" and fix.get("new"):
            out.append(_action(f"Sostituisci con '{fix['new']}'", uri,
                               [types.TextEdit(range=diag.range, new_text=str(fix["new"]))],
                               types.CodeActionKind.QuickFix, [diag]))
        elif kind == "fill-value" and fix.get("new"):
            action = _fill_value_action(doc, uri, tuple(fix.get("path") or ()),
                                        str(fix["new"]), diag)
            if action:
                out.append(action)
        elif kind == "clear-value":
            out.append(_action("Rendi la chiave presente-vuota", uri,
                               [types.TextEdit(range=diag.range, new_text="")],
                               types.CodeActionKind.QuickFix, [diag]))
        elif kind == "remove-key":
            action = _remove_key_action(doc, uri, tuple(fix.get("path") or ()),
                                        diag)
            if action:
                out.append(action)
        elif kind == "orderings-discrete":
            out.extend(_orderings_discrete_actions(doc, uri, fix, diag))
        elif kind == "flatten-wrapper":
            path = tuple(fix.get("path") or ())
            action = _flatten_wrapper_action(doc, uri, path, diag)
            if action:
                out.append(action)
        elif kind == "add-n":
            path = tuple(fix.get("path") or ())
            action = _insert_first_key(doc, uri, path, "n: 8",
                                       "Aggiungi 'n' alla banda", diag)
            if action:
                out.append(action)
        elif kind == "add-baseline":
            path = tuple(fix.get("path") or ())
            action = _insert_first_key(doc, uri, path, "baseline: 0",
                                       "Aggiungi 'baseline'", diag)
            if action:
                out.append(action)
        elif kind == "add-step":
            action = _insert_first_key(doc, uri, tuple(fix.get("path") or ()),
                                       "interpolation: step",
                                       "Aggiungi 'interpolation: step' all'asse",
                                       diag)
            if action:
                out.append(action)
        elif kind == "add-loop-unit":
            path = tuple(fix.get("path") or ())
            # Due azioni, non una: quale sia l'unita' giusta lo sa solo chi ha
            # scritto il numero. ``normalized`` riporta alla lettura di prima
            # di PGE v9, ``seconds`` conferma che i valori erano gia' secondi.
            for unit in EI.LOOP_UNITS:
                if unit == "absolute":
                    continue   # alias storico: non e' una scelta da offrire
                action = _insert_first_key(
                    doc, uri, path, f"loop_unit: {unit}",
                    f"Dichiara 'loop_unit: {unit}' nel blocco pointer", diag)
                if action:
                    out.append(action)
        elif kind == "add-base-duration":
            out.extend(_add_base_duration_actions(doc, uri, diag))
        elif kind == "move-duration":
            out.extend(_move_duration_actions(doc, uri, diag,
                                              bool(fix.get("to_versions"))))
    return out


# ---------------------------------------------------------------------------
# Quick fix della durata (granstudies #42): ogni ``duration`` sta accanto alla
# cosa di cui e' la durata, e il top-level non e' piu' una di quelle cose.


def _duration_text(doc: Document) -> str:
    """Il valore da scrivere: quello del top-level se c'e', altrimenti 30."""
    top = doc.get(("duration",))
    return fmt_num(top) if isinstance(top, (int, float)) and not isinstance(top, bool) else "30"


def _add_base_duration_actions(doc: Document, uri: str,
                               diag: types.Diagnostic) -> List[types.CodeAction]:
    """``duration:`` dentro ``base:`` — il default di durata per ogni stream.

    Con ``base:`` presente, anche vuota, la chiave entra come sua prima figlia;
    senza, si crea il blocco (uno studio senza ``base:`` e' possibile, tutto
    default)."""
    text = _duration_text(doc)
    if doc.entry(("base",)) is not None:
        action = _insert_first_key(doc, uri, ("base",), f"duration: {text}",
                                   "Aggiungi 'duration' a 'base:'", diag)
        return [action] if action is not None else []
    anchor = doc.entry(("study_id",))
    line = (anchor.value_span.end_line + 1) if anchor else 0
    return [_action("Aggiungi 'base:' con 'duration'", uri,
                    [_insert(line, 0, f"base:\n  duration: {text}\n")],
                    types.CodeActionKind.QuickFix, [diag])]


def _move_duration_actions(doc: Document, uri: str, diag: types.Diagnostic,
                           to_versions: bool) -> List[types.CodeAction]:
    """Sposta la ``duration:`` top-level dove ora vive.

    Due destinazioni possibili, e sono cose diverse: ``base.duration`` e' la
    durata di uno stream (default di documento), ``versions.duration`` e' il
    passo della concatenazione. Con ``versions:`` senza passo proprio si
    offrono entrambe — indovinare quale intendeva l'utente non e' compito di un
    quick fix."""
    entry = doc.entry(("duration",))
    if entry is None:
        return []
    start_line = (entry.key_span or entry.value_span).start_line
    end_line = _block_end(doc, entry)
    cut = types.TextEdit(
        range=types.Range(start=_pos(start_line, 0), end=_pos(end_line, 0)),
        new_text="")
    text = _duration_text(doc)
    out: List[types.CodeAction] = []
    for dest, title in (("base", "Spostala in 'base.duration' (durata di stream)"),
                        ("versions",
                         "Spostala in 'versions.duration' (passo delle versioni)")):
        if dest == "versions" and not to_versions:
            continue
        value = doc.get((dest,))
        if isinstance(value, dict) and "duration" in value:
            continue      # verrebbe doppia: quale delle due vale lo sa l'autore
        put = _first_key(doc, (dest,), f"duration: {text}")
        if put is None:
            continue
        if put.range.start == cut.range.start:
            # due modifiche nello stesso punto: ogni client le ordina a suo modo
            edits = [types.TextEdit(range=cut.range, new_text=put.new_text)]
        else:
            edits = [cut, put]
        out.append(_action(title, uri, edits,
                           types.CodeActionKind.QuickFix, [diag]))
    return out


def _remove_key_action(doc: Document, uri: str, path: KeyPath,
                       diag: types.Diagnostic) -> Optional[types.CodeAction]:
    """La chiave e tutto il suo valore: righe intere, o la voce fra le graffe
    se il blocco e' scritto in riga (la riga e' anche delle altre chiavi)."""
    entry = doc.entry(path)
    if entry is None or not path or doc.through_alias(path[:-1]):
        return None
    if doc.in_flow(path):
        cut = _flow_item(doc, entry)
    else:
        start_line = (entry.key_span or entry.value_span).start_line
        cut = Span(start_line, 0, _block_end(doc, entry), 0)
    return _action(f"Rimuovi '{path[-1]}'", uri, [_edit(cut, "")],
                   types.CodeActionKind.QuickFix, [diag])


def _orderings_discrete_actions(doc: Document, uri: str, fix: Dict[str, Any],
                                diag: types.Diagnostic) -> List[types.CodeAction]:
    """I due rimedi degli ``orderings`` sotto ``mode: discrete``.

    Due azioni, non una, come per ``loop_unit``: quale sia giusto lo sa solo
    chi li ha scritti. Togliere gli orderings riporta ``orders`` al default
    ``[1..n]`` (le varianti discrete); ``mode: envelope`` da' loro l'effetto
    che hanno solo li' (le traversate). La rimozione si offre solo sugli
    orderings dello stesso blocco: quelli ereditati dal documento valgono per
    tutti gli stream, e toglierli da qui non e' un rimedio locale."""
    spath = tuple(fix.get("sweep") or ())
    out: List[types.CodeAction] = []
    if fix.get("remove"):
        action = _remove_key_action(doc, uri, spath + ("orderings",), diag)
        if action:
            out.append(action)
    title = "Passa a 'mode: envelope' (gli orderings sono traversate)"
    mode = doc.entry(spath + ("mode",))
    if mode is not None and mode.kind == "scalar":
        out.append(_action(title, uri, [_edit(mode.value_span, "envelope")],
                           types.CodeActionKind.QuickFix, [diag]))
    else:
        action = _insert_first_key(doc, uri, spath, "mode: envelope", title, diag)
        if action:
            out.append(action)
    return out


def _fill_value_action(doc: Document, uri: str, path: KeyPath, new: str,
                       diag: types.Diagnostic) -> Optional[types.CodeAction]:
    """Il valore di una chiave scritta e lasciata vuota.

    Non e' un ``rename-value``: li' la diagnostica sta sulla **chiave** (un
    valore vuoto non ha uno span su cui puntare), e sostituire il testo del
    range rinominerebbe la chiave invece di darle un valore. Si scrive dopo i
    due punti, che e' anche l'unico posto che non disturba un commento a fine
    riga."""
    entry = doc.entry(path)
    if entry is None or entry.key_span is None:
        return None
    ks = entry.key_span
    righe = doc.text.splitlines()
    if ks.start_line >= len(righe):
        return None
    col = righe[ks.start_line].find(":", ks.end_col)
    if col < 0:
        return None
    return _action(f"Scrivi '{path[-1]}: {new}'", uri,
                   [_insert(ks.start_line, col + 1, f" {new}")],
                   types.CodeActionKind.QuickFix, [diag])


def _insert_first_key(doc: Document, uri: str, path: KeyPath, text: str,
                      title: str, diag: types.Diagnostic
                      ) -> Optional[types.CodeAction]:
    """Una chiave in piu', la prima di un blocco (``_first_key``)."""
    edit = _first_key(doc, path, text)
    if edit is None:
        return None
    return _action(title, uri, [edit], types.CodeActionKind.QuickFix, [diag])


def _flatten_wrapper_action(doc: Document, uri: str, path: KeyPath,
                            diag: types.Diagnostic) -> Optional[types.CodeAction]:
    cfg = doc.get(path)
    entry = doc.entry(path)
    if (not isinstance(cfg, dict) or entry is None or entry.key_span is None
            or doc.through_alias(path)):
        return None
    inner: Any = cfg.get("rand", cfg.get("cps"))
    if isinstance(inner, dict) and "cps" in inner:
        inner = inner["cps"]
    if not isinstance(inner, dict):
        return None
    merged = {k: v for k, v in cfg.items() if k not in ("rand", "cps")}
    for k, v in inner.items():
        merged.setdefault(k, v)
    if any(isinstance(v, dict) for v in merged.values()):
        return None  # annidamenti ulteriori: meglio a mano
    if doc.in_flow(path):
        edit = _edit(doc.written_span(entry), yaml_flow(merged))
    else:
        indent = " " * (entry.key_span.start_col + 2)
        edit = _edit(Span(entry.key_span.start_line, entry.key_span.end_col + 1,
                          _block_end(doc, entry), 0),
                     "\n" + "".join(f"{indent}{k}: {yaml_flow(v)}\n"
                                    for k, v in merged.items()))
    return _action("Migra al modello piatto (base/range diretti)", uri, [edit],
                   types.CodeActionKind.QuickFix, [diag])


# ---------------------------------------------------------------------------


def collect(doc: Document, m: StudyModel, uri: str, rng: types.Range,
            diagnostics: List[types.Diagnostic],
            pending_durations: Dict[str, Tuple[float, float]]
            ) -> List[types.CodeAction]:
    out: List[types.CodeAction] = []
    if doc.data is None:
        return out
    out.extend(quickfixes(doc, uri, diagnostics))
    out.extend(unit_actions(doc, m, uri, rng))
    out.extend(duration_actions(doc, m, uri, rng, pending_durations))
    out.extend(time_mode_actions(doc, m, uri, rng))
    return out
