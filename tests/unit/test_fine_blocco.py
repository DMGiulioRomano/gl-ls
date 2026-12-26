"""La fine di un blocco e' dove finisce il testo del valore (gl-ls #71).

Il mark di fine che YAML da' a una collezione a blocco cade sull'inizio del
token **seguente**: la chiave dopo, qualunque colonna abbia, oltre le righe
vuote e i commenti in mezzo. Chi toglie o riscrive un blocco fino a quel mark
si porta via anche loro.

Ogni test applica la modifica e confronta il documento **intero**: la perdita
piu' subdola (``combine: true`` che sparisce, un asse che confluisce nel
precedente) lascia uno YAML che si legge benissimo.
"""
import pytest

from glls import actions, diagnostics, model, yamlpos

from .test_actions import _apply, _full_range

URI = "file:///t.yml"

HEAD = """study_id: x
base: {sample: a.wav, duration: 5}
axes:
  density: {baseline: 20, values: [5, 20]}
  pan: {baseline: 0, values: [0, 1]}
"""


def _fix(text, title):
    """Il documento dopo l'azione il cui titolo contiene ``title``."""
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    m = model.build(doc)
    acts = [a for a in actions.collect(doc, m, URI, _full_range(),
                                       diagnostics.collect(doc, m), {})
            if title in a.title]
    assert len(acts) == 1, [a.title for a in acts]
    edits = acts[0].edit.changes[URI]
    for e in edits:
        start, end = e.range.start, e.range.end
        assert (start.line, start.character) <= (end.line, end.character)
    out = _apply(text, edits)
    after = yamlpos.parse(out)
    assert after.syntax_error is None, out
    assert after.duplicates == [], out
    return out


# Che cosa viene dopo il blocco, dentro lo stesso genitore o fuori.
CODE = {
    "chiave": "  {next}\n",
    "riga-vuota": "\n  {next}\n",
    "commento": "  # nota sulla chiave dopo\n  {next}\n",
    "vuota-e-commento": "\n  # nota\n\n  {next}\n",
    "commento-a-colonna-0": "# nota\n  {next}\n",
    "fuori-dal-genitore": "\n# nota sul blocco dopo\n_note: 1\n",
    "fondo": "",
    "fondo-con-commento": "\n# fine\n",
}


def _code(next_key):
    return [pytest.param(t.format(next=next_key), id=n)
            for n, t in CODE.items()]


# --- Rimuovi 'orders' -------------------------------------------------------

ORDERS_HEAD = HEAD + """sweep:
  mode: envelope
"""
ORDERINGS = """orderings:
    - [density, pan]
    - [pan, density]"""

ORDERS = [
    pytest.param("  orders:\n    - 2\n", id="blocco"),
    pytest.param("  orders:\n  - 2\n", id="blocco-non-rientrato"),
    pytest.param("  orders:\n    - 2  # solo coppie\n", id="commento-in-coda"),
    pytest.param("  orders: [2]\n", id="in-riga"),
    pytest.param("  orders: [\n    2,\n  ]\n", id="flow-su-piu-righe"),
]


@pytest.mark.parametrize("orders", ORDERS)
@pytest.mark.parametrize("coda", _code("plateau: 5"))
def test_rimuovi_orders(orders, coda):
    head = ORDERS_HEAD + f"  {ORDERINGS}\n"
    assert _fix(head + orders + coda, "Rimuovi 'orders'") == head + coda


@pytest.mark.parametrize("orders", ORDERS)
def test_rimuovi_orders_lascia_gli_orderings(orders):
    """Il caso della issue: la chiave persa era proprio ``orderings:``."""
    coda = f"  {ORDERINGS}\n"
    out = _fix(ORDERS_HEAD + orders + coda, "Rimuovi 'orders'")
    assert out == ORDERS_HEAD + coda


