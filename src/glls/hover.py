"""Hover: documentazione della chiave + arricchimenti dinamici.

Oltre alla doc dello schema, l'hover porta il sapere del dominio dove serve:
bounds engine sul valore, zona percettiva della density, conversioni
hz/s/bpm sui valori della camminata-X, tempi normalizzati resi in secondi,
riepilogo di un asse (generatore, n, camminata, unit risolta).
"""
from __future__ import annotations

from typing import Any, List, Optional

from lsprotocol import types

from . import engine_expr as EX
from . import engine_info as EI
from . import for_each as FE
from . import espressioni, exprlang, positions, schema
from .convert import as_num as _num, fmt_num
from .merged import axis_slot
from .model import (AXES_RESERVED, STACK_RESERVED, StudyModel, bp_group_summary,
                    compact_summary, in_spread_let, is_bp_group,
                    is_compact_env, split_over_key, split_spread_over_key)
from .yamlpos import Document, KeyPath


def _md(value: str, rng: Optional[types.Range] = None) -> types.Hover:
    return types.Hover(
        contents=types.MarkupContent(kind=types.MarkupKind.Markdown, value=value),
        range=rng,
    )



def _bounds_line(dotted: str, loop_unit: Optional[str] = None,
                 range_unit: Optional[str] = None) -> str:
    """La riga bounds/default di un path engine.

    Passa da ``engine_info`` per la formattazione: un parametro puo' non avere
    bounds numerici affatto (``grain.envelope`` e' un nome di finestra) e un
    default puo' non essere un numero. ``loop_unit`` e ``range_unit`` sono
    quelle in vigore dove il valore vive: l'unita' di una posizione nel sample
    dipende dalla prima, unita' e bounds di una banda relativa dalla seconda
    (``grain.duration_range_unit``, PGE #267)."""
    info = EI.info_for(dotted, loop_unit, range_unit)
    if not info:
        return ""
    return (f"\n\n`{dotted}` — **{EI.bounds_phrase(info)}** · "
            f"default {EI.fmt_default(info)}")


def _axis_summary(m: StudyModel, name: str) -> str:
    ax = m.axes.get(name)
    if ax is None:
        return ""
    origin = "" if ax.explicit_path else " *(path derivato dalla chiave)*"
    parts: List[str] = [f"**Asse `{name}`** → `{ax.path or '?'}`{origin}"]
    gen = {"values": "lista esplicita", "ramp": "rampa",
           "band": "banda [base, base+range]"}.get(ax.generator or "", "nessun generatore")
    n = f"n={ax.n}" if ax.n else ("n dalla camminata-X" if ax.defers_n else "n=?")
    parts.append(f"Y: {gen} · {n} · interpolation `{ax.interpolation}`")
    walk = m.walk_for(name)
    if walk is not None:
        parts.append(f"X: camminata in `{walk.unit}` (la X possiede n)")
    else:
        parts.append("X: linear (tempi equispaziati, la Y possiede n)")
    dom = EI.enumerated_domain(ax.path)
    if dom is not None:
        parts.append(f"Dominio: {dom.cosa}, "
                     + " ".join(f"`{v}`" for v in dom.values)
                     + f". Si enumera con `values` e vuole `interpolation: step` "
                       f"({dom.perche_step}).")
    if dom is not None and dom.kind == "categorical":
        parts.append("Un nome non si muove nel tempo: sweep solo in "
                     "`mode: discrete`, e in `stack` un nome per stream.")
    if ax.path:
        parts.append(_bounds_line(ax.path, m.loop_unit_for(),
                                  m.range_unit_for()).strip())
    return "\n\n".join(p for p in parts if p)


def _unit_conversions(v: float, unit: str) -> str:
    outs = []
    for dst in ("hz", "s", "bpm"):
        if dst == unit:
            continue
        try:
            outs.append(f"{fmt_num(EI.unit_convert_value(v, unit, dst))} {dst}")
        except ZeroDivisionError:
            continue
    return f"**{fmt_num(v)} {unit}** ≈ " + " ≈ ".join(outs)


