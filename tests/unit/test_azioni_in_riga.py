"""Le azioni rispettano lo stile del blocco, a righe o in riga (gl-ls #71).

``pan: {baseline: 0, values: [0, 1]}`` e' una riga sola: togliere «la riga» di
una sua chiave toglie l'asse, e una riga nuova rientrata sotto non sta nelle
graffe. Come in ``test_fine_blocco`` si confronta il documento intero.
"""
import pytest

from glls import actions, diagnostics, model, yamlpos

from .test_actions import _full_range
from .test_fine_blocco import HEAD, STACK, URI, _fix


def _titoli(text):
    doc = yamlpos.parse(text)
    m = model.build(doc)
    return [a.title for a in actions.collect(doc, m, URI, _full_range(),
                                             diagnostics.collect(doc, m), {})]


# --- togliere una chiave ----------------------------------------------------

BASE = "study_id: x\nbase: {sample: a.wav, duration: 5}\n"


@pytest.mark.parametrize("prima, dopo", [
    pytest.param("{baseline: 0, values: [0, 1], n: 4, ramp: *r}",
                 "{baseline: 0, values: [0, 1], n: 4}", id="ultima-alias"),
    pytest.param("{baseline: 0, ramp: {start: 0, stop: 1, step: 1}, values: [0, 1]}",
                 "{baseline: 0, values: [0, 1]}", id="in-mezzo"),
    pytest.param("{ramp: {start: 0, stop: 1, step: 1}, baseline: 0, values: [0, 1]}",
                 "{baseline: 0, values: [0, 1]}", id="prima"),
    pytest.param("{baseline: 0, values: [0, 1], ramp: {start: 0, stop: 1, step: 1}, }",
                 "{baseline: 0, values: [0, 1], }", id="virgola-in-coda"),
    pytest.param("{\n    baseline: 0,\n    ramp: {start: 0, stop: 1, step: 1},\n"
                 "    values: [0, 1]\n  }",
                 "{\n    baseline: 0,\n    values: [0, 1]\n  }", id="su-piu-righe"),
])
def test_rimuovi_ramp_da_un_asse_in_riga(prima, dopo):
    """Il caso piu' serio: spariva l'asse intero, e lo YAML restava valido."""
    head = "_r: &r {start: 0, stop: 1, step: 1}\n" + BASE + "axes:\n"
    coda = "  # nota\n  density: {baseline: 20, values: [5, 20]}\n"
    out = _fix(head + f"  pan: {prima}\n" + coda, "Rimuovi 'ramp'")
    assert out == head + f"  pan: {dopo}\n" + coda


def test_rimuovi_da_uno_sweep_in_riga():
    text = HEAD + "sweep: {mode: discrete, orderings: [[density, pan]]}\n"
    assert (_fix(text, "Rimuovi 'orderings'")
            == HEAD + "sweep: {mode: discrete}\n")


def test_rimuovi_l_unica_chiave_lascia_le_graffe():
    text = HEAD + "sweep: {combine: true}  # nota\n"
    assert _fix(text, "Rimuovi 'combine'") == HEAD + "sweep: {}  # nota\n"


# --- aggiungere una chiave --------------------------------------------------

AXES = "axes:\n  density: {baseline: 20, values: [5, 20]}\n"
STACK_SEED = "stack: {seed: 1}\n"


@pytest.mark.parametrize("base, dopo", [
    pytest.param("base: {sample: a.wav}\n",
                 "base: {duration: 30, sample: a.wav}\n", id="in-riga"),
    pytest.param("base: {}\n", "base: {duration: 30}\n", id="graffe-vuote"),
    pytest.param("base:\n", "base:\n  duration: 30\n", id="vuota"),
    pytest.param("base:  # nota\n", "base:  # nota\n  duration: 30\n",
                 id="vuota-con-commento"),
    pytest.param("base: {\n  sample: a.wav\n}\n",
                 "base: {\n  duration: 30, sample: a.wav\n}\n",
                 id="su-piu-righe"),
    pytest.param("base:\n  sample: a.wav\n",
                 "base:\n  duration: 30\n  sample: a.wav\n", id="a-righe"),
])
def test_aggiungi_duration_a_base(base, dopo):
    text = "study_id: x\n" + base + AXES + STACK_SEED
    assert (_fix(text, "Aggiungi 'duration' a 'base:'")
            == "study_id: x\n" + dopo + AXES + STACK_SEED)