def test_rimuovi_orders_in_fondo_senza_a_capo():
    head = ORDERS_HEAD + f"  {ORDERINGS}\n"
    assert _fix(head + "  orders:\n    - 2", "Rimuovi 'orders'") == head


# --- Rimuovi 'orderings' ----------------------------------------------------

DISCRETE = HEAD + "sweep:\n  mode: discrete\n"


@pytest.mark.parametrize("orderings", [
    pytest.param("  orderings:\n    - [density, pan]\n", id="blocco"),
    pytest.param("  orderings:\n    -\n      - density\n      - pan\n",
                 id="blocco-annidato"),
    pytest.param("  orderings: [[density, pan]]\n", id="in-riga"),
])
@pytest.mark.parametrize("coda", _code("combine: true"))
def test_rimuovi_orderings(orderings, coda):
    out = _fix(DISCRETE + orderings + coda, "Rimuovi 'orderings'")
    assert out == DISCRETE + coda


def test_rimuovi_orderings_in_fondo_senza_a_capo():
    text = DISCRETE + "  orderings:\n    - [density, pan]"
    assert _fix(text, "Rimuovi 'orderings'") == DISCRETE


@pytest.mark.parametrize("orderings", [
    pytest.param("  orderings: *o\n", id="alias"),
    pytest.param("  orderings:\n    *o\n", id="alias-a-capo"),
    pytest.param("  orderings:\n    - [pan, density]\n    - *a\n",
                 id="alias-ultimo-elemento"),
])
def test_rimuovi_orderings_scritti_con_un_alias(orderings):
    """Il nodo di un alias e' quello dell'ancora, col suo posto nel testo: la
    fine del valore non e' li', e prima l'intervallo usciva rovesciato."""
    head = "_o: &o\n  - &a [density, pan]\n" + DISCRETE
    coda = "  combine: true\n"
    out = _fix(head + orderings + coda, "Rimuovi 'orderings'")
    assert out == head + coda


# --- Migra al modello piatto ------------------------------------------------

STACK = HEAD + "stack:\n"
FLAT = "  density:\n    base: 20\n    range: 5\n"


@pytest.mark.parametrize("wrapper", [
    pytest.param("  density:\n    rand:\n      base: 20\n      range: 5\n",
                 id="blocco"),
    pytest.param("  density:\n    rand: {base: 20, range: 5}\n",
                 id="wrapper-in-riga"),
    pytest.param("  density: {rand: {base: 20, range: 5}}\n", id="in-riga"),
])
@pytest.mark.parametrize("coda", _code("pan:\n    base: 3\n    range: 1"))
def test_migra_al_modello_piatto(wrapper, coda):
    out = _fix(STACK + wrapper + coda, "Migra al modello piatto")
    assert out == STACK + FLAT + coda


def test_migra_al_modello_piatto_in_fondo_senza_a_capo():
    text = STACK + "  density:\n    rand:\n      base: 20\n      range: 5"
    assert _fix(text, "Migra al modello piatto") == STACK + FLAT


# --- Conversione della banda ------------------------------------------------


@pytest.mark.parametrize("coda", _code("pan: {base: 3, unit: bpm}"))
def test_converti_una_banda_scritta_a_blocco(coda):
    """``base`` e ``range`` si riscrivono in riga: il valore vecchio finisce
    all'ultimo punto, non sulla chiave dopo, che gli si incollava."""
    text = STACK + """  density:
    unit: hz
    base:
      - [0, 1]
      - [1, 2]
    # la larghezza
    range:
      - [0, 3]
      - [1, 4]
"""
    out = _fix(text + coda, "'density' in unit: bpm")
    assert out == STACK + """  density:
    unit: bpm
    base:
      [[0, 60], [1, 120]]
    # la larghezza
    range:
      [[0, 180], [1, 240]]
""" + coda