def hover(doc: Document, m: StudyModel, line: int, character: int,
          file_dir: Optional[str] = None) -> Optional[types.Hover]:
    """``file_dir`` e' la cartella dello study.yml: serve a trovare il sample,
    la cui durata traduce in secondi le posizioni normalizzate."""
    path, where = doc.path_at(line, character)
    if not path:
        return None
    entry = doc.entry(path)
    rng = None
    if entry is not None:
        span = entry.key_span if where == "key" and entry.key_span else entry.value_span
        rng = types.Range(
            start=types.Position(span.start_line, span.start_col),
            end=types.Position(span.end_line, span.end_col),
        )

    if where == "key":
        return _hover_key(doc, m, path, rng)
    if str(path[-1]).split(".")[-1] == "expr":
        corredo = _hover_corredo_letto(doc, path, line, character)
        if corredo is not None:
            return corredo
    return _hover_value(doc, m, path, rng, file_dir)


def _hover_over_key(doc: Document, path: KeyPath, dotted: str,
                    rng: Optional[types.Range],
                    intro: str = "",
                    loop_unit: Optional[str] = None,
                    range_unit: Optional[str] = None) -> Optional[types.Hover]:
    """Hover di una entry di ``over``: chiave del contesto annidato oppure
    resto di una dotted ``over.<path>`` al primo livello di ``spread:``."""
    split = split_over_key(dotted, doc.get(path))
    if split is not None:
        head, marker = split
        mk = schema.key_in("spread_strategy", marker)
        text = (f"{intro}path `{head}` + strategy `{marker}` "
                f"(equivale a `{head}:` con `{marker}:` annidato).")
        if not intro:
            text = "Chiave puntata: " + text
        if mk is not None:
            text += f"\n\n**`{marker}`** — {mk.doc}"
        info = EI.PARAMS.get(head[5:]) if head.startswith("base.") else None
        return _md(text + (_bounds_line(head[5:], loop_unit, range_unit)
                           if info else ""), rng)
    info = EI.PARAMS.get(dotted[5:]) if dotted.startswith("base.") else None
    base = (f"{intro}i valori della strategy finiscono in `{dotted}` di ogni "
            "stream generato." if intro else
            f"Path puntato nel documento: i valori della strategy finiscono "
            f"in `{dotted}` di ogni stream generato.")
    return _md(base + (_bounds_line(dotted[5:], loop_unit, range_unit)
                       if info else ""), rng)


