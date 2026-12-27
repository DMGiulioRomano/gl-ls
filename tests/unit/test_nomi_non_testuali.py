"""Un nome che YAML non legge come testo non ferma la diagnostica (gl-ls #73).

``1``, ``1.5``, ``on``, ``null`` e una data sono chiavi valide per YAML, ma
arrivano come ``int``, ``float``, ``bool``, ``None`` e ``date``. Un controllo
che le tratta da stringhe solleva, e il server non pubblica piu' niente:
nell'editor restano le segnalazioni della versione precedente.

Ogni caso porta un refuso alla radice (``basee:``), che fa da testimone: se la
diagnostica si ferma sparisce anche lui.
"""
import copy
import datetime
import json

import pytest
import yaml
from lsprotocol import converters, types

from glls import (actions, completion, convert, diagnostics, exprlang, hover,
                  inlay, lens, model, yamlpos)

NOMI = ["1", "1.5", "on", "null", "2020-01-02"]

TESTA = """study_id: x
basee: 1
base: {sample: a.wav, duration: 5}
"""
ASSI = "axes: {density: {baseline: 5, values: [1, 2]}}\n"


def _diags(testo):
    doc = yamlpos.parse(testo)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


def _riga(testo, d):
    return testo.split("\n")[d.range.start.line]


def _uno(testo, codice):
    """L'unico rilievo con quel codice, dopo aver visto che il testimone c'e'."""
    diags = _diags(testo)
    assert "unknown-key" in {d.code for d in diags
                             if _riga(testo, d).startswith("basee")}
    trovati = [d for d in diags if d.code == codice]
    assert len(trovati) == 1, [(d.code, d.message) for d in diags]
    return trovati[0]


# --- la tabella dell'issue ----------------------------------------------------


@pytest.mark.parametrize("nome", NOMI)
def test_asse_senza_path_col_nome_non_testuale(nome):
    """Il runtime si ferma: e' un errore, sulla riga dell'asse, col rimedio."""
    testo = TESTA + f"axes:\n  {nome}: {{baseline: 1, values: [1, 2]}}\n"
    d = _uno(testo, "unknown-path")
    assert _riga(testo, d) == f"  {nome}: {{baseline: 1, values: [1, 2]}}"
    assert d.range.start.character == 2
    assert d.range.end.character == 2 + len(nome)
    assert d.severity == types.DiagnosticSeverity.Error
    assert f"'{nome}'" in d.message
    assert "fra virgolette" in d.message and "'path:'" in d.message


@pytest.mark.parametrize("nome", NOMI)
def test_asse_con_path_e_nome_non_testuale_resta_valido(nome):
    """Con ``path:`` il runtime lo accetta: nessun rilievo sull'asse."""
    testo = TESTA + (f"axes:\n  {nome}: "
                     "{path: density, baseline: 1, values: [1, 2]}\n")
    assert [d.code for d in _diags(testo)] == ["unknown-key"]


@pytest.mark.parametrize("nome", NOMI)
def test_stack_col_nome_non_testuale(nome):
    testo = TESTA + ASSI + f"stack:\n  {nome}: {{base: 1}}\n"
    d = _uno(testo, "unknown-axis")
    assert _riga(testo, d) == f"  {nome}: {{base: 1}}"
    assert "Forse" not in d.message and d.data is None


@pytest.mark.parametrize("nome", NOMI)
@pytest.mark.parametrize("expr, ignoto", [
    ("zz*2", "zz"), ("len(zz)", "zz"), ("zz[0]", "zz")])
def test_nome_ignoto_con_un_let_misto(nome, expr, ignoto):
    testo = TESTA.replace(
        "duration: 5", "duration: 5, volume: "
        f"{{expr: '{expr}', let: {{{nome}: 2, b: 3}}}}") + ASSI
    d = _uno(testo, "expr")
    assert _riga(testo, d).startswith("base:")
    # solo i nomi che un'espressione puo' scrivere
    assert d.message == (f"expr: nome ignoto '{ignoto}' "
                         "(disponibili: b, e, pi).")


