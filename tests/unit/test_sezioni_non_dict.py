"""Una sezione dello ``study.yml`` che non e' un dict e' un errore (gl-ls #75).

Il runtime ferma lo studio (``study_spec.reject_non_dict_sections``,
granulation-studies#108): ``base: 0`` svuotava la sezione in silenzio. Qui si
chiede lo stesso verdetto sulla stessa riga, una sola segnalazione per
sezione, e il silenzio dove il runtime tace.
"""
import pathlib

import pytest
from lsprotocol import types

from glls import diagnostics, model, yamlpos

CODICI = {
    "base": "base-type",
    "axes": "axes-type",
    "sweep": "sweep-type",
    "stack": "stack-type",
    "versions": "versions-type",
    "percorso": "percorso-type",
    "let": "let-type",
    "streams": "streams-type",
    "spread": "spread-type",
    "gain_compensation": "gain-compensation-type",
}
#: Com'e' scritto nel file -> come lo legge YAML: 0, 6, [], poi gli altri tipi.
NON_DICT = ["0", "6", "[]", "[1]", "false", "''", "x", "2020-01-02"]

RADICE = {
    "study_id": "study_id: x\n",
    "base": "base: {sample: a.wav, duration: 5}\n",
    "axes": "axes: {density: {baseline: 5, values: [1, 2]}}\n",
}


def _studio(sezione=None, valore=None, coda=""):
    """Uno studio sano, con ``sezione`` (se c'e') scritta a ``valore``."""
    righe = {**RADICE}
    if sezione is not None:
        righe[sezione] = f"{sezione}: {valore}\n"
    return "".join(righe.values()) + coda


def _casi(valore):
    """nome -> (testo, inizio della riga che deve portare l'errore, codice)."""
    casi = {}
    for sezione, codice in CODICI.items():
        casi[f"radice, {sezione}"] = (
            _studio(sezione, valore), f"{sezione}:", codice)
        casi[f"stream, {sezione}"] = (
            _studio(coda=f"streams:\n  a: {{}}\n  b:\n    {sezione}: {valore}\n"),
            f"    {sezione}:", codice)
    grain = f"base:\n  sample: a.wav\n  duration: 5\n  grain: {valore}\n"
    casi["radice, base.grain"] = (
        RADICE["study_id"] + RADICE["axes"] + grain, "  grain:", "grain-type")
    casi["stream, base.grain"] = (
        _studio(coda=f"streams:\n  b:\n    base:\n      grain: {valore}\n"),
        "      grain:", "grain-type")
    casi["una entry di streams"] = (
        _studio(coda=f"streams:\n  a: {{}}\n  b: {valore}\n"), "  b:",
        "stream-type")
    casi["una entry di streams, dentro uno stream"] = (
        _studio(coda=f"streams:\n  a:\n    streams:\n      b: {valore}\n"),
        "      b:", "stream-type")
    return casi


NOMI = list(_casi("0"))


def _diags(testo):
    doc = yamlpos.parse(testo)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


def _di_sezione(testo):
    tipi = {*CODICI.values(), "grain-type", "stream-type"}
    return [d for d in _diags(testo) if d.code in tipi]


def _riga(testo, d):
    return testo.split("\n")[d.range.start.line]


# --- il verdetto --------------------------------------------------------------


@pytest.mark.parametrize("valore", NON_DICT)
@pytest.mark.parametrize("nome", NOMI)
def test_una_segnalazione_sulla_riga_della_sezione(nome, valore):
    testo, inizio, codice = _casi(valore)[nome]
    (d,) = _di_sezione(testo)
    assert d.code == codice
    assert d.severity == types.DiagnosticSeverity.Error
    assert _riga(testo, d).startswith(inizio)
    r = d.range
    assert (r.start.line, r.start.character) != (0, 0)
    chiave = _riga(testo, d)[r.start.character:r.end.character]
    assert chiave == inizio.strip(" :")


@pytest.mark.parametrize("vuoto", ["", "null", "~", "{}"])
@pytest.mark.parametrize("nome", NOMI)
def test_una_sezione_vuota_resta_valida(nome, vuoto):
    assert _di_sezione(_casi(vuoto)[nome][0]) == []


@pytest.mark.parametrize("valore", NON_DICT)
@pytest.mark.parametrize("dove", ["radice", "stream"])
def test_base_pointer_non_si_controlla(dove, valore):
    """Il motore accetta anche stringhe e liste, e il runtime non lo guarda."""
    testo = (RADICE["study_id"] + RADICE["axes"]
             + f"base: {{sample: a.wav, pointer: {valore}}}\n"
             if dove == "radice" else
             _studio(coda=f"streams:\n  a:\n    base: {{pointer: {valore}}}\n"))
    assert _di_sezione(testo) == []


def test_il_messaggio_dice_cosa_c_e_e_come_si_scrive():
    (d,) = _di_sezione(_studio("base", "0"))
    assert "'base'" in d.message and "trovato 0" in d.message
    assert "base: {sample:" in d.message


