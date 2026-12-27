"""La forma degli envelope, come la giudica il motore (PGE #211, #287, #288).

Specchio di ``pge.envelopes``: ``builder_problems`` e' ``EnvelopeBuilder.parse``,
``envelope_problems`` e' il costruttore di ``Envelope``, che lo chiama. Un posto
solo per i due ingressi:

- un valore di un blocco ``base:`` arriva al motore cosi' com'e', quindi passa
  per ``envelope_problems``;
- una manopola dello studio (``let:``, bande, camminate) la espande
  ``value_generators.expand_compact`` con lo stesso builder, quindi passa per
  ``builder_problems``. I due vincoli in piu' che lo studio ha (``end_time`` 1,
  punti a coppie) stanno in ``diagnostics._check_compact_knob``.

Il motore si ferma al primo difetto; qui si dicono tutti. Il verdetto e' lo
stesso — nessun problema se e solo se il motore costruisce — e lo tiene fermo
``tests/unit/test_forma_envelope_motore.py``. Funzioni pure: niente LSP.
"""
from __future__ import annotations

import math
from typing import Any, Iterator, List, NamedTuple, Optional, Tuple

from . import engine_info as EI
from .model import looks_like_bp_group

SubPath = Tuple[Any, ...]


class Problem(NamedTuple):
    """Un difetto: dove, dentro il valore, il codice e la frase."""

    path: SubPath
    code: str
    message: str


#: ``TimeDistributionFactory._DISTRIBUTIONS``: nome -> (parametro, default,
#: estremo escluso sotto cui il costruttore lo rifiuta).
TIME_DISTRIBUTIONS = {
    "linear": (None, None, None),
    "exponential": ("rate", 2.0, 0),
    "exp": ("rate", 2.0, 0),
    "logarithmic": ("base", 2.0, 1),
    "log": ("base", 2.0, 1),
    "geometric": ("ratio", 1.5, 0),
    "geo": ("ratio", 1.5, 0),
    "power": ("exponent", 2.0, None),
}

#: ``EnvelopeBuilder.DISCONTINUITY_OFFSET``.
_OFFSET = 0.000001

#: ``COMPACT_REPS_MAX`` del motore (PGE #324): le ripetizioni piu' numerose che
#: un compatto puo' chiedere. Il motore costruisce tutti i breakpoint al
#: caricamento, e oltre si ferma con un errore invece di riempire la memoria.
#: Conta le ripetizioni, non i punti prodotti.
_MAX_REPS = 100_000

_FORMS = ("breakpoint [t, v] o [t, v, type] con t e v numeri (anche {t, v, "
          "type}), BP group [[punti], interp] o forma compatta [pattern, "
          "end_time, n_reps, ...]")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_finite(v: Any) -> bool:
    try:
        return math.isfinite(v)
    except OverflowError:       # un intero che non sta in un float
        return False


def _short(v: Any) -> str:
    try:
        testo = repr(v)
    except ValueError:          # un intero oltre le 4300 cifre
        return "un valore troppo lungo da scrivere"
    return testo if len(testo) <= 60 else testo[:57] + "..."


def _g(v: Any) -> str:
    """Il numero nel messaggio, anche se non sta in un float."""
    try:
        return f"{v:g}"
    except OverflowError:
        return _short(v)


def known_interp(v: Any) -> bool:
    """``InterpolationStrategyFactory.canonical``: il ``type`` di un dict e lo
    slot di un compatto non badano a maiuscole e spazi. Il tag per punto e
    l'interp di un BP group si' (``VALID_INTERP_TYPES``)."""
    return isinstance(v, str) and v.strip().lower() in EI.INTERPOLATIONS


# ---------------------------------------------------------------------------
# I predicati del builder


def _is_compact(item: Any) -> bool:
    """``EnvelopeBuilder.is_compact_format``: piu' largo di
    ``model.is_compact_env`` (pattern vuoto, booleani), perche' cio' che
    riconosce qui il builder poi lo rifiuta nominando lo slot."""
    if not isinstance(item, list) or not 3 <= len(item) <= 6:
        return False
    pattern, end_time, n_reps, *resto = item
    interp, dist, wrap = (resto + [None] * 3)[:3]
    return (
        isinstance(pattern, list)
        and all(isinstance(p, list) and len(p) in (2, 3) for p in pattern)
        and isinstance(end_time, (int, float))
        and isinstance(n_reps, int)
        and (interp is None or isinstance(interp, str))
        and (dist is None or isinstance(dist, (str, dict)))
        and (wrap is None or isinstance(wrap, bool))
    )