# --- gli altri controlli con lo stesso presupposto ----------------------------

ALTRI = {
    "chiavi di un nodo-expr": (
        "expr", "let: {k: 1}\naxes:\n  density:\n"
        "    baseline: 1\n    n: 2\n    base: {expr: k, @: 1, zzz: 1}\n"),
    "chiavi di drift": (
        "drift-keys", "axes:\n  density:\n    baseline: 1\n    n: 2\n"
        "    base: 1\n    drift: {step: 1, @: 1, zzz: 1}\n"),
    "chiavi di ramp": (
        "ramp-keys", "axes:\n  density:\n    baseline: 1\n"
        "    ramp: {start: 1, stop: 2, step: 1, @: 1, zzz: 1}\n"),
    "chiavi di una camminata": (
        "walk-keys", "axes: {density: {baseline: 1, base: 1}}\nstack:\n"
        "  density: {base: 1, @: 1, zzz: 1}\n"),
    "chiavi di un corredo": (
        "corredo", ASSI + "let:\n  r: {list: [1], @: 1, zzz: 1}\n"),
    "chiavi di una banda-let": (
        "expr-let-band", ASSI + "streams:\n  a:\n    spread:\n      n: 2\n"
        "      over:\n        base.volume: {expr: u, let: "
        "{u: {base: 1, @: 1, zzz: 1}}}\n"),
    "manopole di un asse di versions": (
        "versions-mixed-axis", ASSI + "versions:\n"
        "  v: {@: [1], a: [1], b: {k: 1}}\n"),
    "stati di un asse di versions": (
        "versions-mixed-axis", ASSI + "versions:\n"
        "  v: {a: [1], @: {k: 1}, b: {k: 1}}\n"),
    "due strategy in over": (
        "spread-strategy", ASSI + "streams:\n  a:\n    spread:\n      n: 2\n"
        "      over:\n        @: {values: [1, 2], base: 1}\n"),
    "refuso negli orderings": (
        "unknown-axis", "axes:\n"
        "  @: {path: density, baseline: 1, values: [1]}\n"
        "  volume: {values: [1]}\n"
        "sweep: {mode: envelope, orderings: [[volum, volume]]}\n"),
    "refuso in stack": (
        "unknown-axis", "axes:\n"
        "  @: {path: density, baseline: 1, values: [1]}\n"
        "  volume: {values: [1]}\nstack:\n  volum: {base: 1}\n"),
    "refuso in un path di over": (
        "unknown-axis", "axes:\n"
        "  @: {path: density, baseline: 1, values: [1]}\n"
        "  volume: {values: [1]}\nstreams:\n  a:\n    spread:\n      over:\n"
        "        axes.volum.seed: {values: [1, 2]}\n"),
}


@pytest.mark.parametrize("nome", NOMI)
@pytest.mark.parametrize("caso", ALTRI)
def test_gli_elenchi_di_nomi_reggono_i_tipi_misti(caso, nome):
    codice, corpo = ALTRI[caso]
    d = _uno(TESTA + corpo.replace("@", nome), codice)
    if caso.startswith("refuso"):
        # il suggerimento resta, e propone solo nomi scritti come testo
        assert "'volume'" in d.message.split("Forse")[1]


def test_l_elenco_mette_prima_i_nomi_testuali():
    chiavi = {"zz", None, "a", 2, datetime.date(2020, 1, 2), True}
    assert exprlang.sorted_keys(chiavi)[:2] == ["a", "zz"]
    assert set(exprlang.sorted_keys(chiavi)) == chiavi
    assert exprlang.sorted_keys({"b", "a"}) == ["a", "b"]


# --- la posizione, e il quick fix ---------------------------------------------