def _hover_key(doc: Document, m: StudyModel, path: KeyPath,
               rng: Optional[types.Range]) -> Optional[types.Hover]:
    name = path[-1]
    parent = path[:-1]
    ctx = schema.context_for_path(parent, frozenset(m.axes))

    if ctx == "root" and schema.is_private_key(name):
        return _md(f"**`{name}`** — {schema.PRIVATE_DOC}", rng)
    if ctx == "for_each":
        return _hover_for_each_axis(doc, m, path, rng)
    if ctx == "for_each_state":
        dotted = str(name)[len("base."):] if str(name).startswith("base.") else ""
        return _md(f"Path puntato nel documento: lo stato `{path[2]}` assegna qui "
                   f"il valore di `{name}`."
                   + _bounds_line(dotted, positions.Resolver(doc, m, None)
                                  .loop_unit(path), m.range_unit_for()), rng)

    # il nome di una mappa: il suo tipo, detto dal catalogo
    if ctx == "maps":
        spec = doc.get(path)
        tipo = spec.get("type") if isinstance(spec, dict) else None
        text = (EI.map_kind_doc(tipo) if isinstance(tipo, str) else None)
        return _md(f"**mappa `{name}`** — si legge in un'espressione del "
                   f"motore come `{name}`"
                   + (f" (e `{name}.y`)" if tipo == "henon" or (
                       tipo == EI.MAP_TYPE_CUSTOM and isinstance(spec, dict)
                       and spec.get("y") is not None) else "")
                   + ".\n\n" + (text or schema.MAPS_DOC), rng)

    # nomi dinamici: assi e stream
    if ctx == "axes" and name not in AXES_RESERVED:
        return _md(_axis_summary(m, str(name)), rng)
    if ctx == "stack" and name not in STACK_RESERVED:
        summary = _axis_summary(m, str(name))
        walk = m.walk_for(str(name))
        extra = ""
        if walk is not None:
            extra = (f"\n\nCamminata-X: unit **{walk.unit}** — "
                     + EI.X_UNITS.get(walk.unit, ""))
        return _md((summary or f"Camminata-X per l'asse `{name}`.") + extra, rng)
    if ctx == "streams":
        si = m.streams.get(str(name))
        if si and si.is_spread:
            n = si.spread_n or "?"
            return _md(f"**Entry-spread `{name}`**: genera **{n}** stream "
                       f"(`{name}_1` … `{name}_{n}`), ascolto verticale "
                       "(sweep spento salvo blocco `sweep:` esplicito).", rng)
        return _md(f"Stream `{name}`: override parziale del documento "
                   "(deep-merge; le liste rimpiazzano).", rng)
    if ctx == "spread":
        rest = split_spread_over_key(name)
        if rest is not None:
            return _hover_over_key(doc, path, rest, rng,
                                   intro="Forma dotted di `over`: ",
                                   loop_unit=m.loop_unit_for(_stream_of(path)),
                                   range_unit=m.range_unit_for(_stream_of(path)))
    if ctx == "over":
        return _hover_over_key(doc, path, str(name), rng,
                               loop_unit=m.loop_unit_for(_stream_of(path)),
                               range_unit=m.range_unit_for(_stream_of(path)))
    if ctx == "let":
        # manopole a nomi liberi: l'unico sapere da dare e' la forma del valore
        # (la compatta e' posizionale, si legge male a occhio)
        return _hover_knob(doc, path, str(name), rng)

    k = schema.key_in(ctx, str(name))
    if k is None:
        return None
    text = f"**`{name}`** — {k.doc}"
    # arricchimenti
    if ctx in ("engine_stream", "grain", "pointer", "pitch", "voices"):
        dotted = _dotted_engine_path(path)
        if dotted:
            stream = _stream_of(path)
            text += _bounds_line(dotted, m.loop_unit_for(stream),
                                 m.range_unit_for(stream))
    if str(name) == "unit" and ctx == "walk" and len(path) >= 2:
        walk = m.walk_for(str(path[-2]))
        if walk:
            text += f"\n\nUnit risolta per quest'asse: **{walk.unit}**"
    if str(name) == "duration" and ctx in ("engine_stream", "stream_override"):
        text += ("\n\nCode action disponibile dopo una modifica: *riscala i "
                 "breakpoint assoluti degli envelope al nuovo valore*.")
    if str(name) == "duration" and ctx == "root":
        # dire dove la durata si risolve *in questo documento* rende concreto
        # il rimedio: spesso la chiave giusta c'e' gia' e il top-level e' un
        # residuo da cancellare
        if m.has_base_duration:
            text += (f"\n\nQui `base.duration` c'e' gia' "
                     f"({fmt_num(m.base_duration)} s): la durata degli stream e' "
                     "quella, questa riga e' un residuo.")
        elif m.replica_duration_source is not None:
            text += (f"\n\nQui c'e' `{m.replica_duration_source}`: la durata di "
                     "replica viene iniettata come `base.duration` e fa da "
                     "default per gli stream.")
    # la forma compatta a cicli non e' un fatto del ``let:``: vale in ogni Env
    # che passa da ``expand_params`` (base/range di banda e camminata, drift.step),
    # e li' la legenda dei posizionali serve quanto sopra una manopola
    compact = compact_summary(doc.get(path))
    if compact is not None:
        text += (f"\n\nValore in **forma compatta a cicli** — {compact}.\n\n"
                 + schema.COMPACT_ENV_DOC)
    # il BP group e' l'altra forma posizionale dell'engine: stessa esigenza
    # (la legenda), e in piu' la sorpresa dei tempi assoluti
    group = bp_group_summary(doc.get(path))
    if group is not None:
        text += (f"\n\nValore in **BP group** — {group}.\n\n"
                 + schema.BP_GROUP_DOC)
    return _md(text, rng)