def _is_breakpoint(item: Any) -> bool:
    return (isinstance(item, list) and len(item) in (2, 3)
            and _is_number(item[0]) and _is_number(item[1])
            and (len(item) == 2 or isinstance(item[2], str)))


def _is_pattern_point(p: Any) -> bool:
    return _is_breakpoint(p) or (
        isinstance(p, list) and len(p) == 3 and p[2] is None
        and _is_breakpoint(p[:2]))


def _is_group(item: Any) -> bool:
    return (isinstance(item, list) and len(item) == 2
            and isinstance(item[0], list) and isinstance(item[1], str)
            and all(_is_breakpoint(p) for p in item[0]))


def attempts_compact(item: Any) -> bool:
    """La lista e' scritta come una forma compatta, anche se il builder non la
    riconosce: un pattern in testa e uno scalare dove andrebbe un'altra zona.
    Nessuna forma valida ha questo aspetto senza essere un compatto."""
    return (isinstance(item, list) and len(item) >= 3
            and isinstance(item[0], list)
            and (not item[0] or any(isinstance(p, list) for p in item[0]))
            and not isinstance(item[1], (list, dict)))


# ---------------------------------------------------------------------------
# La distribuzione temporale dei cicli


def _distribution_problem(spec: Any) -> Optional[str]:
    """Il nome nel registro e i parametri costruibili
    (``EnvelopeBuilder._time_distribution``)."""
    if spec is None:
        return None
    nome = spec.get("type", "linear") if isinstance(spec, dict) else spec
    if not isinstance(nome, str) or nome.lower() not in TIME_DISTRIBUTIONS:
        return (f"distribuzione temporale {_short(nome)} sconosciuta "
                f"({' | '.join(sorted(TIME_DISTRIBUTIONS))}).")
    if not isinstance(spec, dict):
        return None
    param, _, minimo = TIME_DISTRIBUTIONS[nome.lower()]
    extra = [k for k in spec if k not in ("type", param)]
    if extra:
        prende = f"prende solo '{param}'" if param else "non prende parametri"
        senza = (" Senza 'type' la distribuzione e' linear."
                 if "type" not in spec else "")
        return (f"la distribuzione temporale '{nome}' {prende} (ricevuto "
                f"{', '.join(repr(k) for k in extra)}).{senza}")
    if param is None or param not in spec:
        return None
    v = spec[param]
    # il bool qui passa, come nei costruttori: conta come 0 o 1
    if not isinstance(v, (int, float)):
        return f"'{param}' di '{nome}' dev'essere un numero (ricevuto {_short(v)})."
    if minimo is not None and v <= minimo:
        return (f"'{param}' di '{nome}' dev'essere maggiore di {minimo} "
                f"(ricevuto {_short(v)}).")
    return None


def _weights(param: str, v: Any, n: int, total: float) -> List[Any]:
    """I pesi dei cicli, prima della normalizzazione; ``OverflowError`` dove
    traboccano. Una potenza intera Python la tiene esatta, e il motore ci arriva
    comunque: qui, dove le cifre sarebbero troppe da rifare a ogni tasto, si
    passa dal rapporto con l'ultimo peso, che da' le stesse proporzioni."""
    if param == "rate":
        return [v ** (-i) for i in range(n)]
    if param == "base":
        return [math.log(i + 1, v) + 1 for i in range(n)]
    if param == "exponent":
        if isinstance(v, int) and abs(v) * n > 1e6 / math.log2(n + 1):
            e = max(-1e300, min(1e300, v))
            return ([float(i + 1) ** e for i in range(n)] if e < 0
                    else [((i + 1) / n) ** e for i in range(n)])
        return [(i + 1) ** v for i in range(n)]
    if isinstance(v, int) and n * math.log(v) > 2000:
        raise OverflowError
    primo = total / ((1 - v ** n) / (1 - v))
    return [primo * v ** i for i in range(n)]