# Un nome libero per sezione: con un nome testuale o no, le segnalazioni devono
# essere le stesse e sulla stessa riga.
SEZIONI = {
    "axes": "axes:\n  @: {path: density, baseline: 1, base: 1, range: -1}\n",
    "axes, valori": "axes:\n  @:\n    path: density\n    baseline: 1\n"
                    "    values: [-1, x]\n",
    "axes, finestre": "axes:\n  @: {path: grain.envelope, values: [zz]}\n",
    "stack": "axes:\n  @: {path: density, baseline: 1, base: 1}\n"
             "stack:\n  @: {base: 0, zz: 1, unit: q}\n",
    "streams": ASSI + "streams:\n  @: 3\n",
    "streams, base": ASSI + "streams:\n  @:\n    base:\n      density: -3\n",
    "streams, loop_unit": ASSI + "streams:\n  @:\n    base:\n"
        "      pointer: {loop_unit: normalized, loop_start: 3}\n",
    "streams, durata": ASSI + "streams:\n  @:\n    duration: 9000\n"
        "    stack:\n      density: {base: 10}\n",
    "streams, spread": ASSI + "streams:\n  @:\n    spread:\n      n: 2\n"
        "      over:\n        base.volume: {expr: zz}\n",
    "let": ASSI + "let:\n  @: {values: [1]}\n",
    "let, forma compatta": ASSI + "let:\n  @: [[[0, 0], [500, 1]], 3, 4]\n",
    "over": ASSI + "streams:\n  a:\n    spread:\n      over:\n"
            "        @: {values: [1, 2]}\n",
    "versions": ASSI + "versions:\n  @: {a: [1], b: {k: 1}}\n",
    "versions, stato": ASSI + "let: {r: {list: [1]}}\nversions:\n  v:\n"
        "    @: {r: 3}\n",
}


def _firma(testo):
    return sorted((str(d.code), d.range.start.line) for d in _diags(testo))


@pytest.mark.parametrize("nome", NOMI)
@pytest.mark.parametrize("sezione", SEZIONI)
def test_stesse_segnalazioni_sulla_stessa_riga(sezione, nome):
    if nome == "null" and sezione in ("streams, loop_unit", "streams, durata"):
        pytest.skip("nel modello None vuol dire «il documento»: uno stream "
                    "chiamato null si legge con unita' e durata di 'base:'")
    testo = TESTA + SEZIONI[sezione]
    atteso = _firma(testo.replace("@", "nome"))
    assert len(atteso) > 1            # il testimone, e il rilievo della sezione
    assert _firma(testo.replace("@", nome)) == atteso


@pytest.mark.parametrize("nome", NOMI)
def test_il_quick_fix_viaggia_in_json_e_ritrova_la_chiave(nome):
    """``data`` parte col protocollo: una data nel path non si serializza, e si
    porterebbe via tutta la pubblicazione."""
    testo = TESTA + (f"axes:\n  {nome}:\n    path: density\n    baseline: 1\n"
                     "    base: 1\n    values: [1]\n")
    doc = yamlpos.parse(testo)
    diags = diagnostics.collect(doc, model.build(doc))
    json.dumps(converters.get_converter().unstructure(diags))
    fix = [a for d in diags if d.code == "multi-generator"
           for a in actions.quickfixes(doc, "file:///x.yml", [d])]
    assert len(fix) == 2
    dopo = testo.split("\n")
    edit = fix[1].edit.changes["file:///x.yml"][0]
    tolte = dopo[edit.range.start.line:edit.range.end.line]
    assert len(tolte) == 1 and tolte[0].strip().split(":")[0] in ("base",
                                                                  "values")


# --- ogni sezione del documento, una chiave alla volta ------------------------

