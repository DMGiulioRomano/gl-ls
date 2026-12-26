"""Gli assi il cui dominio si enumera (gl-ls #56, #58; #50 e' il doppione della
prima).

``grain.envelope`` e' un asse **categoriale**: i valori sono nomi di finestra,
non numeri. ``grain.read_direction`` e' **discreto**: i valori sono numeri, ma
di un insieme (-1 e 1) e non dell'intervallo fra i due. In granstudies le regole
comuni stanno in ``study_spec`` (dominio, generatore, ``interpolation: step``);
``envelope_sweep`` e ``stack`` fermano solo il categoriale, perche' un numero
nel tempo l'engine lo legge.

``CASI`` porta il verdetto del runtime accanto a ogni studio, e
``test_il_runtime_da_lo_stesso_verdetto`` lo richiede al runtime stesso quando
e' importabile.
"""
import pytest
import yaml

from glls import (actions, completion, diagnostics, engine_info as EI, hover,
                  model, yamlpos)

TESTA = """study_id: s
seed: 1
samples_dir: samples
base:
  onset: 0
  duration: 10
  sample: corpus.wav
"""

OK = None


def assi(corpo, coda=""):
    """Uno studio con gli assi dati, una riga per asse."""
    righe = "".join(f"  {r}\n" for r in corpo.splitlines())
    return f"{TESTA}axes:\n{righe}{coda}"


FIN = "grain.envelope: {values: [hanning, expodec], interpolation: step}"
UNA = "grain.envelope: {values: [expodec], interpolation: step}"
DEN = "density: {baseline: 20, values: [5, 50]}"