def _hover_for_each_axis(doc: Document, m: StudyModel, path: KeyPath,
                         rng: Optional[types.Range]) -> types.Hover:
    """Hover di un asse esterno di ``for_each:``, secondo la sua forma."""
    key, cfg = str(path[-1]), doc.get(path)
    coda = ("\n\nOgni combinazione e' un render intero in "
            "`generated/<study_id>/<label>/`, con le etichette degli assi unite "
            "da `__`; `COMBO=<segmenti>` ne seleziona una fetta.")
    if FE.axis_form(cfg) == "states":
        labels = ", ".join(f"`{FE.slug(key)}={FE.slug(str(s))}`" for s in cfg)
        return _md(f"**Asse esterno a stati nominati** — {schema.FOR_EACH_STATES_DOC}"
                   f"\n\nEtichette: {labels}.{coda}", rng)
    text = (f"**Asse esterno a manopola singola** — il nome e' un **path nel "
            f"documento**: ogni valore finisce in `{key}`, con etichetta "
            f"`{FE.axis_label(key)}=<valore>`.{coda}")
    dotted = key[len("base."):] if key.startswith("base.") else None
    if dotted in EI.PARAMS:
        text += _bounds_line(dotted, m.loop_unit_for(), m.range_unit_for())
    return _md(text, rng)


def _hover_knob(doc: Document, path: KeyPath, name: str,
                rng: Optional[types.Range]) -> Optional[types.Hover]:
    """Hover sul nome di una manopola di ``let:``. La forma compatta a cicli
    (solo documento e gruppo: in ``spread.let`` il runtime non la risolve) porta
    il riassunto dell'espansione piu' la legenda dei posizionali; un corredo,
    gli elementi risolti."""
    value = doc.get(path)
    if exprlang.is_corredo(value):
        v = espressioni.dichiarato(doc, path)
        return _md(espressioni.scheda_corredo(v), rng) if v else None
    if not is_compact_env(value) or in_spread_let(path):
        return None
    return _md(f"**Manopola `{name}`** — {compact_summary(value)}\n\n"
               + schema.COMPACT_ENV_DOC, rng)


def _hover_corredo_letto(doc: Document, path: KeyPath, line: int,
                         character: int) -> Optional[types.Hover]:
    """Hover sul nome di un corredo dentro la stringa di un ``expr:``."""
    righe = doc.text.split("\n")
    for m in espressioni.NOME_RE.finditer(righe[line] if line < len(righe) else ""):
        if m.start() <= character < m.end():
            v = espressioni.nomi_visti(doc, path).get(m.group())
            if v is None or not v.corredo or v.livello == espressioni.VOCE:
                return None
            return _md(espressioni.scheda_corredo(v), types.Range(
                start=types.Position(line, m.start()),
                end=types.Position(line, m.end())))
    return None


def _dotted_engine_path(path: KeyPath) -> Optional[str]:
    """Path engine dotted da un key-path sotto base (o streams.*.base)."""
    parts = list(path)
    while parts and parts[0] in ("streams",):
        parts = parts[2:]
    if not parts or parts[0] != "base":
        return None
    dotted = ".".join(str(p) for p in parts[1:] if isinstance(p, str))
    return dotted if dotted in EI.PARAMS else None


def _engine_block_of(path: KeyPath):
    """``(bpath, resto)`` di un key-path dentro un blocco engine (``base`` o
    ``streams.<nome>.base``), o None."""
    if len(path) >= 2 and path[0] == "base":
        return ("base",), tuple(path[1:])
    if len(path) >= 4 and path[0] == "streams" and path[2] == "base":
        return tuple(path[:3]), tuple(path[3:])
    return None


