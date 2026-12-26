"""``for_each:``: la forma di un asse si riconosce dal valore (gl-ls #57).

In granstudies (``for_each.py``) nessuna chiave del blocco e' riservata:

- **Forma 1, manopola singola**: il valore e' una lista o un generatore di
  sequenza (``values``/``ramp``/banda). La chiave e' il path da patchare e i
  valori sono scalari, perche' nominano la cartella;
- **Forma 2, stati nominati**: il valore e' un dict senza marcatori. La chiave
  e' un nome libero e ogni stato e' un bundle ``{path puntato: valore}``.

``CASI`` porta il verdetto del runtime accanto a ogni blocco, e l'ultimo test
lo richiede al runtime stesso quando e' importabile: la colonna non e' una
nostra lettura del codice, e se granstudies cambia regola il test cade.
"""
import copy

import pytest
import yaml
from lsprotocol import types

from glls import completion, diagnostics, hover, model, semtokens, yamlpos

BASE = """study_id: s
seed: 1
samples_dir: samples
base:
  onset: 0
  duration: 10
  sample: corpus.wav
  time_mode: normalized
  grain:
    envelope: hanning
axes:
  density: {baseline: 20, values: [5, 50]}
  grain.duration: {baseline: 0.005, values: [0.001, 0.01]}
sweep: {mode: envelope, orders: [1]}
"""

OK, ERR, WARN = "ok", "errore", "avviso"

# (nome, blocco, il runtime lo rifiuta?, cosa dice gl-ls, codice)
# ``avviso`` = il runtime lo accetta e gl-ls ha qualcosa da dire comunque: una
# chiave che nessuno legge, che granstudies lascia passare di proposito.
CASI = [
    # le sette righe della issue
    ("scalari", "base.distribution: {values: [0, 0.5, 1]}", OK, None),
    ("stati", "griglia: {fitta: {axes.grain.duration.values: [0.001, 0.002]},"
              " rada: {axes.grain.duration.values: [0.001]}}", OK, None),
    ("asse-dotted", "axes.grain.duration.baseline: [0.002, 0.004]", OK, None),
    ("refuso-nello-stato", "griglia: {fitta: {bse.distribution: 0.5}}",
     ERR, "for-each-path"),
    ("uno-dentro-l-altro",
     "{base.grain.duration: [0.1], finestra: {a: {base.grain: {envelope: hanning}}}}",
     ERR, "for-each-collision"),
    ("stato-generatore",
     "griglia: {values: {base.volume: 1}, rada: {base.volume: 2}}",
     ERR, "for-each-state"),
    ("non-scalare", "axes.density.values: {values: [[5, 50], [5, 20, 50]]}",
     ERR, "for-each-values"),
    # il blocco
    ("vuoto", "{}", ERR, "for-each-type"),
    ("non-mapping", "3", ERR, "for-each-type"),
    ("presente-vuoto", "", OK, None),
    # gli stati
    ("coppia-e-un-nome", "coppia: {a: {base.volume: -6}, b: {}}", OK, None),
    ("bundle-vuoto", "g: {a: {}}", OK, None),
    ("stato-non-dict", "g: {a: 3}", ERR, "for-each-state"),
    ("asse-scalare", "g: 3", ERR, "for-each-type"),
    ("asse-senza-stati", "g: {}", ERR, "for-each-type"),
    ("asse-nullo", "g: ", ERR, "for-each-type"),
    ("solo-stato-values", "g: {values: {base.volume: 1}}", ERR, "for-each-state"),
    ("solo-stato-base", "g: {base: {base.volume: 1}}", ERR, "for-each-state"),
    ("chiave-estranea", "base.volume: {values: [1], foo: 2}",
     ERR, "for-each-state"),
    ("stato-numerico", "g: {1: {base.volume: 0}}", OK, None),
    # i valori di Forma 1
    ("lista-vuota", "base.volume: []", ERR, "for-each-values"),
    ("values-non-lista", "base.volume: {values: 3}", ERR, "for-each-values"),
    ("non-finito", "base.volume: [.inf]", ERR, "for-each-values"),
    ("banda-senza-n", "base.volume: {base: 0, range: 3}", ERR, "for-each-values"),
    ("banda", "base.volume: {base: 0, range: 3, n: 3}", OK, None),
    ("rampa", "base.volume: {ramp: {start: 0, stop: 3, step: 1}}", OK, None),
    ("rampa-monca", "base.volume: {ramp: {start: 0, stop: 3}}",
     ERR, "for-each-values"),
    ("due-generatori", "base.volume: {values: [1], ramp: {start: 0, stop: 1, step: 1}}",
     ERR, "for-each-values"),
    ("stringhe", "base.sample: [a.wav, b.wav]", OK, None),
    # etichette e path condivisi
    ("doppione", "base.volume: [1, 1.0]", ERR, "for-each-collision"),
    ("maiuscole", "g: {Rada: {}, rada: {}}", ERR, "for-each-collision"),
    ("slug", "base.sample: [voce 1.wav, voce_1.wav]", ERR, "for-each-collision"),
    ("stessa-etichetta",
     "{base.density: [1], axes.density.values: [2]}",
     ERR, "for-each-collision"),
    ("stesso-path", "{base.volume: [0], g: {a: {base.volume: 1}}}",
     ERR, "for-each-collision"),
    ("prefisso-non-segmento", "{base.pan: [0], g: {a: {base.pan_range: 1}}}",
     OK, None),
    ("stesso-path-nello-stesso-asse", "g: {a: {base.volume: 1}, b: {base.volume: 2}}",
     OK, None),
    # i path: si creano foglie, non sezioni
    ("foglia-nuova", "base.pan_range: [0, 10]", OK, None),
    ("sezione-assente", "g: {a: {stack.seed: 3}}", ERR, "for-each-path"),
    ("sezione-assente-f1", "base.pitch.range: [0, 1]", ERR, "for-each-path"),
    ("asse-assente", "g: {a: {axes.pan.values: [1, 2]}}", ERR, "for-each-path"),
    ("asse-nuovo-intero", "g: {a: {axes.pan: {baseline: 0, values: [1, 2]}}}",
     OK, None),
    ("sezione-creata-dallo-stato",
     "g: {a: {base.pitch: {cents: 0}, base.pitch.range: 1}}",
     OK, None),
    ("dentro-uno-scalare", "g: {a: {base.duration.x: 1}}", ERR, "for-each-path"),
    ("sezione-sostituita-f1", "base: [0, 1]", ERR, "for-each-path"),
    ("sezione-sostituita-f2", "g: {a: {base: 0}}", ERR, "for-each-path"),
    ("sezione-con-un-dict", "g: {a: {base: {sample: x.wav, duration: 3}}}", OK, None),
    ("scalare-alla-radice", "seed: [1, 2]", OK, None),
    ("segmento-vuoto", "g: {a: {base.: 0}}", ERR, "for-each-path"),
    ("path-non-stringa", "g: {a: {1: 0}}", ERR, "for-each-path"),
    ("asse-non-stringa", "2024: [1]", ERR, "for-each-path"),
    ("refuso-sull-ultimo", "g: {a: {base.pan_rang: 1}}", WARN, "for-each-path"),
    ("nome-d-asse-nudo", "density: [10, 20]", WARN, "for-each-path"),
    # la patch affianca un secondo generatore: rotto e' il documento patchato
    ("secondo-generatore", "g: {a: {axes.density.ramp: {start: 1, stop: 3, step: 1}}}",
     ERR, "for-each-generator"),
    ("asse-riscritto-intero",
     "g: {a: {axes.density: {baseline: 1, ramp: {start: 1, stop: 3, step: 1}}}}",
     OK, None),
]