# (nome, studio, codice della diagnostica attesa — None = il runtime lo accetta)
CATEGORIALE = [
    ("nomi", assi(FIN), OK),
    ("alias-del-catalogo",
     assi("grain.envelope: {values: [triangle, sinc], interpolation: step}"), OK),
    ("alias-dell-asse",
     assi("finestra: {path: grain.envelope, values: [sinc], interpolation: step}"),
     OK),
    ("baseline",
     assi("grain.envelope: {baseline: sinc, values: [expodec], interpolation: step}"),
     OK),
    ("step-ereditato",
     assi("interpolation: step\ngrain.envelope: {values: [expodec]}"), OK),
    # il dominio
    ("fuori-catalogo",
     assi("grain.envelope: {values: [hanning, expodek], interpolation: step}"),
     "axis-domain"),
    ("all", assi("grain.envelope: {values: [all], interpolation: step}"),
     "axis-domain"),
    ("numero", assi("grain.envelope: {values: [0.5], interpolation: step}"),
     "axis-domain"),
    ("expr", assi("grain.envelope: {values: [{expr: '1'}], interpolation: step}"),
     "axis-domain"),
    ("lista", assi("grain.envelope: {values: [[sinc]], interpolation: step}"),
     "axis-domain"),
    ("baseline-fuori",
     assi("grain.envelope: {baseline: 0, values: [sinc], interpolation: step}"),
     "axis-domain"),
    ("fuori-catalogo-con-alias",
     assi("finestra: {path: grain.envelope, values: [x], interpolation: step}"),
     "axis-domain"),
    # il generatore
    ("stringa-nuda",
     assi("grain.envelope: {values: expodec, interpolation: step}"),
     "axis-enumerates"),
    ("rampa", assi("grain.envelope: {ramp: {start: hanning, stop: sinc, step: 1}, "
                   "interpolation: step}"), "axis-enumerates"),
    ("banda", assi("grain.envelope: {base: 0, range: 1, n: 3, interpolation: step}"),
     "axis-enumerates"),
    ("banda-senza-n",
     assi("grain.envelope: {base: 0, range: 1, interpolation: step}"),
     "axis-enumerates"),
    # l'interpolazione
    ("default-linear", assi("grain.envelope: {values: [sinc]}"),
     "axis-interpolation"),
    ("cubic-sull-asse",
     assi("grain.envelope: {values: [sinc], interpolation: cubic}"),
     "axis-interpolation"),
    ("linear-ereditato",
     assi("interpolation: linear\ngrain.envelope: {values: [sinc]}"),
     "axis-interpolation"),
    # sweep envelope: un asse categoriale non si muove
    ("envelope-mosso", assi(FIN, "sweep: {mode: envelope}\n"), "axis-not-moved"),
    ("both-mosso", assi(FIN, "sweep: {mode: both, orders: [1]}\n"),
     "axis-not-moved"),
    ("un-valore-solo-e-mosso-lo-stesso",
     assi(UNA, "sweep: {mode: envelope}\n"), "axis-not-moved"),
    ("ordine-zero", assi(FIN, "sweep: {mode: envelope, orders: [0]}\n"), OK),
    ("discrete", assi(FIN, "sweep: {mode: discrete}\n"), OK),
    ("ordering-che-lo-muove",
     assi(f"{FIN}\n{DEN}",
          "sweep: {mode: envelope, orderings: [[density, grain.envelope]]}\n"),
     "axis-not-moved"),
    ("ordering-che-lo-lascia-fermo",
     assi(f"{FIN}\n{DEN}\npan: {{values: [0, 90]}}",
          "sweep: {mode: envelope, orderings: [[density, pan]]}\n"), OK),
    # stack: un nome per stream
    ("stack-un-nome", assi(UNA, "stack: {}\n"), OK),
    ("stack-due-nomi", assi(FIN, "stack: {}\n"), "axis-one-per-stream"),
    ("camminata", assi(UNA, "stack: {grain.envelope: {base: 1}}\n"),
     "n-ownership"),
    # il documento che conta e' quello fuso per stream
    ("un-nome-per-stream",
     assi("grain.envelope: {values: [hanning, sinc], interpolation: step}",
          "stack: {}\nstreams:\n  a: {axes.grain.envelope.values: [sinc]}\n"
          "  b: {axes: {grain.envelope: {values: [expodec]}}}\n"), OK),
    ("lo-step-lo-porta-lo-stream",
     assi("grain.envelope: {values: [sinc]}",
          "streams:\n  a: {axes.grain.envelope.interpolation: step}\n"
          "  b: {axes.interpolation: step}\n"), OK),
    ("uno-stream-ne-ha-due",
     assi(UNA, "stack: {}\nstreams:\n  a: {}\n"
               "  b: {axes.grain.envelope.values: [sinc, hanning]}\n"),
     "axis-one-per-stream"),
    ("stack-di-uno-stream",
     assi(FIN, "streams:\n  a: {}\n  b: {stack: {}}\n"), "axis-one-per-stream"),
    ("refuso-nello-stream",
     assi(UNA, "streams:\n  a: {axes.grain.envelope.values: [sink]}\n"),
     "axis-domain"),
    ("il-generatore-dello-stream-rimpiazza",
     assi("grain.envelope: {ramp: {start: 0, stop: 1, step: 1}, interpolation: step}",
          "streams:\n  a: {axes.grain.envelope.values: [sinc]}\n"), OK),
    ("lo-stream-passa-a-envelope",
     assi(FIN, "streams:\n  a: {}\n  b: {sweep: {mode: envelope}}\n"),
     "axis-not-moved"),
    # uno spread spegne lo sweep dei suoi generati, e porta un nome per voce
    ("spread-nomi",
     assi(FIN, "stack: {}\nsweep: {mode: envelope}\nstreams:\n  v:\n"
               "    spread:\n      over:\n        axes.grain.envelope.values:\n"
               "          values: [[sinc], [hanning]]\n"), OK),
    ("spread-e-stack",
     assi(FIN, "stack: {}\nstreams:\n  v:\n    spread:\n      n: 2\n"
               "      over:\n        base.volume: {values: [0, -6]}\n"),
     "axis-one-per-stream"),
    ("spread-e-sweep",
     assi(FIN, "sweep: {mode: envelope}\nstreams:\n  v:\n    spread:\n"
               "      n: 2\n      over:\n"
               "        base.volume: {values: [0, -6]}\n"), OK),
    ("ritocco-di-un-generato",
     assi(FIN, "sweep: {mode: envelope}\nstreams:\n  v:\n    spread:\n"
               "      n: 2\n      over:\n"
               "        base.volume: {values: [0, -6]}\n"
               "  v_2: {base.pan: 30}\n"), OK),
]