def _hover_engine_string(doc: Document, bpath: KeyPath, rest: KeyPath,
                         value: str) -> Optional[str]:
    from .diagnostics import _map_variables, _merged_engine_block
    if not all(isinstance(p, str) for p in rest):
        return None
    dotted = ".".join(rest)
    merged = _merged_engine_block(doc, bpath)
    maps = merged.get("maps") if isinstance(merged.get("maps"), dict) else {}
    if len(rest) == 3 and rest[0] == "maps":
        if rest[2] == "type":
            return EI.map_kind_doc(value)
        if rest[2] in ("x", "y"):
            return (f"**equazione di `{rest[1]}`** — `{rest[2]}[n+1] = "
                    f"{value.strip()}`, nel linguaggio delle espressioni del "
                    "motore, sulle variabili `x`, `y`, `r` dello stato della "
                    "mappa. Le due equazioni usano la coppia di prima.")
        return None
    if not EX.outer_parenthesized(value):
        return None
    if dotted not in EX.EXPRESSION_FIELDS:
        return None
    c = EX.compile_expression(value, _map_variables(merged))
    # Costante per due strade: la valuta il caricamento, o la compila
    # l'interprete senza trovarci variabili (``(sqrt(2))``), e da PGE #319 il
    # motore ne fa un numero prima dei grani.
    if EX.load_time_constant(value) or (c.ok and not c.names):
        return (f"**costante** — `{value.strip()}` non legge nessuna mappa ne' "
                "`t`: il motore la calcola una volta, al caricamento, e la "
                "controlla come un numero scritto a mano.")
    lines = [f"**espressione del motore** su `{dotted}`, valutata **a ogni "
             "grano** (non e' un nodo-expr dello studio: attraversa lo studio "
             "intatta)."]
    if c.ok:
        for name in c.names:
            base_name, _, var = name.partition(".")
            if name == EX.TIME_NAME:
                lines.append("- `t`: secondi dall'inizio dello stream")
                continue
            spec = maps.get(base_name)
            tipo = spec.get("type") if isinstance(spec, dict) else None
            kind = EI.MAP_KINDS.get(tipo) if isinstance(tipo, str) else None
            rng_v = (kind.y_range if var == "y" else kind.value_range) if kind else None
            where = (f"in [{rng_v[0]:g}, {rng_v[1]:g}]" if rng_v
                     else "intervallo dato dall'equazione")
            lines.append(f"- `{name}`: mappa `{tipo}`, {where}")
    return "\n".join(lines)


def _bp_group_slot(doc: Document, path: KeyPath) -> Optional[str]:
    """Hover dei posizionali di un BP group: ``interp`` e il run di punti.

    Il gruppo e' posizionale come la forma compatta, e qui la posizione 1 non
    e' un breakpoint ma l'interpolazione della macrozona — leggerla come un
    valore qualsiasi non dice niente."""
    if not path or not isinstance(path[-1], int):
        return None
    group = doc.get(path[:-1])
    if not is_bp_group(group):
        return None
    if path[-1] == 1:
        interp = group[1]
        known = EI.INTERPOLATIONS
        head = (f"**`interp` del BP group** = `{interp}`"
                if interp in known
                else f"**`interp` del BP group** = `{interp}` — non valido "
                     f"({' | '.join(known)})")
        return (head + "\n\nGoverna i **segmenti interni** della macrozona "
                "(n punti = n-1 segmenti): il gap in uscita resta al default "
                "globale, e questo interp non diventa il tipo globale "
                "dell'envelope. Un `type` per-punto lo scavalca sul suo "
                "segmento.\n\n" + schema.BP_GROUP_DOC)
    if path[-1] == 0:
        return (f"**Punti del BP group** — {bp_group_summary(group)}.\n\n"
                + schema.BP_GROUP_DOC)
    return None


