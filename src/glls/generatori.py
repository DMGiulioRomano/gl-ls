"""I generatori di valori, port di ``granstudies.value_generators``.

Servono dove il **numero** conta: un corredo generato si legge per indice, e
l'hover ne mostra gli elementi. Stesso conto e stesso seed del runtime, quindi
gli stessi valori che suonano; lo tiene fermo ``test_generatori.py``.

Due differenze volute, tutte e due ``NonRisolvibile`` (un ``ValueError`` che non
accusa il documento): la forma compatta a cicli, che espande il builder del
motore, e le serie oltre ``MAX_ELEMENTI``, un conto da rifare a ogni tasto.
Modulo puro, solo stdlib.
"""
from __future__ import annotations

import math
import random
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import exprlang
from .exprlang import CORREDO_KEY, CYCLE_KEY, LINEAR_ENV_KEY, sorted_keys
from .model import BAND_KEYS, GEN_MARKERS, is_compact_env

#: ``MAX_RAMP_POINTS`` del runtime, che vale per il solo passo-Env; qui e' il
#: tetto di ogni serie.
MAX_ELEMENTI = 10_000
_MAX_DEPTH = 8
_SHAPE_KEYS = frozenset({"type", "curve"})
_CORREDO_KEYS = frozenset({CORREDO_KEY, CYCLE_KEY})


class NonRisolvibile(ValueError):
    """Il runtime lo calcola, qui no: non e' un errore del documento."""


def stable_seed(key: str) -> int:
    return zlib.crc32(key.encode("utf-8"))


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# --- soglie ------------------------------------------------------------------


def threshold_at(spec: Any, frac: float) -> float:
    """Un Env (scalare, ``[a, b]``, breakpoint, ``{type, points, curve}``) al
    punto ``frac`` in [0, 1]."""
    if isinstance(spec, dict):
        kind, curve = spec.get("type", "linear"), spec.get("curve", 1.0)
        if kind == "step" and curve != 1.0:
            raise ValueError(
                "curve non ha effetto con 'type: step' (nessuna rampa da "
                "piegare): usa 'type: linear' o togli 'curve'.")
        return _interp(spec["points"], frac, kind, curve)
    if not isinstance(spec, (list, tuple)):
        return spec
    if all(isinstance(p, (list, tuple)) for p in spec):
        return _interp(spec, frac)
    a, b = spec
    return a + (b - a) * frac


def _interp(pts: Sequence[Sequence[float]], frac: float, kind: str = "linear",
            curve: float = 1.0) -> float:
    if curve <= 0:
        raise ValueError(f"curve deve essere > 0 (ricevuto {curve}).")
    pts = sorted(pts, key=lambda p: p[0])
    if frac <= pts[0][0]:
        return pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if frac < pts[-1][0] and t0 <= frac <= t1:
            if kind == "step" or t1 == t0:
                return v0
            u = (frac - t0) / (t1 - t0)
            return v0 + (v1 - v0) * (u ** curve if curve != 1.0 else u)
    return pts[-1][1]


# --- rampa e banda -----------------------------------------------------------


def ramp(start: float, stop: float, step: Any) -> List[float]:
    sign = 1.0 if stop >= start else -1.0
    if _is_number(step):
        if step <= 0:
            raise ValueError(f"ramp: step deve essere > 0 (ricevuto {step})")
        n = math.floor(round(abs(stop - start) / step, 9))
        _check_size(n + 1)
        return [round(start + sign * step * i, 9) for i in range(n + 1)]
    span = abs(stop - start)
    out = [round(start, 9)]
    if span == 0:
        return out
    v = float(start)
    while True:
        frac = abs(v - start) / span
        s = threshold_at(step, frac)
        if s <= 0:
            raise ValueError(
                f"ramp: step non positivo ({s}) al progresso {frac:.3f} — "
                "l'Env di step deve restare > 0.")
        v += sign * s
        if abs(v - start) > span + 1e-9:
            return out
        out.append(round(v, 9))
        if len(out) > MAX_ELEMENTI:
            raise ValueError(
                f"ramp: oltre {MAX_ELEMENTI} punti — l'Env di step e' "
                "troppo piccolo per la distanza start/stop.")