RD = "grain.read_direction: {baseline: 1, values: [-1, 1], interpolation: step}"


def verso(**kw):
    """L'asse ``grain.read_direction`` con le chiavi date, in forma flow."""
    cfg = {"baseline": "1", "interpolation": "step", **kw}
    return ("grain.read_direction: {"
            + ", ".join(f"{k}: {v}" for k, v in cfg.items() if v) + "}")


DISCRETO = [
    ("verso", assi(RD), OK),
    ("verso-float", assi(verso(values="[-1.0, 1.0]")), OK),
    ("verso-un-valore", assi(verso(values="[-1]")), OK),
    ("verso-alias",
     assi("v: {path: grain.read_direction, baseline: 1, values: [-1], "
          "interpolation: step}"), OK),
    # dentro i bounds e fuori dall'insieme: l'intervallo li ammetteva
    ("verso-zero", assi(verso(values="[-1, 0, 1]")), "axis-domain"),
    ("verso-intermedio", assi(verso(values="[-1, 0.3]")), "axis-domain"),
    ("verso-baseline", assi(verso(baseline="0.5", values="[-1, 1]")),
     "axis-domain"),
    # fuori da tutti e due: una diagnostica sola
    ("verso-fuori-bounds", assi(verso(values="[5]")), "axis-domain"),
    ("verso-true", assi(verso(values="[true]")), "axis-domain"),
    ("verso-stringa", assi(verso(values="['1']")), "axis-domain"),
    ("verso-expr", assi(verso(values="[{expr: '1'}]")), "axis-domain"),
    ("verso-alias-fuori",
     assi("v: {path: grain.read_direction, baseline: 1, values: [0], "
          "interpolation: step}"), "axis-domain"),
    ("verso-senza-baseline", assi(verso(baseline="", values="[-1, 1]")),
     "baseline-required"),
    # si enumera, non si genera
    ("verso-rampa", assi(verso(ramp="{start: -1, stop: 1, step: 0.5}")),
     "axis-enumerates"),
    ("verso-rampa-che-cade-sull-insieme",
     assi(verso(ramp="{start: -1, stop: 1, step: 2}")), "axis-enumerates"),
    ("verso-banda", assi(verso(base="-1", range="2", n="4")), "axis-enumerates"),
    ("verso-banda-della-camminata",
     assi(verso(base="-1", range="2"),
          "stack: {grain.read_direction: {base: 1}}\n"), "axis-enumerates"),
    ("verso-scalare", assi(verso(values="-1")), "axis-enumerates"),
    # l'interpolazione
    ("verso-default-linear", assi(verso(values="[-1, 1]", interpolation="")),
     "axis-interpolation"),
    ("verso-linear", assi(verso(values="[-1, 1]", interpolation="linear")),
     "axis-interpolation"),
    ("verso-linear-ereditato",
     assi("interpolation: linear\n" + verso(values="[-1, 1]", interpolation="")),
     "axis-interpolation"),
    ("verso-step-ereditato",
     assi("interpolation: step\n" + verso(values="[-1, 1]", interpolation="")), OK),
    # a differenza di un nome, un verso si muove
    ("verso-in-envelope", assi(RD, "sweep: {mode: envelope}\n"), OK),
    ("verso-in-both", assi(f"{RD}\n{DEN}", "sweep: {mode: both}\n"), OK),
    ("verso-in-stack", assi(RD, "stack: {}\n"), OK),
    ("verso-camminata",
     assi(RD, "stack: {grain.read_direction: {base: 1}}\n"), "n-ownership"),
    ("verso-camminata-tolta-dallo-stream",
     assi(RD, "stack: {grain.read_direction: {base: 1}}\nstreams:\n"
              "  a: {stack.grain.read_direction: null}\n"), OK),
]

CASI = CATEGORIALE + DISCRETO


def diags_of(text):
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


@pytest.mark.parametrize("text, codice", [c[1:] for c in CASI],
                         ids=[c[0] for c in CASI])