def _hover_value(doc: Document, m: StudyModel, path: KeyPath,
                 rng: Optional[types.Range],
                 file_dir: Optional[str] = None) -> Optional[types.Hover]:
    value = doc.get(path)
    parent_key = path[-1] if path and isinstance(path[-1], str) else None
    n = _num(value)

    slot = _bp_group_slot(doc, path)
    if slot is not None:
        return _md(slot, rng)
    group = bp_group_summary(value)
    if group is not None:
        return _md(f"**BP group** — {group}.\n\n" + schema.BP_GROUP_DOC, rng)

    # valori della camminata-X: conversioni di unita'
    walk_axis = _walk_axis_of(path)
    if walk_axis and n is not None and n > 0:
        walk = m.walk_for(walk_axis)
        unit = walk.unit if walk else "hz"
        text = _unit_conversions(n, unit)
        if unit in ("hz", "bpm"):
            text += f"\n\nPasso medio tra breakpoint: ~{fmt_num(EI.unit_convert_value(n, unit, 's'))} s"
        return _md(text, rng)

    # espressioni del motore e tipi di mappa (PGE #307)
    if isinstance(value, str):
        engine = _engine_block_of(path)
        if engine is not None:
            text = _hover_engine_string(doc, engine[0], engine[1], value)
            if text is not None:
                return _md(text, rng)

    # enum documentati
    if isinstance(value, str):
        if value in EI.WINDOWS and (
                parent_key in ("envelope", "from", "to")
                or EI.categorical_domain(axis_slot(m, path)) is not None):
            return _md(f"**{value}** — {EI.WINDOWS[value]}", rng)
        if value in EI.X_UNITS and parent_key == "unit":
            return _md(f"**{value}** — {EI.X_UNITS[value]}", rng)
        if parent_key == "path" and value in EI.PARAMS:
            return _md(f"`{value}` — {EI.PARAMS[value].doc}"
                       f"{_bounds_line(value, m.loop_unit_for(), m.range_unit_for())}",
                       rng)

    # density: zona percettiva
    if n is not None and _is_density_value(m, path):
        return _md(f"**density {fmt_num(n)} g/s** — {EI.density_zone(n)}"
                   + _bounds_line("density"), rng)

    # tempo normalizzato -> secondi
    if n is not None and 0 <= n <= 1 and _is_env_time(doc, path):
        dur = m.duration_for(_stream_of(path))
        if dur:
            return _md(f"t = **{fmt_num(n)}** → {fmt_num(n * dur)} s "
                       f"(su duration {fmt_num(dur)} s)", rng)

    # posizione nel sample sotto ``loop_unit: normalized``: il numero e' una
    # frazione del sample, e l'hover dice quanto vale in secondi
    reading = positions.Resolver(doc, m, file_dir).reading(path)
    if reading is not None:
        return _md(f"**{fmt_num(n)}** × durata di `{reading.sample}` "
                   f"({positions.fmt_seconds(reading.sample_duration)}) "
                   f"≈ **{positions.fmt_seconds(reading.seconds)}**\n\n"
                   "Con `loop_unit: normalized` le posizioni sono frazioni "
                   "della durata del **sample**, non della `duration` dello "
                   "stream.", rng)

    # valore di un parametro engine noto
    dotted = _dotted_engine_path(path[:-1] if isinstance(path[-1], int) else path)
    if dotted and n is not None:
        stream = _stream_of(path)
        text = (f"`{dotted}` = {fmt_num(n)}"
                + _bounds_line(dotted, m.loop_unit_for(stream),
                               m.range_unit_for(stream)))
        if dotted == "density":
            text += f"\n\n{EI.density_zone(n)}"
        return _md(text, rng)
    return None


def _stream_of(path: KeyPath) -> Optional[str]:
    """Nome dello stream se il path vive dentro una entry di ``streams:``.

    La durata e' per-stream (granstudies #42): un tempo normalizzato dentro un
    override si legge sulla durata di QUELLO stream."""
    if len(path) >= 2 and path[0] == "streams" and isinstance(path[1], str):
        return path[1]
    return None


def _walk_axis_of(path: KeyPath) -> Optional[str]:
    """Nome dell'asse se il path vive dentro stack.<asse>.{base,range}."""
    parts = list(path)
    while parts and parts[0] == "streams":
        parts = parts[2:]
    if len(parts) >= 3 and parts[0] == "stack" and parts[1] not in STACK_RESERVED:
        if parts[2] in ("base", "range"):
            return str(parts[1])
    return None


def _is_density_value(m: StudyModel, path: KeyPath) -> bool:
    parts = list(path)
    while parts and parts[0] == "streams":
        parts = parts[2:]
    if len(parts) >= 2 and parts[0] == "axes":
        ax = m.axes.get(str(parts[1]))
        return bool(ax and ax.path == "density" and len(parts) > 2)
    return False


def _is_env_time(doc: Document, path: KeyPath) -> bool:
    """True se il valore e' il primo elemento di un breakpoint [t, v]."""
    if not path or not isinstance(path[-1], int) or path[-1] != 0:
        return False
    pair = doc.get(path[:-1])
    return (isinstance(pair, (list, tuple)) and len(pair) in (2, 3)
            and all(_num(x) is not None for x in pair[:2]))