def _check_size(n: int) -> None:
    if n > MAX_ELEMENTI:
        raise NonRisolvibile(f"{n} elementi: oltre {MAX_ELEMENTI} non si calcola.")


def band(n: int, base: Any, range: Any = 0.0, seed: Any = 0,  # noqa: A002
         distribution: str = "uniform",
         drift: Optional[Dict[str, Any]] = None) -> List[float]:
    if n < 1:
        raise ValueError(f"band: n deve essere >= 1 (ricevuto {n})")
    _check_size(n)
    sample = _sampler(base, range, seed, distribution, drift)
    return [round(sample(i / (n - 1) if n > 1 else 0.0), 9)
            for i in _indices(n)]


def _indices(n: int) -> Any:
    return range(n)     # ``band`` ha un parametro che si chiama come il builtin


def _band_at(base: Any, spread: Any, frac: float) -> Tuple[float, float]:
    lo = threshold_at(base, frac)
    hi = lo + threshold_at(spread, frac)
    if hi < lo:
        raise ValueError(
            f"band: range negativo a frac={frac} (banda [{lo}, {hi}])")
    return lo, hi


def _draw(rng: random.Random, lo: float, hi: float, distribution: str) -> float:
    if distribution == "uniform":
        return rng.uniform(lo, hi)
    mu, sigma = (lo + hi) / 2.0, (hi - lo) / 6.0
    return mu if sigma == 0 else min(max(rng.gauss(mu, sigma), lo), hi)


def _reflect(v: float, lo: float, hi: float) -> float:
    width = hi - lo
    if width <= 0:
        return lo
    return lo + (width - abs((v - lo) % (2.0 * width) - width))


def _sampler(base: Any, spread: Any, seed: Any, distribution: str,
             drift: Optional[Dict[str, Any]]) -> Callable[[float], float]:
    if distribution not in ("uniform", "gaussian"):
        raise ValueError(f"band: distribution '{distribution}' non ammessa "
                         "(gaussian | uniform).")
    rng = random.Random(seed)
    if drift is None:
        return lambda frac: _draw(rng, *_band_at(base, spread, frac),
                                  distribution)
    if not isinstance(drift, dict):
        raise ValueError(
            f"band: drift deve essere un dict {{step, seed?}} (ricevuto {drift!r}).")
    if "step" not in drift:
        raise ValueError("band: drift senza 'step' (frazione della banda per passo).")
    extra = set(drift) - {"step", "seed"}
    if extra:
        raise ValueError(f"band: drift, chiavi non ammesse {sorted_keys(extra)} "
                         "(solo step/seed).")
    drift_rng = random.Random(drift.get("seed", stable_seed(f"{seed}:drift")))
    prev: List[float] = []

    def sample(frac: float) -> float:
        lo, hi = _band_at(base, spread, frac)
        if not prev:
            v = _draw(rng, lo, hi, distribution)
        else:
            s = threshold_at(drift["step"], frac)
            if s < 0:
                raise ValueError(
                    f"band: drift.step negativo ({s}) a frac={frac} — "
                    "l'Env di step deve restare >= 0.")
            s *= hi - lo
            v = min(max(prev[0], lo), hi)
            v += (drift_rng.uniform(-s, s) if distribution == "uniform"
                  else drift_rng.gauss(0.0, s))
            v = _reflect(v, lo, hi)
        prev[:] = [v]
        return v

    return sample


# --- Env generati ------------------------------------------------------------


def _generator(node: Dict[str, Any]) -> Tuple[str, Any]:
    """``(values | ramp | band, parametri)`` di un nodo piatto (``y_generator``)."""
    markers = [k for k in node if k in GEN_MARKERS]
    if len(markers) != 1:
        raise ValueError(
            "asse: serve esattamente una chiave-generatore tra "
            f"{{{', '.join(sorted(GEN_MARKERS))}}}, trovate "
            f"{sorted(markers) or 'nessuna'}.")
    (marker,) = markers
    if marker == "values":
        return "values", list(node["values"])
    if marker == "ramp":
        return "ramp", dict(node["ramp"])
    return "band", {k: node[k] for k in BAND_KEYS if k in node}