def _last_cycle(spec: Any, n: int, total: float) -> Optional[Tuple[float, float]]:
    """Inizio (da zero) e durata dell'ultimo ciclo di un blocco lungo ``total``.
    ``None`` se il conto del motore non da' un numero finito (``_overflow``).

    Le stesse formule di ``calculate_distribution``, nello stesso ordine: il
    risultato si confronta con l'``end_time`` del blocco dopo, e due blocchi che
    si toccano si decidono sull'ultima cifra. Sotto ``time_mode: normalized`` il
    motore scala prima, e solo su quell'ultima cifra puo' rispondere diverso."""
    nome = (spec.get("type", "linear") if isinstance(spec, dict) else spec) or "linear"
    param, default, _ = TIME_DISTRIBUTIONS[nome.lower()]
    v = spec.get(param, default) if isinstance(spec, dict) else default
    try:
        if param is None or (param == "ratio" and abs(v - 1.0) < 1e-6):
            return (n - 1) * (total / n), total / n
        pesi = _weights(param, v, n, total)
    except OverflowError:
        return None
    somma = sum(pesi)
    if isinstance(somma, float) and not math.isfinite(somma):
        return None
    inizio = 0.0
    for w in pesi[:-1]:
        inizio += (w / somma) * total
    return inizio, (pesi[-1] / somma) * total


# ---------------------------------------------------------------------------
# Le forme, una per una


def _point_types(points: Any, base: SubPath) -> Iterator[Problem]:
    """Il tag per punto: lo legge ``Envelope._parse_segments``, non il builder."""
    for i, p in enumerate(points):
        if len(p) == 3 and p[2] is not None and p[2] not in EI.INTERPOLATIONS:
            yield _bad_point_type(base + (i, 2), p[2])


def _bad_point_type(path: SubPath, v: Any) -> Problem:
    return Problem(path, "bad-enum", f"type per-punto {_short(v)} non valido "
                   f"({' | '.join(EI.INTERPOLATIONS)}).")


def _pattern(pattern: list, base: SubPath) -> Iterator[Problem]:
    """``EnvelopeBuilder._check_pattern_point``, punto per punto."""
    if not pattern:
        yield Problem(base, "compact-pattern", "forma compatta col pattern "
                      "vuoto: non c'e' niente da ripetere.")
    precedente: Any = None
    for i, p in enumerate(pattern):
        dove = base + (i,)
        if looks_like_bp_group(p):
            yield Problem(dove, "bp-group-nested", f"forma compatta, il punto {i} "
                          "del pattern e' un BP group '[points, interp]' — "
                          "l'annidamento non esiste.")
        elif not _is_pattern_point(p):
            yield Problem(dove, "compact-point", f"forma compatta, il punto {i} "
                          f"del pattern e' {_short(p)}: serve [x%, y] o [x%, y, "
                          "type], con x e y numeri ('true' non e' 1).")
        else:
            x = p[0]
            if not 0 <= x <= 100:
                yield Problem(dove + (0,), "compact-x", f"forma compatta, x={_g(x)} "
                              "fuori da [0, 100] (le X del pattern sono "
                              "percentuali del ciclo).")
            elif precedente is not None and x < precedente:
                yield Problem(dove + (0,), "compact-x-order", "forma compatta, "
                              f"x={_g(x)} torna indietro dopo {_g(precedente)}: il "
                              "ciclo si percorre in avanti (una x ripetuta "
                              "invece va bene, e' la discontinuita').")
            precedente = x