# ``range`` arriva da un merge: c'e' nei dati ma non nel blocco, e la
# conversione lo scrive dopo ``base``.
MERGED = "_r: &r {range: 3}\n" + STACK + "  density:\n    <<: *r\n    unit: hz\n"
MERGED_BPM = MERGED.replace("unit: hz", "unit: bpm")


@pytest.mark.parametrize("base, base_bpm", [
    pytest.param("    base: 1\n", "    base: 60\n", id="in-riga"),
    pytest.param("    base: 1  # al secondo\n", "    base: 60  # al secondo\n",
                 id="in-riga-con-commento"),
    pytest.param("    base:\n      - [0, 1]\n      - [1, 2]\n",
                 "    base:\n      [[0, 60], [1, 120]]\n", id="blocco"),
])
@pytest.mark.parametrize("coda", _code("pan: {base: 3, unit: bpm}")
                         + [pytest.param("    distribution: 0.5\n",
                                         id="chiave-della-banda")])
def test_converti_una_banda_col_range_ereditato(base, base_bpm, coda):
    out = _fix(MERGED + base + coda, "'density' in unit: bpm")
    assert out == MERGED_BPM + base_bpm + "    range: 180\n" + coda


def test_converti_una_banda_col_range_ereditato_in_fondo_senza_a_capo():
    out = _fix(MERGED + "    base: 1", "'density' in unit: bpm")
    assert out == MERGED_BPM + "    base: 60\n    range: 180"


def test_converti_una_banda_scritta_con_un_alias_non_tocca_l_ancora():
    head = "_b: &b [[0, 1], [1, 2]]\n" + STACK
    out = _fix(head + "  density:\n    base: *b\n    unit: hz\n",
               "'density' in unit: bpm")
    assert out == (head + "  density:\n    base: [[0, 60], [1, 120]]\n"
                   "    unit: bpm\n")


# --- Spostamento di duration: -----------------------------------------------


@pytest.mark.parametrize("duration", [
    pytest.param("duration: 20\n", id="in-riga"),
    pytest.param("duration:\n  20\n", id="a-capo"),
])
@pytest.mark.parametrize("prima_di_base", ["", "\n", "# nota\n", "\n# nota\n"])
def test_sposta_duration(duration, prima_di_base):
    out = _fix("study_id: x\n" + duration + prima_di_base
               + "base:\n  sample: a.wav\n", "base.duration")
    assert out == ("study_id: x\n" + prima_di_base
                   + "base:\n  duration: 20\n  sample: a.wav\n")


@pytest.mark.parametrize("a_capo", ["\n", ""])
def test_sposta_duration_in_fondo(a_capo):
    out = _fix("study_id: x\nbase:\n  sample: a.wav\nduration: 20" + a_capo,
               "base.duration")
    assert out == "study_id: x\nbase:\n  duration: 20\n  sample: a.wav\n"


def test_sposta_una_duration_scritta_con_un_alias():
    out = _fix("_d: &d 20\nstudy_id: x\nduration: *d\nbase:\n  sample: a.wav\n",
               "base.duration")
    assert out == ("_d: &d 20\nstudy_id: x\n"
                   "base:\n  duration: 20\n  sample: a.wav\n")


# --- written_span -----------------------------------------------------------


@pytest.mark.parametrize("value, end", [
    ("k:\n    - 1\n    - 2\n\n  z: 0\n", (3, 7)),
    ("k:\n    a: 1\n    b:\n  z: 0\n", (3, 6)),        # l'ultimo e' vuoto
    ("k:\n  z: 0\n", (1, 4)),                          # vuota
    ("k: 'a # b'  # c\n  z: 0\n", (1, 12)),
    ("k: |\n    a\n    # testo\n  z: 0\n", (4, 0)),    # non e' un commento
])
def test_written_span_finisce_col_testo(value, end):
    doc = yamlpos.parse("r:\n  " + value)
    span = doc.written_span(doc.entry(("r", "k")))
    assert (span.end_line, span.end_col) == end