def test_aggiungi_duration_a_una_base_vuota_in_fondo():
    text = "study_id: x\n" + AXES + STACK_SEED + "base:"
    out = _fix(text, "Aggiungi 'duration' a 'base:'")
    assert out == text + "\n  duration: 30"


@pytest.mark.parametrize("base", ["base: null\n", "base: ~\n"])
def test_su_un_null_scritto_nessun_rimedio(base):
    """Una riga rientrata sotto ``base: null`` non e' YAML."""
    titoli = _titoli("study_id: x\n" + base + AXES + STACK_SEED)
    assert not [t for t in titoli if "duration" in t]


def test_un_alias_non_si_tocca():
    """Le righe sotto un alias sono dell'ancora, che serve anche altri."""
    text = ("_b: &b {sample: a.wav}\nstudy_id: x\nbase: *b\n" + AXES + STACK_SEED)
    assert not [t for t in _titoli(text) if "duration" in t]


def test_aggiungi_step_a_un_asse_su_piu_righe():
    head = BASE + "axes:\n"
    out = _fix(head + "  grain.envelope: {\n    values: [sinc]\n  }\n",
               "Aggiungi 'interpolation: step'")
    assert out == (head + "  grain.envelope: {\n    interpolation: step, "
                   "values: [sinc]\n  }\n")


def test_converti_gli_envelope_di_una_base_in_riga():
    text = "study_id: x\nbase: {duration: 5, volume: [[0, -6], [5, 0]]}\n"
    assert _fix(text, "time_mode: normalized") == (
        "study_id: x\nbase: {time_mode: normalized, duration: 5, "
        "volume: [[0, -6], [1, 0]]}\n")


# --- spostare duration: -----------------------------------------------------


@pytest.mark.parametrize("base, dopo", [
    ("base: {sample: a.wav}\n", "base: {duration: 20, sample: a.wav}\n"),
    ("base: {}\n", "base: {duration: 20}\n"),
    ("base:\n", "base:\n  duration: 20\n"),
])
@pytest.mark.parametrize("ordine", ["prima", "dopo"])
def test_sposta_duration_in_una_base_in_riga(base, dopo, ordine):
    top = "duration: 20\n"
    text = top + base if ordine == "prima" else base + top
    out = _fix("study_id: x\n" + text + "seed: 1\n", "base.duration")
    assert out == "study_id: x\n" + dopo + "seed: 1\n"


def test_non_sposta_duration_dove_ce_n_e_gia_una():
    """Verrebbe una chiave doppia: quale delle due vale lo sa chi le ha
    scritte."""
    text = "study_id: x\nduration: 20\nbase:\n  duration: 5\n"
    assert not [t for t in _titoli(text) if "Spostala" in t]


# --- camminata-X ------------------------------------------------------------


@pytest.mark.parametrize("walk, dopo", [
    ("{base: 1, range: 2}", "{unit: bpm, base: 60, range: 120}"),
    ("{seed: 3, base: 1}", "{seed: 3, unit: bpm, base: 60}"),
    ("{base: 1, unit: hz}", "{base: 60, unit: bpm}"),
    ("{unit: hz, <<: *r, base: 1}", "{unit: bpm, <<: *r, base: 60, range: 180}"),
])
def test_converti_una_camminata_in_riga(walk, dopo):
    head = "_r: &r {range: 3}\n" + STACK
    coda = "  pan: {base: 3, unit: bpm}\n"
    out = _fix(head + f"  density: {walk}\n" + coda, "'density' in unit: bpm")
    assert out == head + f"  density: {dopo}\n" + coda


def test_converti_una_banda_scritta_con_type_e_points():
    """Fra hz e bpm la forma resta quella: prima la richiesta sollevava, e con
    lei sparivano tutte le altre azioni."""
    text = STACK + ("  density:\n    unit: hz\n"
                    "    base: {type: linear, points: [[0, 1], [2, 3]]}\n")
    assert _fix(text, "'density' in unit: bpm") == STACK + (
        "  density:\n    unit: bpm\n"
        "    base: {type: linear, points: [[0, 60], [2, 180]]}\n")


def test_una_camminata_alias_non_riscrive_l_ancora():
    text = ("_w: &w {base: 1, unit: hz}\n" + STACK + "  density: *w\n")
    assert not [t for t in _titoli(text) if "'density'" in t]


def test_migra_al_modello_piatto_dentro_uno_stack_in_riga():
    out = _fix(HEAD + "stack: {density: {rand: {base: 20, range: 5}}, seed: 1}\n",
               "Migra al modello piatto")
    assert out == HEAD + "stack: {density: {base: 20, range: 5}, seed: 1}\n"