def test_un_valore_lungo_si_taglia_nel_messaggio():
    """``streams:`` scritto come lista, nella forma dei documenti dell'engine:
    il messaggio non si porta dietro tutto il brano."""
    voci = "".join(f"  - {{stream_id: s{i}, volume: -3}}\n" for i in range(40))
    (d,) = _di_sezione(_studio(coda="streams:\n" + voci))
    assert d.code == "streams-type"
    assert "trovato [{'stream_id': 's0'" in d.message
    assert len(d.message) < 250


def test_un_magazzino_privato_non_e_una_sezione():
    assert _di_sezione(_studio(coda="_tmpl: {base: 0, let: 6}\n")) == []


# --- la forma puntata, che il runtime vede dopo il merge ----------------------

PUNTATE = {
    "grain puntato": ("    base.grain: 0\n", "    base.grain:"),
    "grain puntato, poi un campo suo": (
        "    base.grain: 0\n    base.grain.duration: 0.1\n", None),
    "un campo suo, poi grain puntato": (
        "    base.grain.duration: 0.1\n    base.grain: 0\n", "    base.grain:"),
    "grain puntato vuoto": ("    base.grain:\n", None),
}


@pytest.mark.parametrize("caso", PUNTATE)
def test_grain_scritto_con_la_chiave_puntata(caso):
    corpo, inizio = PUNTATE[caso]
    testo = _studio(coda="streams:\n  a:\n" + corpo)
    trovate = _di_sezione(testo)
    assert [d.code for d in trovate] == (["grain-type"] if inizio else [])
    assert all(_riga(testo, d).startswith(inizio) for d in trovate)


def test_il_grain_del_documento_si_dice_una_volta_sola():
    """Ogni stream lo eredita, ma la riga da correggere e' una."""
    testo = (RADICE["study_id"] + RADICE["axes"]
             + "base: {sample: a.wav, grain: 0}\n"
             "streams: {a: {}, b: {}, c: {base: {grain: {duration: 0.1}}}}\n")
    assert [d.code for d in _di_sezione(testo)] == ["grain-type"]


def test_una_sezione_portata_da_una_merge_key():
    """Nel testo la chiave non c'e': la segnalazione va sul contenitore."""
    testo = _studio(coda="_t: &t {base: 0}\nstreams:\n  a:\n    <<: *t\n")
    (d,) = _di_sezione(testo)
    assert (d.code, _riga(testo, d)) == ("base-type", "  a:")


# --- una causa, una segnalazione ----------------------------------------------


def test_con_base_non_dict_la_durata_mancante_non_si_ripete():
    """``stack:`` senza durata la chiede in ``base:``, che e' gia' in errore
    sulla stessa riga."""
    testo = (RADICE["study_id"] + "base: 0\n"
             "axes: {density: {baseline: 5, base: 5}}\nstack: {density: {base: 5}}\n")
    assert [d.code for d in _diags(testo)] == ["base-type"]


# --- il confronto col runtime -------------------------------------------------


def _runtime(testo):
    """La riga (0-based) su cui il runtime ferma una sezione, o None."""
    pytest.importorskip("granstudies.study_spec")   # vuole anche numpy
    from granstudies import yaml_loc
    from granstudies.errors import SpecError
    from granstudies.study_spec import reject_non_dict_sections

    try:
        reject_non_dict_sections(*yaml_loc.loads(testo, source="study.yml"))
    except SpecError as e:
        return e.line - 1
    return None


@pytest.mark.parametrize("valore", [*NON_DICT, "", "{}"])
@pytest.mark.parametrize("nome", NOMI)
def test_il_runtime_da_la_stessa_risposta(nome, valore):
    testo = _casi(valore)[nome][0]
    righe = [d.range.start.line for d in _di_sezione(testo)]
    atteso = _runtime(testo)
    assert righe == ([] if atteso is None else [atteso])


def test_le_sezioni_controllate_sono_quelle_del_runtime():
    """Una sezione aggiunta di la' e non qui tornerebbe un falso verde."""
    study_spec = pytest.importorskip("granstudies.study_spec")
    assert set(diagnostics._SECTIONS) == set(study_spec._SECTIONS)
    assert set(CODICI) == set(study_spec._SECTIONS)


@pytest.mark.parametrize("caso", PUNTATE)
def test_il_runtime_da_la_stessa_risposta_sulle_puntate(caso):
    """``base.grain`` puntato diventa una sezione solo nel documento fuso."""
    pytest.importorskip("granstudies.study_spec")   # vuole anche numpy
    from granstudies import yaml_loc
    from granstudies.errors import SpecError
    from granstudies.study_spec import resolve_streams

    corpo, inizio = PUNTATE[caso]
    data, locs = yaml_loc.loads(_studio(coda="streams:\n  a:\n" + corpo),
                                source="study.yml")
    if inizio is None:
        resolve_streams(data, "s", locs)
    else:
        with pytest.raises(SpecError) as exc:
            resolve_streams(data, "s", locs)
        assert exc.value.key == ("base", "grain")


def test_nessuno_studio_vero_ha_una_sezione_da_segnalare():
    granstudies = pytest.importorskip("granstudies")
    repo = pathlib.Path(granstudies.__file__).parents[2]
    studi = sorted(repo.glob("studies/*/study.yml"))
    if not studi:
        pytest.skip("granstudies installato senza i suoi studi")
    for path in studi:
        assert _di_sezione(path.read_text(encoding="utf-8")) == [], path