def test_il_verdetto_su_ogni_forma(text, codice):
    got = diags_of(text)
    assert [d.code for d in got] == ([codice] if codice else []), \
        [d.message for d in got]


@pytest.mark.parametrize("text, codice", [c[1:] for c in CASI],
                         ids=[c[0] for c in CASI])
def test_il_runtime_da_lo_stesso_verdetto(text, codice):
    """Parse, varianti dello sweep e costruzione dello stack: i tre posti in
    cui granstudies ferma un asse enumerato."""
    for modulo in ("numpy", "soundfile"):
        pytest.importorskip(modulo, reason="lo sweep di granstudies lo importa")
    study_spec = pytest.importorskip("granstudies.study_spec")
    from granstudies.envelope_sweep import generate_envelope_variants
    from granstudies.stack import build_stack_stream

    data = yaml.safe_load(text)

    def tutto():
        for spec in study_spec.resolve_streams(data):
            if spec.mode != "discrete":
                generate_envelope_variants(spec)
            if spec.stack is not None:
                build_stack_stream(spec)

    if codice is None:
        tutto()
    else:
        # TypeError: ``values: -1`` senza lista il runtime non lo spiega, ma
        # si ferma li' (``list(-1)`` in ``y_generator``)
        with pytest.raises((ValueError, TypeError)):
            tutto()


# --- dove cade, e cosa propone -------------------------------------------------

def _testo_a(text, d):
    r = d.range
    return text.splitlines()[r.start.line][r.start.character:r.end.character]


def _una(text):
    (d,) = diags_of(text)
    return d


def test_il_nome_sbagliato_ha_la_sua_riga_e_il_suo_rimedio():
    text = assi("grain.envelope: {values: [hanning, expodek], interpolation: step}")
    d = _una(text)
    assert _testo_a(text, d) == "expodek"
    assert d.data["fix"] == {"kind": "rename-value", "new": "expodec"}


def test_all_non_e_un_nome_di_un_asse_ma_lo_resta_in_base():
    d = _una(assi("grain.envelope: {values: [all], interpolation: step}"))
    assert "'all'" in d.message and "expodec" in d.message
    text = assi(DEN).replace("  sample:", "  grain: {envelope: all}\n  sample:")
    assert diags_of(text) == []


@pytest.mark.parametrize("corpo, dove", [
    ("grain.envelope: {values: [sinc], interpolation: cubic}", "cubic"),
    ("interpolation: linear\ngrain.envelope: {values: [sinc]}", "linear"),
    ("grain.envelope: {values: [sinc]}", "grain.envelope"),
])
def test_l_interpolazione_e_segnata_dove_e_scritta(corpo, dove):
    text = assi(corpo)
    assert _testo_a(text, _una(text)) == dove


def test_lo_step_ereditato_si_corregge_sull_asse_non_per_tutti():
    """``axes.interpolation`` vale anche per gli assi numerici: il quick fix
    aggiunge la chiave all'asse, non riscrive quella condivisa."""
    text = assi("interpolation: linear\ngrain.envelope:\n  values: [sinc]")
    d = _una(text)
    doc = yamlpos.parse(text)
    (a,) = actions.quickfixes(doc, "file:///s.yml", [d])
    (edit,) = a.edit.changes["file:///s.yml"]
    righe = text.splitlines()
    righe.insert(edit.range.start.line, edit.new_text.rstrip("\n"))
    assert diags_of("\n".join(righe) + "\n") == []


def test_values_senza_lista_propone_la_lista():
    text = assi("grain.envelope: {values: expodec, interpolation: step}")
    d = _una(text)
    assert _testo_a(text, d) == "expodec"
    assert d.data["fix"] == {"kind": "rename-value", "new": "[expodec]"}


@pytest.mark.parametrize("asse, nome", [(UNA, "grain.envelope"),
                                        (RD, "grain.read_direction")])