def _compact(c: list, base: SubPath, start: float,
             types: bool) -> Tuple[List[Problem], float]:
    """I problemi di un compatto e il tempo del suo ultimo breakpoint, da cui
    parte la zona seguente. ``start`` e' l'istante in cui comincia."""
    pattern, end_time, n_reps, *resto = c
    _, dist, wrap = (resto + [None] * 3)[:3]
    out = list(_pattern(pattern, base + (0,)))
    if not _is_number(end_time) or not _is_finite(end_time):
        out.append(_bad_end_time(base, end_time))
    elif end_time <= start:
        out.append(Problem(base + (1,), "compact-end-time", "forma compatta, "
                   f"'end_time' {_g(end_time)} non supera l'istante in cui il blocco "
                   f"comincia ({start:g}): e' un tempo assoluto, non una durata."))
    out.extend(_reps(base, n_reps))
    guasto = _distribution_problem(dist)
    if guasto:
        out.append(Problem(base + (4,), "compact-time-dist",
                           f"forma compatta, {guasto}"))
    if out:
        return out, start
    if types:
        out = list(_point_types(pattern, base + (0,)))
    ultimo = _last_cycle(dist, n_reps, end_time - start)
    if ultimo is None:
        out.append(Problem(base + (4,), "compact-time-dist", "forma compatta, la "
                   f"distribuzione temporale {_short(dist)} con n_reps={n_reps} "
                   "non da' un numero finito: riduci i cicli o il parametro."))
        return out, start
    inizio, durata = start + ultimo[0], ultimo[1]
    primo, fine = (inizio + p[0] / 100.0 * durata for p in (pattern[0], pattern[-1]))
    if n_reps > 1 or start > 0:
        primo += _OFFSET
        fine = primo if len(pattern) == 1 else fine
    if wrap and pattern[-1][0] < 100:
        fine = max(primo, fine, inizio + durata - _OFFSET)
    return out, fine


def _bad_end_time(base: SubPath, v: Any) -> Problem:
    return Problem(base + (1,), "compact-end-time", "forma compatta, 'end_time' "
                   "dev'essere un numero finito ('true' non e' 1), non "
                   f"{_short(v)}.")


def _reps(base: SubPath, v: Any) -> Iterator[Problem]:
    """Il numero di ripetizioni: un intero, da 1 a ``_MAX_REPS``."""
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        yield Problem(base + (2,), "compact-n-reps", "forma compatta, il numero di "
                      "ripetizioni dev'essere un intero >= 1 ('true' non e' 1), non "
                      f"{_short(v)}.")
    elif v > _MAX_REPS:
        yield Problem(base + (2,), "compact-n-reps", "forma compatta, le "
                      f"ripetizioni sono al piu' {_MAX_REPS} (ricevuto {_short(v)}): "
                      "il motore costruisce tutti i breakpoint al caricamento, e "
                      "oltre riempirebbero la memoria. Controlla che non ci sia "
                      "uno zero di troppo.")


def _broken_compact(c: list, base: SubPath) -> Iterator[Problem]:
    """Lo slot che impedisce al builder di riconoscere il compatto. A runtime e'
    «elemento non riconosciuto»; qui si dice quale."""
    if looks_like_bp_group(c[0]):
        yield Problem(base + (0,), "bp-group-nested", "forma compatta col 'pattern' "
                      "scritto come BP group '[points, interp]' — l'annidamento "
                      "non esiste.")
    else:
        yield from _pattern(c[0], base + (0,))
    if not _is_number(c[1]) or not _is_finite(c[1]):
        yield _bad_end_time(base, c[1])
    yield from _reps(base, c[2])
    slot = c[3:6] + [None] * 3
    if slot[0] is not None and not isinstance(slot[0], str):
        yield _bad_interp(base, slot[0])
    if slot[1] is not None and not isinstance(slot[1], (str, dict)):
        yield Problem(base + (4,), "compact-time-dist",
                      f"forma compatta, {_distribution_problem(slot[1])}")
    if slot[2] is not None and not isinstance(slot[2], bool):
        yield Problem(base + (5,), "envelope-form", "forma compatta, 'wrap' e' "
                      f"true o false, non {_short(slot[2])}.")
    if len(c) > 6:
        yield Problem(base + (6,), "envelope-form", "forma compatta con "
                      f"{len(c)} elementi: al massimo sono sei (pattern, "
                      "end_time, n_reps, interp, time_dist, wrap).")


def _bad_interp(base: SubPath, v: Any) -> Problem:
    return Problem(base + (3,), "compact-interp", f"forma compatta, interp "
                   f"{_short(v)} non valida ({' | '.join(EI.INTERPOLATIONS)}).")


def _group(g: list, base: SubPath, types: bool) -> Iterator[Problem]:
    """``EnvelopeBuilder._expand_bp_group``."""
    points, interp = g
    if interp not in EI.INTERPOLATIONS:
        yield Problem(base + (1,), "bp-group-interp", f"BP group, interp "
                      f"{_short(interp)} non valida ({' | '.join(EI.INTERPOLATIONS)}).")
    if len(points) < 2:
        yield Problem(base + (0,), "bp-group-points", f"BP group con {len(points)} "
                      "punti: ne servono almeno 2, o non c'e' nessun segmento "
                      "interno. Un punto isolato si scrive [t, v].")
    if types:
        yield from _point_types(points, base + (0,))


