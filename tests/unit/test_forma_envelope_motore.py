"""Lo specchio dei guard di forma messo a confronto col motore vero.

Tre ingressi, dal piu' vicino al piu' largo:

- ``EnvelopeBuilder``/``Envelope``, su un corpus generato: gl-ls segnala un
  errore se e solo se il motore ne alza uno;
- ``value_generators.expand_compact`` di granstudies, per le manopole;
- lo ``Stream``, sotto ogni chiave di ``test_forma_envelope``.

Verifica **opportunista**, come ``test_snapshot_engine_mappe.py``: i sorgenti si
cercano in ``$PGE_SRC``, nel checkout importabile di granstudies e nel checkout
fratello, e senza si salta. Lo ``Stream`` chiede anche numpy e soundfile.
"""
import itertools
import os
import random
import sys
from pathlib import Path

import pytest

from . import test_forma_envelope as F
from .test_snapshot_engine_mappe import valuta_al_caricamento
from glls import envelope_form as FORMA


def _granstudies():
    try:
        from granstudies import value_generators, engine_bridge  # type: ignore
        engine_bridge._ensure_engine_on_path()
    except Exception:
        return None
    return value_generators


def _engine():
    if GS is None:
        for c in (os.environ.get("PGE_SRC"),
                  str(Path(__file__).resolve().parents[3]
                      / "PythonGranularEngine" / "src")):
            if c and (Path(c) / "pge" / "envelopes" / "envelope.py").exists():
                sys.path.insert(0, c)
                break
    try:
        from pge.envelopes import (envelope, envelope_builder,  # type: ignore
                                   time_distribution)
        from pge.shared.logger import configure_clip_logger  # type: ignore
        # senza, il motore apre un file di log nella cartella corrente
        configure_clip_logger(enabled=False, console_enabled=False,
                              file_enabled=False)
    except Exception:
        return None
    if not hasattr(envelope_builder.EnvelopeBuilder, "is_pattern_point"):
        return None     # motore di prima di PGE #211
    return dict(env=envelope, builder=envelope_builder, td=time_distribution)


GS = _granstudies()
E = _engine()
#: ``None`` in un motore di prima di PGE #324, che il tetto non ce l'ha.
TETTO = E and getattr(E["builder"], "COMPACT_REPS_MAX", None)
needs_engine = pytest.mark.skipif(
    E is None, reason="sorgenti di PGE (da #211 in poi) non trovati: la "
                      "verifica vale per chi ha entrambi i repo")
needs_gs = pytest.mark.skipif(
    GS is None or E is None, reason="granstudies non importabile")


def rifiuta(f, *a, **k):
    try:
        f(*a, **k)
    except Exception:
        return True
    return False


INF, NAN = float("inf"), float("nan")

