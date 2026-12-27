"""``generatori`` da' gli stessi numeri del runtime, seed compreso.

I valori qui sotto li ha prodotti ``granstudies.value_generators``; dove il
runtime e' importabile, il confronto si rifa' dal vivo su forme piu' varie.
"""
import random

import pytest

from glls import generatori as G


@pytest.mark.parametrize("dentro, chiave, atteso", [
    ({"n": 5, "base": 0, "range": 10}, "t:let:pesca",
     [5.501862698, 7.600839923, 1.979260348, 1.667493937, 0.317955183]),
    ({"n": 4, "base": 2, "range": 6}, "cugini:let:ratio",
     [3.34954842, 6.933802318, 5.097498475, 5.32003663]),
    ({"n": 4, "base": 2, "range": 6, "seed": 1988}, "t:let:ratio",
     [6.874629477, 2.726290325, 5.70987407, 2.451138892]),
    ({"n": 4, "base": 2, "range": 6, "distribution": "gaussian"}, "t:let:ratio",
     [6.782170064, 3.810892242, 5.565104756, 4.866648791]),
    ({"n": 4, "base": [2, 8], "drift": {"step": 0.3},
      "range": {"linear_env": {"n": 3, "base": 1, "range": 2}}}, "t:let:ratio",
     [2.995060034, 4.222942402, 6.447434736, 8.16707257]),
    ({"ramp": {"start": 4, "stop": 1, "step": [1, 0.5]}}, "t:let:ratio",
     [4, 3.0, 2.166666667, 1.472222222]),
    ({"ramp": {"start": 1, "stop": 4, "step": 1}}, "t:let:ratio", [1, 2, 3, 4]),
    ({"values": [2, 3]}, "t:let:ratio", [2, 3]),
])
def test_i_numeri_del_runtime(dentro, chiave, atteso):
    got = G.parse_corredo({"list": dentro}, "x", seed=G.stable_seed(chiave))
    assert got == {"list": atteso}


def test_cycle_viaggia_col_corredo():
    assert G.parse_corredo({"list": [1], "cycle": True}, "x", seed=0) == {
        "list": [1], "cycle": True}
    assert G.parse_corredo({"list": [1], "cycle": False}, "x", seed=0) == {
        "list": [1]}


@pytest.mark.parametrize("dentro, frase", [
    ({"n": 0, "base": 1}, "n deve essere >= 1"),
    ({"n": 3, "base": 1, "range": -2}, "range negativo"),
    ({"ramp": {"start": 1, "stop": 4, "step": 0}}, "step deve essere > 0"),
    ({"n": "tre", "base": 1}, "non si risolve"),
    ({"n": 3, "base": 1, "distribution": "normale"}, "non ammessa"),
])
def test_un_generatore_che_non_regge_e_un_errore(dentro, frase):
    with pytest.raises(ValueError, match=frase) as exc:
        G.parse_corredo({"list": dentro}, "x", seed=0)
    assert not isinstance(exc.value, G.NonRisolvibile)


@pytest.mark.parametrize("dentro", [
    {"n": 10**9, "base": 1},
    {"ramp": {"start": 0, "stop": 1e12, "step": 1}},
    {"n": 3, "base": [[[0, 0], [100, 1]], 1, 2]},
])
def test_cio_che_non_si_calcola_non_accusa_il_documento(dentro):
    with pytest.raises(G.NonRisolvibile):
        G.parse_corredo({"list": dentro}, "x", seed=0)


def _casuale(r):
    """Un generatore a caso: numeri piccoli, qualcuno sbagliato apposta."""
    num = lambda: r.choice([0, 1, 2, 0.5, 3.25, -1])  # noqa: E731
    env = lambda: r.choice([  # noqa: E731
        num(), [num(), num()], [[0, num()], [0.4, num()], [1, num()]],
        {"type": r.choice(["linear", "step"]), "points": [[0, num()], [1, num()]],
         "curve": r.choice([1, 2])},
        {"linear_env": [num(), num(), num()]},
        {"linear_env": {"n": 3, "base": num(), "range": 1}},
        {"expr": "2 * k", "let": {"k": num()}}])
    if r.random() < .3:
        return {"ramp": {"start": num(), "stop": num(),
                         "step": r.choice([0.5, 1, [1, 0.5], env()])}}
    out = {"n": r.randint(0, 6), "base": env(), "range": env()}
    if r.random() < .3:
        out["seed"] = r.randint(0, 99)
    if r.random() < .3:
        out["distribution"] = r.choice(["uniform", "gaussian"])
    if r.random() < .3:
        out["drift"] = {"step": env()}
    return out


def test_confronto_dal_vivo_col_runtime():
    V = pytest.importorskip("granstudies.value_generators")
    r = random.Random(55)
    riusciti = 0
    for k in range(600):
        spec = {"list": _casuale(r)}
        esiti = []
        for modulo in (V, G):
            try:
                esiti.append(modulo.parse_corredo(spec, "x", seed=k))
            except (ValueError, TypeError, ArithmeticError):
                esiti.append(None)
        assert esiti[0] == esiti[1], spec
        riusciti += esiti[0] is not None
    assert riusciti > 100