RICCO = yaml.safe_load("""
study_id: s
basee: 1
base:
  sample: a.wav
  duration: 5
  volume: {expr: 'g*2', let: {g: 1, h: {expr: 'g+1'}}}
  grain: {envelope: hanning, duration: 0.01}
  pointer: {start: 0.1, loop_unit: normalized}
  pitch: {semitones: 0}
  deviation_probability: {volume: 50}
  pan: {points: [[0, 0], [1, 1]], type: linear}
  maps: {m: {type: logistic, r: 3.5, clock: grain}}
let:
  ratio: {list: [1, 2, 3]}
  gen: {list: {ramp: {start: 0, stop: 2, step: 1}}}
  k: 2
  tempo: {linear_env: {base: 1, range: 2, n: 3}}
axes:
  density: {baseline: 5, base: 5, range: {expr: 'k*2'}, drift: {step: 0.1}}
  vol: {path: volume, baseline: 0, values: [0, 1]}
  p: {path: pitch.semitones, baseline: 0, ramp: {start: 0, stop: 3, step: 1}}
sweep: {mode: envelope, orders: [1], orderings: [[density, vol]]}
stack: {unit: hz, density: {base: 5, range: 2, drift: {step: 0.1}}}
versions: {duration: 5, k: {values: [1, 2]}, v: {uno: {values: [1]}, due: [3]},
           stati: {a: {k: 1}, b: {ratio: {list: [3, 4, 5]}}}}
percorso: {arco: 3, passo: 1}
gain_compensation: {alpha: 0.5}
spread: {over: {base.pan: {values: [0, 1, 2]}}}
for_each: {base.volume: [0, 1], griglia: {fitta: {base.volume_range: 2}}}
_priv: {x: {base: 1}}
streams:
  uno: {duration: 3, let: {q: 3}, base: {volume: {expr: q}},
        axes: {vol: {values: [1]}}, stack: {density: {base: 3}},
        sweep: {mode: discrete}}
  due:
    spread:
      n: 3
      let: {w: {expr: 'i*k'}, b: {base: 1, range: 2}}
      over:
        base.onset: {expr: 'i*z+ratio[i]', let: {z: 2, u: {base: 1}}}
        base.volume: {base: 1, range: 2, drift: {step: 1}}
""")

VALORI = [None, 1, [1, 2], {"base": 1}, {"values": [1]}, {"expr": "zz*2"},
          {"path": "density", "baseline": 1, "base": 1, "values": [1]}]


def _mapping(nodo, qui=()):
    if isinstance(nodo, dict):
        yield qui
        for k, v in nodo.items():
            yield from _mapping(v, qui + (k,))


def _con(path, chiave, valore):
    """``RICCO`` con ``chiave`` nel mapping a ``path``, accanto a una chiave
    testuale ignota: gli elenchi si ordinano, e con un nome solo reggono."""
    d = copy.deepcopy(RICCO)
    nodo = d
    for k in path:
        nodo = nodo[k]
    nodo.update({chiave: copy.deepcopy(valore), "zzz": 1})
    return yaml.dump(d, sort_keys=False)


@pytest.mark.parametrize("chiave", [1, datetime.date(2020, 1, 2)],
                         ids=["1", "data"])
@pytest.mark.parametrize("sezione", ["(radice)", *(
    k for k, v in RICCO.items() if isinstance(v, dict))])
def test_ogni_mapping_del_documento(sezione, chiave):
    """La chiave dentro ogni mapping di ogni sezione: la diagnostica arriva in
    fondo, si serializza, e il testimone c'e' ancora. I nomi liberi (il primo
    livello di una sezione) si provano con ogni forma di valore."""
    converter = converters.get_converter()
    for path in _mapping(RICCO):
        if (path[0] if path else "(radice)") != sezione:
            continue
        for valore in VALORI if len(path) < 2 else [{"base": 1}]:
            diags = _diags(_con(path, chiave, valore))
            json.dumps(converter.unstructure(diags))
            assert any("'basee'" in d.message for d in diags), (path, valore)


# --- valori che non sono nomi, o non sono finiti -----------------------------


@pytest.mark.parametrize("voce", ["[]", "{}", "[density]", "{list: []}"])
@pytest.mark.parametrize("orders", ["", "  orders: [1]\n"])
def test_una_lista_al_posto_di_un_asse_in_orderings(voce, orders):
    """``[density, []]`` e' anche ``[density, [pan]]`` scritto a meta'."""
    testo = (TESTA + ASSI + "sweep:\n" + orders
             + f"  orderings:\n    - [density, {voce}]\n")
    diags = _diags(testo)
    assert any("'basee'" in d.message for d in diags)
    (d,) = [d for d in diags if d.code == "unknown-axis"]
    assert _riga(testo, d).strip() == f"- [density, {voce}]"