def studio(blocco, base=BASE):
    if blocco.startswith("{") or blocco in ("", "3"):
        return f"{base}for_each: {blocco}\n"
    return f"{base}for_each:\n  {blocco}\n"


def diags_of(text):
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


@pytest.mark.parametrize("blocco, verdetto, codice",
                         [c[1:] for c in CASI], ids=[c[0] for c in CASI])
def test_il_verdetto_su_ogni_forma(blocco, verdetto, codice):
    got = diags_of(studio(blocco))
    if verdetto == OK:
        assert [d.message for d in got] == []
        return
    assert [d.code for d in got] == [codice], [d.message for d in got]
    attesa = (types.DiagnosticSeverity.Error if verdetto == ERR
              else types.DiagnosticSeverity.Warning)
    assert got[0].severity == attesa


@pytest.mark.parametrize("blocco, verdetto",
                         [(c[1], c[2]) for c in CASI], ids=[c[0] for c in CASI])
def test_il_runtime_da_lo_stesso_verdetto(blocco, verdetto):
    """La colonna di ``CASI`` richiesta a granstudies: ``parse``, poi ``apply``
    e il parse dello studio su ogni combinazione."""
    for modulo in ("numpy", "soundfile"):
        pytest.importorskip(modulo, reason="lo sweep di granstudies lo importa")
    fe = pytest.importorskip("granstudies.for_each")
    from granstudies.study_spec import resolve_streams

    data = yaml.safe_load(studio(blocco))

    def combinazioni():
        for combo in fe.parse(copy.deepcopy(data)):
            resolve_streams(fe.apply(data, combo))

    if verdetto == ERR:
        with pytest.raises(ValueError):
            combinazioni()
    else:
        combinazioni()


# --- dove cade la diagnostica, e cosa propone ---------------------------------

def _testo_a(text, d):
    r = d.range
    return text.splitlines()[r.start.line][r.start.character:r.end.character]


def test_il_refuso_nello_stato_e_segnato_sul_path_col_rimedio():
    text = studio("griglia:\n    fitta: {bse.distribution: 0.5}")
    (d,) = diags_of(text)
    assert _testo_a(text, d) == "bse.distribution"
    assert "'griglia'" in d.message and "'fitta'" in d.message
    assert d.data["fix"] == {"kind": "rename", "new": "base.distribution"}