PATTERN = [
    [[0, 1], [100, 2]], [[0, 1], [50, 2]], [[0, 1], [50, 2], [50, 1], [100, 0]],
    [[0, 1]], [[100, 1]], [], [[0, 1], [150, 2]], [[-1, 1], [100, 2]],
    [[50, 1], [10, 2]], [[0, True], [100, 1]], [[True, 1], [100, 1]],
    [[0, "a"], [100, 1]], [[0, 1, "step"], [100, 2]], [[0, 1, None], [100, 2]],
    [[0, 1, 5], [100, 2]], [[0, 1, "boh"], [100, 2]], [[0, 1, "Step"], [100, 2]],
    [[NAN, 1], [100, 2]], [[[[0, 1], [1, 2]], "cubic"], [100, 1]],
    [[0], [100, 1]], [0, 1], [[0, 1], 5], [[[0, 1], [1, 2]], "cubic"], [[0, [1]], [100, 1]],
]
END = [1, 1.0, 0.3, 0, -1, True, INF, NAN, "x", None, 10 ** 400]
REPS = [1, 4, 0, -2, True, False, 2.0, 2.5, "4", None, 2000]
INTERP = [None, "linear", "cubic", "boh", " Step ", "", 5]
DIST = [
    None, "exp", "GEO", "log", "power", "linear", "boh", "", 5, [1], {}, {"type": None},
    {"type": "boh"}, {"type": 5}, {"rate": 2}, {"type": "linear", "rate": 2},
    {"type": "exponential", "rate": 0.5}, {"type": "exp", "rate": 0},
    {"type": "exp", "rate": NAN}, {"type": "exp", "rate": "2"},
    {"type": "exp", "rate": 3}, {"type": "exp", "rate": 10 ** 400},
    {"type": "geometric", "ratio": 10}, {"type": "geo", "ratio": 0.5},
    {"type": "geo", "ratio": 1.5}, {"type": "geo", "ratio": True},
    {"type": "geo", "ratio": -1}, {"type": "geo", "ratio": INF},
    {"type": "geo", "ratio": None}, {"type": "geo", "ratio": 10 ** 400}, {"type": "geo", "exponent": 2},
    {"type": "log", "base": 1}, {"type": "log", "base": INF},
    {"type": "log", "base": True}, {"type": "log", "base": 1.5},
    {"type": "power", "exponent": 150}, {"type": "power", "exponent": 150.0},
    {"type": "power", "exponent": -3}, {"type": "power", "exponent": True},
    {"type": "power", "exponent": "x"}, {"type": "power", "exponent": NAN},
    {"type": "power", 1: 2}, {"type": "power", "exponent": 300},
]
WRAP = [None, True, False, 1, "si"]
BASE = [[[0, 1], [50, 2]], 1.0, 4, None, None, None]


def compatti():
    """Ogni valore di ogni slot sul compatto buono, poi le coppie di slot."""
    slot = [PATTERN, END, REPS, INTERP, DIST, WRAP]
    for i, valori in enumerate(slot):
        for v in valori:
            c = list(BASE)
            c[i] = v
            yield c[:max(3, i + 1)]
    for i, j in itertools.combinations(range(6), 2):
        for a, b in itertools.product(slot[i], slot[j]):
            c = list(BASE)
            c[i], c[j] = a, b
            yield c[:max(3, j + 1)]
    yield BASE + [None]
    yield BASE[:2]


def oltre_il_tetto():
    """Il compatto con una ripetizione di troppo, contro ogni valore degli altri
    slot. Una sola sopra il tetto, mai di piu': se il guard del motore sparisse,
    un numero grande riempirebbe la memoria di chi lancia i test."""
    if not TETTO:
        return
    slot = [PATTERN, END, None, INTERP, DIST, WRAP]
    for i, valori in enumerate(slot):
        for v in valori or [100_001]:
            c = list(BASE)
            c[2] = 100_001
            c[i] = v
            yield c[:max(3, i + 1)]


PUNTI = [
    [0, 1], [0.5, 2], [0.2, 3], [1, 1], [-1, 5], [True, 1], [0, True], [0, "a"],
    ["a", 1], [0.5, 1, "step"], [0.5, 1, "boh"], [0.5, 1, None], [0.5], [0, 1, 2, 3],
    {"t": 0.4, "v": 2}, {"t": 0.4, "v": 2, "type": "cubic"}, {"t": 0.4, "v": 2, "type": None},
    {"t": 0.4, "v": 2, "type": "boh"}, {"t": True, "v": 2}, {"t": 0.4}, {}, "cycle", 5,
    None, [[0, 1], "x"], [NAN, 1], [],
]
GRUPPI = [
    [[[0, 1], [0.4, 2]], "cubic"], [[[0.6, 1], [0.9, 2, "step"]], "linear"],
    [[[0, 1], [0.4, 2]], "boh"], [[[0, 1], [0.4, 2]], "Step"], [[[0, 1]], "linear"],
    [[], "linear"], [[[0, 1], [0.4, True]], "linear"], [[[0, 1], [0.4, 2, "boh"]], "linear"],
    [[[0, 1], [0.4, 2, None]], "linear"], [[[[0, 1], [1, 2]], 1, 4], "linear"],
    [[[0, 1], [0.4]], "linear"],
]