def _is_node(v: Any) -> bool:
    return isinstance(v, dict) and (
        exprlang.is_expr_node(v) or LINEAR_ENV_KEY in v
        or any(k in v for k in GEN_MARKERS))


def expand_params(params: Dict[str, Any], *, seed: Any, path: str = "",
                  depth: int = 0) -> Dict[str, Any]:
    """I parametri di un generatore, coi loro Env compilati in breakpoint."""
    out: Dict[str, Any] = {}
    for k, v in params.items():
        sub = f"{path}.{k}" if path else str(k)
        inner = expand_params if isinstance(v, dict) and not _is_node(v) else expand_env
        out[k] = inner(v, seed=seed, path=sub, depth=depth)
    return out


def expand_env(spec: Any, *, seed: Any, path: str, depth: int = 0) -> Any:
    """Un Env compilato: ``linear_env:`` e nodi-expr in valori, il resto com'e'."""
    if exprlang.is_expr_node(spec):
        try:
            text, let = exprlang.parse_expr_node(spec)
            return exprlang.eval_expr(text, let)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
    if is_compact_env(spec):
        raise NonRisolvibile(f"{path}: la forma compatta la espande il motore.")
    if not _is_node(spec):
        return spec
    if LINEAR_ENV_KEY not in spec:
        raise ValueError(f"{path}: un generatore qui vuole '{LINEAR_ENV_KEY}:'.")
    if depth >= _MAX_DEPTH:
        raise ValueError(f"{path}: profondita' di annidamento oltre {_MAX_DEPTH} "
                         "— config degenere (alias YAML ricorsivo?).")
    shape = {k: v for k, v in spec.items() if k != LINEAR_ENV_KEY}
    inner = spec[LINEAR_ENV_KEY]
    if isinstance(inner, (list, tuple)):
        inner = {"values": list(inner)}
    if (set(shape) - _SHAPE_KEYS or not isinstance(inner, dict)
            or _SHAPE_KEYS & set(inner) or LINEAR_ENV_KEY in inner):
        raise ValueError(f"{path}: '{LINEAR_ENV_KEY}:' malformato.")
    kind, curve = shape.get("type"), shape.get("curve")
    if kind not in (None, "linear", "step"):
        raise ValueError(f"{path}: type '{kind}' non ammesso in un Env "
                         "(linear | step).")
    key, params = _generator(inner)
    if key == "values":
        values = params
    elif key == "ramp":
        values = ramp(**expand_params(params, seed=seed, path=path,
                                      depth=depth + 1))
    else:
        if "n" not in params:
            raise ValueError(f"{path}: banda annidata senza 'n'.")
        own = params.get("seed", stable_seed(f"{seed}:{path}"))
        values = band(**{**expand_params(params, seed=own, depth=depth + 1),
                         "seed": own})
    n = len(values)
    points = [[round(i / (n - 1), 9) if n > 1 else 0.0, v]
              for i, v in enumerate(values)]
    if kind is None and curve is None:
        return points
    out: Dict[str, Any] = {"type": kind or "linear", "points": points}
    if curve is not None:
        out["curve"] = curve
    threshold_at(out, 0.0)
    return out


# --- il corredo --------------------------------------------------------------