def _stranger(item: Any, base: SubPath) -> Iterator[Problem]:
    """Un elemento che il builder non riconosce."""
    if attempts_compact(item):
        trovati = list(_broken_compact(item, base))
        if trovati:
            yield from trovati
            return
    elif looks_like_bp_group(item):
        for i, p in enumerate(item[0]):
            if not _is_breakpoint(p):
                yield Problem(base + (0, i), "bp-group-point", "BP group, i punti "
                              "sono [t, v] o [t, v, type] con t e v numeri "
                              f"('true' non e' 1), non {_short(p)}.")
        return
    yield Problem(base, "envelope-form", f"{_short(item)} non e' un elemento di "
                  f"envelope: {_FORMS}.")


# ---------------------------------------------------------------------------
# I due ingressi


def builder_problems(raw: Any, base: SubPath = (),
                     types: bool = False) -> Iterator[Problem]:
    """Cio' che ``EnvelopeBuilder.parse(raw)`` rifiuta.

    ``types`` aggiunge il tag per punto, che il builder copia senza guardarlo e
    ``Envelope`` rifiuta dopo."""
    if _is_compact(raw):
        yield from _compact(raw, base, 0.0, types)[0]
        return
    if _is_group(raw):
        yield from _group(raw, base, types)
        return
    if not isinstance(raw, list) or attempts_compact(raw) or (
            looks_like_bp_group(raw)):
        yield from _stranger(raw, base)
        return
    ora = 0.0
    for i, item in enumerate(raw):
        dove = base + (i,)
        if isinstance(item, dict) and "t" in item and "v" in item:
            come_lista = [item["t"], item["v"]] + (
                [item["type"]] if "type" in item else [])
            if not _is_breakpoint(come_lista):
                yield from _stranger(item, dove)
                continue
            if types and len(come_lista) == 3 and (
                    item["type"] not in EI.INTERPOLATIONS):
                yield _bad_point_type(dove + ("type",), item["type"])
            ora = max(ora, item["t"])
        elif _is_compact(item):
            problemi, ora = _compact(item, dove, ora, types)
            yield from problemi
        elif _is_group(item):
            yield from _group(item, dove, types)
            if item[0]:
                ora = max(ora, item[0][-1][0])
        elif _is_breakpoint(item):
            if types and len(item) == 3 and item[2] not in EI.INTERPOLATIONS:
                yield _bad_point_type(dove + (2,), item[2])
            ora = max(ora, item[0])
        else:
            yield from _stranger(item, dove)


def envelope_problems(raw: Any) -> Iterator[Problem]:
    """Cio' che ``Envelope(raw)`` rifiuta: la forma dict, il corpo vuoto, il
    tipo dell'envelope, e poi il builder. ``raw`` e' una lista o un dict."""
    corpo, base = raw, ()
    if isinstance(raw, dict):
        if "type" in raw and not known_interp(raw["type"]):
            yield Problem(("type",), "bad-enum", f"type {_short(raw['type'])} non "
                          f"valido ({' | '.join(EI.INTERPOLATIONS)}).")
        corpo, base = raw.get("points"), ("points",)
        if not isinstance(corpo, (list, dict, str)):
            yield Problem(() if corpo is None else base, "envelope-form",
                          "un envelope in forma dict porta i suoi breakpoint sotto "
                          "'points': {type: cubic, points: [[0, 0], [1, 1]]}.")
            return
    else:
        for i, c in [((), raw)] if _is_compact(raw) else [
                ((k,), z) for k, z in enumerate(raw) if _is_compact(z)]:
            # il tipo dell'envelope e' quello del primo compatto che lo dichiara:
            # gli altri il motore non li legge
            if len(c) > 3 and c[3] is not None:
                if not known_interp(c[3] or "linear"):
                    yield _bad_interp(i, c[3])
                break
    if not corpo:
        yield Problem(base, "envelope-form", "un envelope ha almeno un breakpoint. "
                      "Un valore costante si scrive come numero.")
        return
    yield from builder_problems(corpo, base, types=True)