def corpus():
    comp = list(compatti())
    yield from comp
    yield from GRUPPI
    for p in PUNTI:
        yield p
        yield [p]
        yield [[0, 1], p, [1, 2]]
    r = random.Random(53)
    pezzi = PUNTI[:5] + GRUPPI[:2] + [
        [[[0, 1], [x, 2]], e, n, None, d, w]
        for x in (0, 50, 100) for e in (0.3, 0.7, 1.0, 1.4) for n in (1, 3)
        for d in (None, "exp", "log", "geo", "power") for w in (None, True)]
    for _ in range(4000):
        yield [r.choice(pezzi) for _ in range(r.randint(1, 4))]
    for _ in range(1500):
        yield [r.choice(pezzi + PUNTI + GRUPPI + comp)
               for _ in range(r.randint(1, 4))]
    # in coda, e fuori dai pezzi estratti a sorte: il corpus di prima resta lo
    # stesso
    for c in oltre_il_tetto():
        yield c
        yield [[0, 1], c, [1, 2]]


def _uguali(mio, suo, casi):
    diversi = [(c, suo(c)) for c in casi if bool(mio(c)) != suo(c)]
    assert not diversi, (f"{len(diversi)} verdetti diversi, (corpo, il motore "
                         f"rifiuta): {diversi[:5]}")


@needs_engine
def test_il_builder():
    parse = E["builder"].EnvelopeBuilder.parse
    casi = [c for c in corpus() if isinstance(c, list)]
    assert 0.1 < sum(rifiuta(parse, c) for c in casi) / len(casi) < 0.9
    _uguali(lambda c: list(FORMA.builder_problems(c)),
            lambda c: rifiuta(parse, c), casi)


@needs_engine
@pytest.mark.skipif(
    not TETTO, reason="il motore caricato e' di prima di PGE #324. Nella suite "
                      "intera vince quello di granstudies: per confrontare il "
                      "tetto si lancia questo file da solo, con $PGE_SRC")
def test_il_tetto_delle_ripetizioni():
    """A 100 000 costruiscono tutti e due, a 100 001 nessuno dei due. Gli altri
    slot e i vicini stanno in ``oltre_il_tetto``, dentro il corpus."""
    assert FORMA._MAX_REPS == TETTO == 100_000
    parse = E["builder"].EnvelopeBuilder.parse
    corpo = lambda n: [[[0, 1], [100, 2]], 1.0, n]
    _uguali(lambda c: list(FORMA.builder_problems(c)),
            lambda c: rifiuta(parse, c),
            [c for n in (100_000, 100_001) for c in (corpo(n), [[0, 1], corpo(n)])])
    assert not rifiuta(parse, corpo(100_000))
    assert rifiuta(parse, corpo(100_001))


@needs_engine
def test_l_envelope_intero():
    env = E["env"].Envelope
    casi = [c for c in corpus() if isinstance(c, (list, dict))]
    dict_ = [{"points": c} for c in casi[::3]] + [
        {"type": t, "points": [[0, 1], [1, 2]]}
        for t in ("cubic", " Step ", "boh", None, 5, "")] + [
        {"points": p} for p in (None, 5, "", "ab", {}, {"t": 0, "v": 1}, [])]
    _uguali(lambda c: list(FORMA.envelope_problems(c)),
            lambda c: rifiuta(env, c), casi + dict_)


@needs_engine
def test_l_envelope_sotto_normalized():
    """I tempi scalati per la durata non cambiano il verdetto. Fuori restano i
    blocchi con lo stesso ``end_time``: li' decide l'ultima cifra."""
    scala = E["env"].create_scaled_envelope
    def si_toccano(c):
        fini = [z[1] for z in c if isinstance(z, list) and len(z) > 2
                and isinstance(z[1], (int, float))]
        return len(set(fini)) < len(fini)

    casi = [c for c in corpus() if isinstance(c, list) and not si_toccano(c)]
    _uguali(lambda c: list(FORMA.envelope_problems(c)),
            lambda c: rifiuta(scala, c, 7.3, "normalized"), casi)


