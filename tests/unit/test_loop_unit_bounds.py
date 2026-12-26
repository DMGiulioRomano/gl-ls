"""I bounds delle posizioni nel sample dipendono da ``loop_unit`` (gl-ls #54).

Sotto ``normalized`` il valore e' una frazione della durata del sample. Il
minimo di ``loop_dur`` (0.005 **secondi**) non le si puo' applicare: rifiutava
``0.003``, che su un file di 10 s sono 30 ms. Il tetto invece c'e', ed e' 1: la
fine del file, qualunque durata abbia.

La issue diceva «tieni solo i bound uguali a 0». Il codice di granstudies
(``bounds._sample_fraction_bounds``) e' andato oltre — pavimento 0 su tutte e
tre le chiavi, tetto 1 — e qui vale il codice. Per ``loop_dur`` lo zero e' fuori
(granstudies #106): 0.005 secondi sono piu' di zero su qualunque file.
"""
import pytest

from glls import diagnostics, engine_info as EI, hover, model, yamlpos

CHIAVI = ("loop_start", "loop_end", "loop_dur")
UNITA = (None, "seconds", "absolute", "normalized", "normalised")
VALORI = (-0.1, 0, 0.003, 0.5, 1, 1.0, 1.2, 40)


def asse(chiave, valore, unit="normalized", coda=""):
    u = f"  pointer: {{loop_unit: {unit}}}\n" if unit else ""
    return (f"study_id: s\nbase:\n  onset: 0\n  duration: 10\n  sample: c.wav\n{u}"
            f"axes:\n  pointer.{chiave}: {{baseline: 0.5, values: [{valore}]}}\n"
            + coda)


def base(righe, coda=""):
    return ("study_id: s\nbase:\n  onset: 0\n  duration: 10\n  sample: c.wav\n"
            f"  pointer: {{{righe}}}\naxes:\n  density: {{baseline: 1, values: [2]}}\n"
            + coda)


def fuori(text):
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    return [d for d in diagnostics.collect(doc, model.build(doc))
            if d.code == "out-of-bounds"]


@pytest.mark.parametrize("chiave, valore, rosso", [
    ("loop_dur", 0.003, False),       # il falso rosso della issue
    ("loop_dur", 0, True),            # sotto il minimo su qualunque file
    ("loop_dur", 0.0, True),
    ("loop_dur", 1, False),
    ("loop_start", 0, False),         # qui il minimo e' 0, ed e' ammesso
    ("loop_end", 0, False),
    ("start", 0, False),
    ("loop_dur", -0.1, True),
    ("loop_dur", 1.2, True),
    ("loop_start", -0.1, True),
    ("loop_start", 0.5, False),
    ("loop_end", 1, False),
    ("loop_end", 1.2, True),
    ("start", -0.1, True),
    ("start", 1.2, False),            # l'engine la riporta nel file col modulo
])
def test_sotto_normalized(chiave, valore, rosso):
    assert bool(fuori(asse(chiave, valore))) == rosso
    assert bool(fuori(base(f"loop_unit: normalized, {chiave}: {valore}"))) == rosso


@pytest.mark.parametrize("unit", [None, "seconds", "absolute"])
def test_in_secondi_non_cambia_niente(unit):
    assert fuori(asse("loop_dur", 0.003, unit))
    assert not fuori(asse("loop_end", 40, unit))


def test_fuori_vocabolario_nessun_confronto():
    """La chiave la rifiuta l'engine, e ha gia' la sua diagnostica."""
    assert not fuori(asse("loop_start", -0.1, "normalised"))


def test_il_messaggio_parla_di_frazioni():
    (d,) = fuori(asse("loop_end", 1.2))
    assert "[0, 1]" in d.message
    assert EI.NORMALIZED_POSITION_UNIT in d.message


def test_il_messaggio_dice_che_lo_zero_e_escluso():
    """``[0, 1]`` direbbe che zero e' dentro."""
    (d,) = fuori(asse("loop_dur", 0))
    assert "(0, 1]" in d.message
    (d,) = fuori(asse("loop_start", -0.1))
    assert "[0, 1]" in d.message


def test_lo_zero_in_secondi_resta_sotto_il_minimo_noto():
    (d,) = fuori(asse("loop_dur", 0, "seconds"))
    assert "[0.005, " in d.message


def test_vale_dentro_un_envelope():
    text = base("loop_unit: normalized, loop_dur: [[0, 0.003], [1, 0.4]]")
    assert not fuori(text)
    text = base("loop_unit: normalized, loop_dur: [[0, 0], [1, 0.4]]")
    assert len(fuori(text)) == 1
    text = base("loop_unit: normalized, loop_end: [[0, 0.5], [1, 1.4]]")
    assert len(fuori(text)) == 1
    text = base("loop_unit: normalized, loop_dur: [[[0, 0.003], [1, 2]], linear]")
    assert len(fuori(text)) == 1


# --- l'unita' in vigore e' quella dello stream ----------------------------------

@pytest.mark.parametrize("override", [
    "{base: {pointer: {loop_unit: normalized, loop_dur: 0.003}}}",
    "{base: {pointer: {loop_dur: 0.003}}, base.pointer.loop_unit: normalized}",
])
def test_lo_stream_dichiara_la_sua(override):
    assert not fuori(base("start: 0", f"streams:\n  a: {override}\n"))


def test_lo_stream_eredita_quella_del_documento():
    coda = "streams:\n  a: {base: {pointer: {loop_dur: 0.003}}}\n"
    assert not fuori(base("loop_unit: normalized", coda))
    coda = ("streams:\n  a: {base: {pointer: {loop_unit: seconds, "
            "loop_dur: 0.003}}}\n")
    assert len(fuori(base("loop_unit: normalized", coda))) == 1


def test_un_asse_si_legge_con_l_unita_di_ogni_stream():
    """L'asse sta nel documento, ma i suoi valori atterrano negli stream."""
    norm = "{base: {pointer: {loop_unit: normalized}}}"
    assert not fuori(asse("loop_dur", 0.003, None, f"streams:\n  a: {norm}\n"))
    due = f"streams:\n  a: {norm}\n  b: {{}}\n"
    assert len(fuori(asse("loop_dur", 0.003, None, due))) == 1


def test_i_valori_di_for_each():
    coda = "for_each:\n  base.pointer.loop_dur: [0.003, 1.4]\n"
    (d,) = fuori(base("loop_unit: normalized", coda))
    assert "[1]" in d.message


# --- hover, e il runtime ----------------------------------------------------------

def test_l_hover_dice_i_bounds_in_frazioni():
    text = base("loop_unit: normalized, loop_dur: 0.2")
    doc = yamlpos.parse(text)
    riga = next(i for i, r in enumerate(text.splitlines()) if "loop_dur" in r)
    v = hover.hover(doc, model.build(doc), riga,
                    text.splitlines()[riga].index("loop_dur") + 2).contents.value
    assert "(0, 1]" in v and EI.NORMALIZED_POSITION_UNIT in v
    assert "0.005" not in v


@pytest.mark.parametrize("unit", UNITA)
@pytest.mark.parametrize("chiave", CHIAVI)
def test_lo_stesso_verdetto_di_granstudies(chiave, unit):
    gs = pytest.importorskip("granstudies.bounds")
    path = f"pointer.{chiave}"
    for v in VALORI:
        loro = gs.violation(path, v, unit=unit) is not None
        assert bool(fuori(asse(chiave, v, unit))) == loro, (unit, v)
