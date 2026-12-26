"""La grammatica di ``for_each:``, senza LSP (mirror di ``granstudies.for_each``).

Nessuna chiave del blocco e' riservata: la forma di un asse la dice il
**valore** (gl-ls #57).

- **Forma 1, manopola singola** (``knob``): una lista, o un generatore di
  sequenza (``values`` | ``ramp`` | banda). La chiave dell'asse e' il path da
  patchare.
- **Forma 2, stati nominati** (``states``): un dict senza marcatori di
  generatore. La chiave e' un nome libero, ogni stato un bundle
  ``{path puntato: valore}``.

Qui stanno le due cose che servono a piu' feature — riconoscere la forma e
seguire un path sul documento vero — piu' le etichette delle cartelle. Le
regole che ne discendono le dice ``diagnostics._check_for_each``;
``test_for_each_forme.py`` confronta tutto col runtime quando c'e'.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .model import BAND_KEYS, GEN_MARKERS

BLOCK = "for_each"

#: Il vocabolario piatto di un generatore (``_GEN_VOCAB``): accanto a un
#: marcatore, ogni altra chiave e' estranea.
GEN_VOCAB = BAND_KEYS | frozenset(GEN_MARKERS) | {"step", "curve"}

#: I marcatori il cui valore puo' essere un dict, con le chiavi che quel dict
#: ha (``_DICT_MARKER_KEYS``). Un dict che non ne ha nessuna e' un bundle.
DICT_MARKER_KEYS: Dict[str, frozenset] = {
    "ramp": frozenset({"start", "stop", "step"}),
    "base": frozenset({"points", "type", "curve"}),
}


def is_generator(cfg: Any) -> bool:
    return isinstance(cfg, dict) and any(k in GEN_MARKERS for k in cfg)


def axis_form(cfg: Any) -> str:
    """``knob`` | ``states`` | ``invalid`` (ne' l'una ne' l'altra)."""
    if isinstance(cfg, list) or is_generator(cfg):
        return "knob"
    return "states" if isinstance(cfg, dict) and cfg else "invalid"


def generator_named_states(cfg: Any) -> Tuple[List[str], List[str]]:
    """(chiavi estranee al generatore, marcatori che valgono un bundle).

    Se una delle due liste non e' vuota l'asse e' letto come generatore ma non
    lo e': quasi sempre uno stato chiamato ``base``/``values``/``ramp``."""
    if not is_generator(cfg):
        return [], []
    estranee = sorted(str(k) for k in cfg if k not in GEN_VOCAB)
    bundle = sorted(
        k for k in GEN_MARKERS
        if isinstance(cfg.get(k), dict)
        and DICT_MARKER_KEYS.get(k, frozenset()).isdisjoint(cfg[k]))
    return estranee, bundle


# --- etichette ----------------------------------------------------------------


def slug(s: str) -> str:
    """Il pezzo di un nome di cartella (``_slug``)."""
    return re.sub(r"[^A-Za-z0-9.-]+", "_", s).strip("_")


def axis_label(path: str) -> str:
    """Il nome di un asse a manopola singola nella cartella (``_short``): il
    path senza ``base.``/``axes.`` in testa e senza il generatore in coda."""
    for pre in ("base.", "axes."):
        if path.startswith(pre):
            path = path[len(pre):]
            break
    for gen in (".values", ".ramp", ".band"):
        if path.endswith(gen):
            path = path[: -len(gen)]
            break
    return slug(path)


def value_label(v: Any) -> str:
    """Un valore scalare e finito nel nome della cartella (``sweep._fmt``)."""
    if isinstance(v, float):
        v = int(v) if v == int(v) else repr(v).rstrip("0").rstrip(".")
    return slug(str(v))


def overlap(a: str, b: str) -> bool:
    """Lo stesso path, o uno dentro l'altro (confine su un segmento intero)."""
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


# --- la patch -----------------------------------------------------------------


@dataclass(frozen=True)
class Assignment:
    """L'esito di una patch su un documento.

    ``problem``: ``None`` se ha scritto, altrimenti ``missing`` (la sezione
    ``where`` non esiste), ``ambiguous`` (``names`` sono le chiavi in
    concorrenza sotto ``where``), ``scalar`` (``where`` non e' un dict) o
    ``section`` (una sezione del documento sostituita da un non-dict).
    ``keys`` sono le chiavi vere attraversate, coi nomi dotted interi;
    ``created`` dice che l'ultima non c'era."""

    problem: str = ""
    where: str = ""
    names: Tuple[str, ...] = ()
    keys: Tuple[str, ...] = ()
    created: bool = False


def assign(doc: Dict[str, Any], path: str, value: Any) -> Assignment:
    """Assegna ``value`` a ``path`` dentro ``doc``, come ``_set_path``.

    Il path non si spezza su ogni punto: a ogni livello vale la chiave che il
    documento ha davvero, cosi' ``axes.grain.duration.values`` raggiunge
    l'asse ``grain.duration``. Creare una foglia e' lecito, una sezione no.
    Modifica ``doc``: chi chiama passa una copia."""
    parts = path.split(".")
    node: Any = doc
    keys: Tuple[str, ...] = ()
    i = 0
    while True:
        here = ".".join(parts[:i])
        if not isinstance(node, dict):
            return Assignment("scalar", here, keys=keys)
        rest = parts[i:]
        spans = [j for j in range(1, len(rest) + 1) if ".".join(rest[:j]) in node]
        if len(spans) > 1:
            return Assignment("ambiguous", here, keys=keys,
                              names=tuple(".".join(rest[:j]) for j in spans))
        if not spans:
            if len(rest) > 1:
                return Assignment("missing", ".".join(parts[:i + 1]), keys=keys)
            node[rest[0]] = value
            return Assignment(keys=keys + (rest[0],), created=True)
        key = ".".join(rest[:spans[0]])
        keys += (key,)
        i += spans[0]
        if i == len(parts):
            # solo alla radice le chiavi che tengono un dict sono tutte sezioni
            if (len(keys) == 1 and isinstance(node[key], dict)
                    and not isinstance(value, dict)):
                return Assignment("section", key, keys=keys)
            node[key] = value
            return Assignment(keys=keys)
        node = node[key]
