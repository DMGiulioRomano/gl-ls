"""Il documento come lo vede ogni stream (mirror di ``merge_stream_override``).

Il runtime non valida il documento base: valida quello **fuso** per stream —
chiavi puntate espanse, deep-merge, generatore dell'override che rimpiazza
quello ereditato. Le regole che incrociano blocchi diversi (un asse con la
camminata, con ``sweep.mode``, con la presenza di ``stack:``) vanno lette li',
o un override che le risolve resta un falso rosso.

``stream_views`` ricostruisce quei documenti e tiene, accanto a ogni chiave
venuta da un override, il punto del file che l'ha scritta: una diagnostica deve
cadere su una riga vera.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import engine_info as EI
from .model import (BAND_KEYS, GEN_MARKERS, StudyModel, expand_over_items,
                    over_items)
from .yamlpos import Document, KeyPath

#: Il valore scritto da una strategy di ``spread.over``: cambia da voce a voce,
#: quindi di quella chiave si sa che c'e', non quanto vale.
DYNAMIC = object()

_AXIS_BLOCKS = ("axes", "stack")


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Stessa semantica del deep-merge runtime (``granstudies.spread._deep_merge``):
    dict ricorsivo, tutto il resto (liste incluse) rimpiazza."""
    result = dict(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def merged_spread(global_spread: Any, local_spread: Any) -> Any:
    """Spread effettivo di una entry ``streams.<name>.spread`` dopo il merge
    col blocco globale (issue #34): il locale eredita il globale come default,
    via deep-merge. Senza globale valido il locale passa invariato."""
    local = local_spread if local_spread is not None else {}
    if not isinstance(global_spread, dict) or not isinstance(local, dict):
        return local_spread
    return deep_merge(global_spread, local)


@dataclass
class StreamView:
    """Un documento fuso. ``stream`` e' None senza ``streams:``."""

    doc: Document
    stream: Optional[str]
    data: Dict[str, Any]
    #: chiave del documento fuso -> dove l'override l'ha scritta
    origin: Dict[KeyPath, KeyPath] = field(default_factory=dict)

    def anchor(self, path: KeyPath) -> KeyPath:
        """Dove sta ``path`` nel file: l'override se l'ha scritta lui, poi il
        documento, poi il contenitore piu' vicino."""
        # gli indici cominciano dove il documento ha una lista: un intero puo'
        # essere anche una chiave (``1:``)
        node: Any = self.data
        n = 0
        while n < len(path) and not isinstance(node, list):
            node = node.get(path[n]) if isinstance(node, dict) else None
            n += 1
        keys, idx = path[:n], path[n:]
        for cand in (self.origin.get(keys), keys):
            cand = self.doc.written_path(cand) if cand is not None else None
            if cand is not None and self.doc.entry(cand) is not None:
                full = cand + idx
                return full if self.doc.entry(full) is not None else cand
        return self.anchor(keys[:-1]) if len(keys) > 1 else keys

    def anchor_axis(self, name: str, via: str) -> KeyPath:
        """L'asse ``name``, o la chiave ``via`` se e' un override a portarla:
        il rilievo va su chi ha introdotto cio' che non va."""
        src = self.origin.get(("axes", name, via))
        return src if src is not None else self.anchor(("axes", name))


def stream_views(doc: Document, m: StudyModel) -> List[StreamView]:
    """Un documento fuso per stream; il documento stesso se non ce ne sono."""
    data = doc.data
    if not isinstance(data, dict):
        return []
    if not m.streams:
        return [StreamView(doc, None, data)]
    return [_view(doc, m, name) for name in m.streams]


def _view(doc: Document, m: StudyModel, name: str) -> StreamView:
    override, origin = _stream_override(doc, m, name)
    # un nome nella forma <entry>_<k> di una entry-spread non e' uno stream in
    # piu': ritocca quel generato (``expand_spreads``)
    parent = _generated_from(m, name)
    if parent is not None:
        base, base_origin = _stream_override(doc, m, parent)
        override = deep_merge(base, override)
        origin = {**base_origin, **origin}
    data = {k: v for k, v in doc.data.items() if k != "streams"}
    merged = deep_merge(data, override)
    _replace_generators(merged, override)
    return StreamView(doc, name, merged, origin)


def _generated_from(m: StudyModel, name: str) -> Optional[str]:
    hit = re.fullmatch(r"(.+)_(\d+)", name) if isinstance(name, str) else None
    si = m.streams.get(hit.group(1)) if hit else None
    if si is None or not si.is_spread or m.streams[name].is_spread:
        return None
    k = int(hit.group(2))
    return si.name if k >= 1 and (si.spread_n is None or k <= si.spread_n) else None


def _stream_override(doc: Document, m: StudyModel, name: str
                     ) -> Tuple[Dict[str, Any], Dict[KeyPath, KeyPath]]:
    cfg = m.streams[name].cfg
    here: KeyPath = ("streams", name)
    names = frozenset(m.axes)
    out, origin = _expand({k: v for k, v in cfg.items() if k != "spread"},
                          here, names)
    if "spread" not in cfg:
        return out, origin
    spread = merged_spread(doc.get(("spread",)), cfg.get("spread"))
    if isinstance(spread, dict):
        for oe in expand_over_items(over_items(spread)).values():
            if isinstance(oe.path, str):
                parts = _split(oe.path, names)
                out = deep_merge(out, _nest(parts, DYNAMIC))
                origin[tuple(parts)] = here + ("spread",)
    if "sweep" not in cfg:
        # gli stream di uno spread vivono nello stack (``_SWEEP_OFF``)
        out = deep_merge({"sweep": {"orders": [], "orderings": []}}, out)
    return out, origin


def _nest(parts: List[str], leaf: Any) -> Any:
    for p in reversed(parts):
        leaf = {p: leaf}
    return leaf


def _split(key: str, names: frozenset, axis_child: bool = False) -> List[str]:
    """I segmenti di una chiave puntata, col nome d'asse intero."""
    if axis_child:
        axis, rest, _amb = EI.split_axis_key(key, names)
        return [axis, *rest]
    parts = key.split(".")
    if parts[0] in _AXIS_BLOCKS and len(parts) > 1:
        return [parts[0]] + _split(".".join(parts[1:]), names, True)
    return parts


def _expand(node: Dict[Any, Any], src: KeyPath, names: frozenset,
            axis_child: bool = False
            ) -> Tuple[Dict[str, Any], Dict[KeyPath, KeyPath]]:
    """``_expand_dotted_keys``, piu' la provenienza di ogni chiave."""
    out: Dict[str, Any] = {}
    origin: Dict[KeyPath, KeyPath] = {}
    for k, v in node.items():
        here = src + (k,)
        inner: Dict[KeyPath, KeyPath] = {}
        if isinstance(v, dict):
            v, inner = _expand(v, here, names,
                               not axis_child and k in _AXIS_BLOCKS)
        parts = (_split(k, names, axis_child)
                 if isinstance(k, str) and "." in k else [k])
        out = deep_merge(out, _nest(parts, v))
        for i in range(1, len(parts) + 1):
            origin[tuple(parts[:i])] = here
        for sub, where in inner.items():
            origin[tuple(parts) + sub] = where
    return out, origin


def _replace_generators(merged: Dict[str, Any], override: Dict[str, Any]) -> None:
    """Il generatore scelto dall'override rimpiazza quello ereditato."""
    axes, over = merged.get("axes"), override.get("axes")
    if not isinstance(axes, dict) or not isinstance(over, dict):
        return
    for name, cfg in over.items():
        ax = axes.get(name)
        chosen = ([k for k in GEN_MARKERS if k in cfg]
                  if isinstance(cfg, dict) else [])
        if len(chosen) != 1 or not isinstance(ax, dict):
            continue
        drop = set(GEN_MARKERS) - set(chosen)
        if chosen[0] != "base":
            drop |= BAND_KEYS
        axes[name] = {k: v for k, v in ax.items() if k not in drop}


def axis_slot(m: StudyModel, path: Tuple[Any, ...]) -> Optional[str]:
    """Il path engine dell'asse di cui ``path`` e' un valore — il ``baseline``,
    ``values`` o un suo elemento — in ``axes:`` o nell'override di uno stream,
    annidato o puntato. None altrove."""
    keys = [str(p) for p in path if not isinstance(p, int)]
    if keys[:1] == ["streams"]:
        keys = keys[2:]
    parts = _split(".".join(keys), frozenset(m.axes)) if keys else []
    if len(parts) != 3 or parts[0] != "axes" or parts[2] not in ("baseline",
                                                                "values"):
        return None
    ax = m.axes.get(parts[1])
    return ax.path if ax is not None else parts[1]