def test_la_sezione_assente_si_chiama_per_nome():
    (d,) = diags_of(studio("g: {a: {stack.seed: 3}}"))
    assert "'stack'" in d.message


def test_un_valore_non_scalare_rimanda_agli_stati_nominati():
    (d,) = diags_of(studio("axes.density.values: [[5, 50], [5, 20, 50]]"))
    assert "stati nominati" in d.message


def test_lo_stato_con_chiave_numerica_ha_una_riga():
    """YAML legge ``1:`` come intero, la tabella delle posizioni come testo."""
    text = studio("g:\n    1: {bse.volume: 0}")
    (d,) = diags_of(text)
    assert _testo_a(text, d) == "bse.volume"


@pytest.mark.parametrize("stato", ["on", "off", "yes", "1", "2024", "~"])
def test_il_rimedio_non_cade_sul_nome_dell_asse(stato):
    """YAML legge ``on:`` come ``True``: senza ritrovare la chiave com'e'
    scritta, «Rinomina» riscriveva il nome dell'asse."""
    text = studio(f"griglia:\n    {stato}: {{base.volum: 0}}")
    (d,) = diags_of(text)
    assert _testo_a(text, d) == "base.volum"
    assert d.data["fix"] == {"kind": "rename", "new": "base.volume"}


def test_due_chiavi_in_concorrenza_sono_ambigue():
    base = BASE.replace("axes:\n", "axes:\n  grain: {path: pan, values: [1]}\n")
    got = diags_of(studio("g: {a: {axes.grain.duration.values: [0.1]}}", base))
    assert [d.code for d in got] == ["ambiguous-axis"]


def test_il_generatore_lo_scelgono_tutti_gli_stream():
    """Se ogni stream porta il suo generatore, quello del documento patchato
    viene rimpiazzato nel merge e la combinazione regge."""
    text = studio("g: {a: {axes.density.ramp: {start: 1, stop: 3, step: 1}}}",
                  BASE + "streams:\n  s:\n    axes: {density: {values: [3]}}\n")
    assert [d.message for d in diags_of(text)] == []


# --- le altre feature ----------------------------------------------------------

def _hover(text, riga, col):
    doc = yamlpos.parse(text)
    h = hover.hover(doc, model.build(doc), text.splitlines().index(riga), col)
    return h.contents.value if h else None


def test_hover_su_un_asse_a_stati():
    text = studio("griglia:\n    fitta: {base.volume: -6}\n    rada: {}")
    v = _hover(text, "  griglia:", 4)
    assert "stati nominati" in v
    assert "`griglia=fitta`" in v and "`griglia=rada`" in v
    assert "COMBO" in v


def test_hover_su_una_manopola_dice_l_etichetta_vera():
    """``base.`` cade dal nome della cartella: l'hover deve dire quello."""
    v = _hover(studio("base.distribution: [0, 1]"),
               "  base.distribution: [0, 1]", 4)
    assert "`distribution=<valore>`" in v


def test_hover_su_un_path_dentro_uno_stato():
    text = studio("g:\n    a:\n      base.volume: -6")
    v = _hover(text, "      base.volume: -6", 8)
    assert "`volume`" in v and "bounds" in v


def test_completion_dentro_uno_stato_propone_i_path():
    text = studio("griglia:\n    fitta:\n      ")
    doc = yamlpos.parse(text)
    riga = len(text.splitlines()) - 1
    labels = {i.label for i in completion.complete(doc, model.build(doc), riga, 6)}
    assert "base.distribution" in labels
    assert "axes.grain.duration.values" in labels
    assert "coppia" not in labels


def test_token_dei_path_dentro_uno_stato():
    text = studio("griglia:\n    fitta: {base.volume: -6}")
    doc = yamlpos.parse(text)
    data = semtokens.tokens(doc, model.build(doc))
    toks, line, col = {}, 0, 0
    for i in range(0, len(data), 5):
        dl, dc, _ln, tok, _ = data[i:i + 5]
        line += dl
        col = dc if dl else col + dc
        toks[(line, col)] = semtokens.TOKEN_TYPES[tok]
    rows = text.splitlines()
    assert toks[(rows.index("  griglia:"), 2)] == "type"
    assert toks[(rows.index("    fitta: {base.volume: -6}"), 12)] == "property"


# --- le tabelle del mirror ------------------------------------------------------

def test_vocabolario_ed_etichette_sono_quelli_del_runtime():
    fe = pytest.importorskip("granstudies.for_each")
    from glls import for_each as nostro

    assert nostro.GEN_VOCAB == fe._GEN_VOCAB
    assert nostro.DICT_MARKER_KEYS == fe._DICT_MARKER_KEYS
    for p in ("base.grain.duration", "axes.fill_factor.values", "axes.x.ramp",
              "stack.seed", "base.axes.x", "brano__s1.wav", "_a_"):
        assert nostro.axis_label(p) == fe._short(p)
        assert nostro.slug(p) == fe._slug(p)