def parse_corredo(spec: Dict[str, Any], name: str, *, seed: int) -> Dict[str, Any]:
    """Il corredo risolto, ``{list: [...]}`` con ``cycle`` se e' un pattern.

    Solleva ``ValueError`` con la frase del runtime se la dichiarazione non
    regge. Un parametro del tipo sbagliato (``n: tre``) al runtime esce come
    traceback: qui e' un errore come gli altri."""
    problema = corredo_problem(name, spec)
    if problema:
        raise ValueError(problema)
    elems = spec[CORREDO_KEY]
    if isinstance(elems, dict):
        try:
            elems = _generate(elems, seed)
        except (TypeError, LookupError, ArithmeticError, AttributeError) as exc:
            raise ValueError(f"corredo '{name}': il generatore dentro 'list' non "
                             f"si risolve ({exc}).") from exc
        problema = corredo_problem(name, {CORREDO_KEY: elems})
        if problema:
            raise ValueError(problema)
    out: Dict[str, Any] = {CORREDO_KEY: list(elems)}
    if exprlang.is_cyclic(spec):
        out[CYCLE_KEY] = True
    return out


def _generate(node: Dict[str, Any], seed: int) -> List[float]:
    key, params = _generator(node)
    if key == "values":
        return params
    if key == "ramp":
        return ramp(**expand_params(params, seed=seed))
    own = params.get("seed", seed)
    return band(**{**expand_params(params, seed=own), "seed": own})


def corredo_problem(name: str, spec: Dict[str, Any]) -> Optional[str]:
    """Il guaio di una dichiarazione ``{list: ...}``, o ``None`` se e' sana.

    Un corredo **possiede la propria lunghezza**: passano solo le forme che
    possiedono un conteggio. Le forme che il conteggio se lo fanno dare da
    fuori sono le stesse che in ``spread.over`` lo ereditano; nel corredo non
    c'e' nessun fuori.
    """
    extra = sorted_keys(set(spec) - _CORREDO_KEYS)
    if extra:
        return (f"corredo '{name}': chiavi non ammesse {extra} "
                f"(solo {sorted(_CORREDO_KEYS)}).")
    ciclo = spec.get(CYCLE_KEY, False)
    if not isinstance(ciclo, bool):
        return (f"corredo '{name}': 'cycle' vuole true o false "
                f"(ricevuto {ciclo!r}).")
    dentro = spec.get(CORREDO_KEY)
    if isinstance(dentro, dict):
        return _generated_problem(name, dentro)
    if not isinstance(dentro, list):
        return (f"corredo '{name}': 'list' vuole una lista di valori o un "
                "generatore che possieda il proprio conteggio.")
    if not dentro:
        return (f"corredo '{name}': un corredo vuoto non ha niente da "
                "indicizzare — toglilo, oppure dagli almeno un elemento.")
    for k, v in enumerate(dentro):
        if not _is_number(v):
            return (f"corredo '{name}': l'elemento {k} non e' un numero "
                    f"({v!r}) — i corredi di sagome e di valori non numerici "
                    "sono fuori dalla v1.")
    return None


def _generated_problem(name: str, dentro: Dict[str, Any]) -> Optional[str]:
    if LINEAR_ENV_KEY in dentro:
        return (f"corredo '{name}': 'linear_env:' marca una forma nel tempo, "
                "ma un corredo si legge per indice — dentro 'list' va il "
                "generatore diretto (lista, 'values', 'ramp' o banda).")
    if isinstance(dentro.get("values"), list):
        return None
    if "ramp" in dentro:
        r = dentro["ramp"]
        if not isinstance(r, dict):
            return f"corredo '{name}': 'ramp' vuole un dict {{start, stop, step}}."
        manca = sorted({"start", "stop", "step"} - set(r))
        if manca:
            return (f"corredo '{name}': il ramp non possiede il proprio "
                    f"conteggio (manca {', '.join(manca)}) — un corredo "
                    "possiede la propria lunghezza e non eredita 'n' da "
                    "nessuno. Dichiara '{start, stop, step}', che ha la griglia.")
        return None
    if "base" in dentro:
        if "n" not in dentro:
            return (f"corredo '{name}': la banda non possiede il proprio "
                    "conteggio (manca 'n') — un corredo possiede la propria "
                    "lunghezza e non eredita 'n' dallo spread. Per un "
                    "pescaggio *per voce* usa la banda in 'spread.let'.")
        return None
    return (f"corredo '{name}': dentro 'list' va una lista o un generatore "
            "(values | ramp | banda).")