def test_la_camminata_non_rimanda_alla_banda(asse, nome):
    """Su un asse enumerato la banda e' vietata: suggerirla sposterebbe
    l'errore invece di toglierlo."""
    text = assi(asse, f"stack: {{{nome}: {{base: 1}}}}\n")
    d = _una(text)
    assert _testo_a(text, d) == nome
    assert "banda" not in d.message and f"stack.{nome}" in d.message


def test_il_verso_dice_l_insieme_e_non_l_intervallo():
    text = assi(verso(values="[-1, 0.3]"))
    d = _una(text)
    assert _testo_a(text, d) == "0.3"
    assert "-1, 1" in d.message and "[-1, 1]" not in d.message
    d = _una(assi(verso(ramp="{start: -1, stop: 1, step: 2}")))
    assert "values: [-1, 1]" in d.message


def test_il_rilievo_di_uno_stream_lo_nomina_e_sta_nel_suo_blocco():
    text = assi(UNA, "stack: {}\nstreams:\n  a: {}\n"
                     "  b:\n    axes.grain.envelope.values: [sinc, hanning]\n")
    d = _una(text)
    assert "'b'" in d.message and "'a'" not in d.message
    assert d.range.start.line == text.splitlines().index(
        "    axes.grain.envelope.values: [sinc, hanning]")


def test_un_difetto_del_documento_non_si_ripete_per_ogni_stream():
    text = assi("grain.envelope: {values: [sink], interpolation: step}",
                "streams:\n  a: {}\n  b: {}\n  c: {}\n")
    assert len(diags_of(text)) == 1


def test_un_asse_numerico_resta_strutturale():
    d = _una(assi("density: {baseline: 20, values: [hanning]}"))
    assert d.code == "structural-slot"


# --- completion e hover ---------------------------------------------------------

def _labels(text, riga, col=None):
    doc = yamlpos.parse(text)
    i = text.splitlines().index(riga)
    return {x.label for x in completion.complete(
        doc, model.build(doc), i, len(riga) if col is None else col)}


@pytest.mark.parametrize("riga", [
    "    values: [", "    values: [hanning, ", "    baseline: ", "      - ",
])
@pytest.mark.parametrize("asse", ["grain.envelope:", "finestra:"])
def test_completion_dei_nomi_di_finestra(riga, asse):
    corpo = f"{asse}\n"
    if asse == "finestra:":
        corpo += "  path: grain.envelope\n"
    corpo += "  interpolation: step\n"
    if riga.strip() == "-":
        corpo += "  values:\n"
    labels = _labels(assi(corpo) + riga + "\n", riga)
    assert {"hanning", "expodec", "triangle"} <= labels
    assert "all" not in labels


@pytest.mark.parametrize("riga", ["    values: [", "    baseline: "])
def test_completion_dei_due_versi(riga):
    text = assi("grain.read_direction:\n  interpolation: step") + riga + "\n"
    assert _labels(text, riga) == {"-1", "1"}


def test_hover_del_verso():
    text = assi(RD)
    doc = yamlpos.parse(text)
    v = hover.hover(doc, model.build(doc), text.splitlines().index("  " + RD),
                    4).contents.value
    assert "discreto" in v and "`-1`" in v and "`1`" in v
    assert "un nome per stream" not in v


def test_completion_su_un_asse_numerico_tace():
    text = assi("density:\n  baseline: 1") + "    values: [\n"
    assert "hanning" not in _labels(text, "    values: [")


def test_completion_della_finestra_in_base():
    """L'altra meta' della richiesta di #50: li' ``all`` e' un nome valido."""
    text = TESTA + "  grain:\n    envelope: \naxes:\n  density: {values: [1]}\n"
    assert {"hanning", "all"} <= _labels(text, "    envelope: ")


def test_hover_dice_il_dominio():
    text = assi(FIN)
    doc = yamlpos.parse(text)
    riga = text.splitlines().index("  " + FIN)
    m = model.build(doc)
    v = hover.hover(doc, m, riga, 4).contents.value
    assert "categoriale" in v and "`expodec`" in v and "`all`" not in v
    assert "interpolation: step" in v
    v = hover.hover(doc, m, riga, FIN.index("expodec") + 3).contents.value
    assert EI.WINDOWS["expodec"] in v