@needs_engine
@pytest.mark.parametrize("chiave", ["density", "deviation_probability",
                                    "voices.pan.step"])
def test_il_documento(chiave):
    """Dal testo YAML alla diagnostica, coi conti fra parentesi valutati come al
    caricamento. I bounds sono un'altra domanda."""
    valuta = valuta_al_caricamento(
        Path(E["env"].__file__).resolve().parents[1])
    scrivi = F.CHIAVI[chiave][0]
    casi = [c for c in list(corpus())[len(chiave) % 12::12]
            if isinstance(c, (list, dict))]
    _uguali(lambda c: [d for d in F.errori(F.studio(scrivi(c)))
                       if d.code != "out-of-bounds"],
            lambda c: rifiuta(lambda: E["env"].Envelope(valuta(c))), casi)


@needs_engine
def test_il_registro_delle_distribuzioni():
    td = E["td"].TimeDistributionFactory
    assert set(FORMA.TIME_DISTRIBUTIONS) == set(td.list_available())


@needs_gs
def test_la_manopola():
    """``_check_compact_knob`` contro ``expand_env``, la seam dello studio."""
    def runtime(c):
        # Una forma che il runtime non riconosce passa invariata e cade al primo
        # uso: qui l'uso e' quello di una banda.
        def usa():
            GS.band(base=GS.expand_env(c, seed=1, path="s"), range=1, n=3, seed=1)
        return rifiuta(usa)

    casi = [c for c in itertools.chain(compatti(), oltre_il_tetto())
            if len(c) >= 3 and isinstance(c[0], list)
            and (not c[0] or all(isinstance(p, list) for p in c[0]))]
    _uguali(lambda c: F.errori(F.let_documento(c)), runtime, casi)


# --- lo Stream vero, sotto ogni chiave ----------------------------------------


@pytest.fixture(scope="module")
def stream(tmp_path_factory):
    if E is None:
        pytest.skip("sorgenti di PGE non trovati")
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    from pge.core.stream import Stream  # type: ignore
    cartella = tmp_path_factory.mktemp("samples")
    sf.write(str(cartella / "tone.wav"), np.zeros(96000, dtype="float32"), 48000)

    def costruisci(base):
        params = {"stream_id": "s", "onset": 0.0, "duration": 2.0,
                  "sample": "tone.wav", **base}
        params["grain"] = {"duration": 0.05, "envelope": "hanning",
                           **base.get("grain", {})}
        return Stream(params, samples_dir=str(cartella))
    return costruisci


@pytest.mark.parametrize("chiave", list(F.CHIAVI))
def test_ogni_difetto_ferma_lo_stream(stream, chiave):
    if chiave in ("grain.iot", "pointer.position", "maps.m1.r", "maps.m1.clock"):
        pytest.importorskip("pge.maps", reason="motore di prima di PGE #307")
    scrivi, y, interp = F.CHIAVI[chiave]
    stream(scrivi([[[0, y], [100, y]], 1.0, 2, interp, "exponential"]))
    for difetto, (corpo, _) in F.corpi(y, interp).items():
        if (chiave, difetto) == F.FUORI:
            continue
        if difetto == "n_reps_oltre_il_tetto" and not TETTO:
            continue
        assert rifiuta(stream, scrivi(corpo)), difetto


def test_i_valori_che_il_motore_non_legge(stream):
    male = [[[0, 5], [150, 9]], 1.0, 2]
    stream({"density": male, "fill_factor": 2})
    stream({"pointer": {"loop_start": 0.1, "loop_end": 0.5, "loop_dur": male}})
    stream({"deviation_probability": {"read_direction": male, "envelope": male}})