@pytest.mark.parametrize("ramp", [
    "{start: .inf, stop: 1, step: 1}", "{start: 0, stop: -.inf, step: 1}",
    "{start: .nan, stop: 1, step: 1}", "{start: -1.0e+308, stop: 1.0e+308, step: 1}",
    "{start: 0, stop: 1.0e+308, step: 1.0e-308}",
])
def test_un_ramp_che_non_si_conta(ramp):
    asse = f"axes: {{density: {{baseline: 5, ramp: {ramp}}}}}\n"
    entry = f"streams: {{g: {{spread: {{over: {{base.pan: {{ramp: {ramp}}}}}}}}}}}\n"
    for corpo in (asse, ASSI + entry):
        assert any("'basee'" in d.message for d in _diags(TESTA + corpo))


def _numeri(nodo, qui=()):
    figli = (nodo.items() if isinstance(nodo, dict)
             else enumerate(nodo) if isinstance(nodo, list) else ())
    for k, v in figli:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            yield qui + (k,)
        else:
            yield from _numeri(v, qui + (k,))


@pytest.mark.parametrize("valore", [".inf", "-.inf", ".nan", "1.0e+308"])
def test_un_numero_non_finito_non_ferma_l_editor(valore):
    """Al posto di ogni numero del documento: diagnostica, hint, lenti, hover e
    azioni rispondono lo stesso."""
    for path in _numeri(RICCO):
        d = copy.deepcopy(RICCO)
        nodo = d
        for k in path[:-1]:
            nodo = nodo[k]
        nodo[path[-1]] = yaml.safe_load(valore)
        testo = yaml.safe_dump(d, sort_keys=False, default_flow_style=None,
                               width=10 ** 5)
        doc = yamlpos.parse(testo)
        m = model.build(doc)
        righe = testo.split("\n")
        diags = diagnostics.collect(doc, m)
        assert path == ("basee",) or any("'basee'" in x.message for x in diags)
        inlay.hints(doc, m, 0, len(righe))
        lens.lenses(doc, m)
        for i, riga in enumerate(righe):
            if valore not in riga:
                continue
            for j in range(0, len(riga), 12):
                hover.hover(doc, m, i, j)
            qui = types.Position(i, 2)
            actions.unit_actions(doc, m, "file:///x.yml", types.Range(qui, qui))


@pytest.mark.parametrize("valore, testo", [
    (float("inf"), ".inf"), (float("-inf"), "-.inf"), (float("nan"), ".nan")])
def test_un_numero_non_finito_si_scrive_come_in_yaml(valore, testo):
    assert convert.fmt_num(valore) == testo


# --- il completamento -------------------------------------------------------


@pytest.mark.parametrize("nome", ["1", "on", "null", "2020-01-02"])
@pytest.mark.parametrize("coda", [
    "stack:\n  ", "sweep:\n  orderings:\n    - ",
], ids=["stack", "orderings"])
def test_il_completamento_propone_il_nome_com_e_scritto(coda, nome):
    """Un asse cosi' con ``path:`` e' legittimo, e il completamento sollevava:
    l'editor non proponeva piu' niente, nemmeno gli altri assi."""
    testo = ("study_id: x\naxes:\n"
             f"  {nome}: {{path: density, baseline: 1, values: [1, 2]}}\n"
             "  pan: {baseline: 0, values: [0, 1]}\n" + coda)
    doc = yamlpos.parse(testo)
    righe = testo.split("\n")
    voci = {i.label for i in completion.complete(
        doc, model.build(doc), len(righe) - 1, len(righe[-1]))}
    assert {nome, "pan"} <= voci
    if "orderings" in coda:
        assert f"[{nome}, pan]" in voci
