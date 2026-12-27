"""I guard di forma degli envelope, sotto ogni chiave di ``base:`` e nelle
manopole dello studio (PGE #211 e #288; gl-ls #53 e #59).

Lo stesso corpo malformato risponde uguale dovunque sia scritto: e' il
contratto del motore (``tests/core/test_stream_guard_di_forma.py``), e la
manopola ci passa perche' il runtime di studio la espande con quel builder.
Qui le attese sono scritte a mano, e girano senza motore; il confronto col
motore vero sta in ``test_forma_envelope_motore.py``.
"""
import pytest
import yaml
from lsprotocol import types

from glls import diagnostics, model, yamlpos

ERRORE = types.DiagnosticSeverity.Error


def flow(v):
    return yaml.safe_dump([v], default_flow_style=True, width=10_000).strip()[1:-1]


def errori(testo):
    doc = yamlpos.parse(testo)
    assert doc.syntax_error is None, testo
    return [d for d in diagnostics.collect(doc, model.build(doc))
            if d.severity == ERRORE]


def studio(base, resto=""):
    """Uno studio col blocco ``base:`` dato, un dict."""
    blocco = {"onset": 0, "duration": 2, "sample": "c.wav", **base}
    return (f"study_id: t\nbase: {flow(blocco)}\n"
            "axes:\n  pan:\n    baseline: 0\n    values: [10, 30]\n" + resto)


# chiave -> (dove si scrive il corpo, una y legale, l'interp ammessa)
CHIAVI = {
    "density": (lambda c: {"density": c}, 10, "linear"),
    "volume": (lambda c: {"volume": c}, -6, "linear"),
    "volume_range": (lambda c: {"volume_range": c}, 1, "linear"),
    "grain.duration": (lambda c: {"grain": {"duration": c}}, 0.05, "linear"),
    "grain.duration_range": (
        lambda c: {"grain": {"duration_range": c}}, 0.01, "linear"),
    "grain.iot": (lambda c: {"grain": {"iot": c}}, 0.1, "linear"),
    "pointer.speed_ratio": (
        lambda c: {"pointer": {"speed_ratio": c}}, 1, "linear"),
    "pointer.position": (lambda c: {"pointer": {"position": c}}, 1, "linear"),
    "grain.read_direction": (
        lambda c: {"grain": {"read_direction": c}}, 1, "step"),
    "deviation_probability": (
        lambda c: {"deviation_probability": c}, 50, "linear"),
    "deviation_probability.volume": (
        lambda c: {"deviation_probability": {"volume": c}}, 50, "linear"),
    "deviation_probability.read_direction": (
        lambda c: {"grain": {"read_direction": 1},
                   "deviation_probability": {"read_direction": c}},
        50, "linear"),
    "pitch.semitones": (lambda c: {"pitch": {"semitones": c}}, 0, "linear"),
    "pitch.value": (
        lambda c: {"pitch": {"edo": 12, "value": c}}, 1, "linear"),
    "pitch.range": (
        lambda c: {"pitch": {"semitones": 0, "range": c}}, 1, "linear"),
    "voices.num_voices": (lambda c: {"voices": {"num_voices": c}}, 2, "linear"),
    "voices.scatter": (
        lambda c: {"voices": {"num_voices": 2, "scatter": c}}, 0.5, "linear"),
    "voices.pan.step": (
        lambda c: {"voices": {"num_voices": 2,
                              "pan": {"strategy": "step", "step": c}}},
        10, "linear"),
    "grain.envelope.curve": (
        lambda c: {"grain": {"envelope": {
            "from": "hanning", "to": "bartlett", "curve": c}}}, 0.5, "linear"),
    "maps.m1.r": (
        lambda c: {"maps": {"m1": {"type": "logistic", "r": c}}}, 3.5, "linear"),
    "maps.m1.clock": (
        lambda c: {"maps": {"m1": {"type": "logistic", "r": 3.5, "clock": c}}},
        5, "linear"),
}


def corpi(y, interp):
    """difetto -> (corpo, codice atteso). Le righe di PGE #211 e #288."""
    bello = [[0, y], [100, y]]
    return {
        "bp_group_un_punto": ([[[[0, y]], interp], [1.0, y]], "bp-group-points"),
        "bp_group_punto_booleano": (
            [[[0, y], [True, y]], interp], "bp-group-point"),
        "n_reps_zero": ([bello, 1.0, 0], "compact-n-reps"),
        "n_reps_booleano": ([bello, 1.0, True], "compact-n-reps"),
        "n_reps_frazionario": ([bello, 1.0, 2.5], "compact-n-reps"),
        # uno solo sopra il tetto, mai di piu': questi corpi vanno anche al
        # motore, e senza il suo guard un numero grande riempie la memoria
        "n_reps_oltre_il_tetto": ([bello, 1.0, 100_001], "compact-n-reps"),
        "end_time_booleano": ([bello, True, 2], "compact-end-time"),
        "end_time_infinito": ([bello, float("inf"), 2], "compact-end-time"),
        "end_time_zero": ([bello, 0, 2], "compact-end-time"),
        "end_time_prima_della_partenza": (
            [[0, y], [0.5, y], [bello, 0.3, 2]], "compact-end-time"),
        "pattern_vuoto": ([[], 1.0, 2], "compact-pattern"),
        "x_oltre_cento": ([[[0, y], [150, y]], 1.0, 2], "compact-x"),
        "x_sotto_zero": ([[[-5, y], [100, y]], 1.0, 2], "compact-x"),
        "x_indietro": ([[[100, y], [0, y]], 1.0, 2], "compact-x-order"),
        "y_booleana": ([[[0, True], [100, y]], 1.0, 2], "compact-point"),
        "y_non_numerica": ([[[0, "a"], [100, y]], 1.0, 2], "compact-point"),
        "gruppo_nel_pattern": (
            [[[[[0, y], [50, y]], interp], [100, y]], 1.0, 2],
            "bp-group-nested"),
        "distribuzione_ignota": (
            [bello, 1.0, 2, interp, "banana"], "compact-time-dist"),
        "distribuzione_parametro_ignoto": (
            [bello, 1.0, 2, interp, {"type": "power", "ratio": 2}],
            "compact-time-dist"),
        "distribuzione_parametro_fuori": (
            [bello, 1.0, 2, interp, {"type": "geometric", "ratio": 0}],
            "compact-time-dist"),
        "distribuzione_che_trabocca": (
            [bello, 1.0, 2000, interp, {"type": "exp", "rate": 0.5}],
            "compact-time-dist"),
        "interp_del_compatto_ignota": (
            [bello, 1.0, 2, "banana"], "compact-interp"),
        "interp_per_punto_ignota": ([[0, y, "banana"], [1.0, y]], "bad-enum"),
        "elemento_estraneo": ([[0, y], "cycle", [1.0, y]], "envelope-form"),
        "tempo_booleano": ([[0, y], [True, y]], "envelope-form"),
        "dict_senza_points": (
            {"type": interp, "punti": [[0, y], [1.0, y]]}, "envelope-form"),
        "points_vuoto": ({"type": interp, "points": []}, "envelope-form"),
        "type_ignoto": (
            {"type": "banana", "points": [[0, y], [1.0, y]]}, "bad-enum"),
    }


#: Celle dove gl-ls ha gia' una voce sua, piu' precisa, per la stessa riga:
#: ``read_direction`` sul verso e su ``step``, ``deviation_probability`` su un
#: corpo che non e' ne' un numero ne' un envelope.
ALTRA_VOCE = {
    ("grain.read_direction", "y_booleana"): "read-direction-valore",
    ("grain.read_direction", "y_non_numerica"): "read-direction-valore",
    ("grain.read_direction", "interp_del_compatto_ignota"): "read-direction-interp",
    ("grain.read_direction", "interp_per_punto_ignota"): "read-direction-interp",
    ("grain.read_direction", "type_ignoto"): "read-direction-interp",
    ("deviation_probability.volume", "dict_senza_points"):
        "deviation-probability-corpo",
    ("deviation_probability.read_direction", "dict_senza_points"):
        "deviation-probability-corpo",
}

#: Sotto la chiave globale un dict senza ``points`` e' la forma per chiave.
FUORI = ("deviation_probability", "dict_senza_points")
CASI = [pytest.param(k, d, id=f"{k}-{d}") for k in CHIAVI
        for d in corpi(0, "linear") if (k, d) != FUORI]


@pytest.mark.parametrize("chiave, difetto", CASI)
def test_stesso_errore_sotto_ogni_chiave(chiave, difetto):
    """Un difetto, un errore: ne' silenzio ne' due voci sulla stessa cosa."""
    scrivi, y, interp = CHIAVI[chiave]
    corpo, codice = corpi(y, interp)[difetto]
    codice = ALTRA_VOCE.get((chiave, difetto), codice)
    assert [d.code for d in errori(studio(scrivi(corpo)))] == [codice]


@pytest.mark.parametrize("chiave", list(CHIAVI))
def test_il_corpo_ben_formato_resta_pulito(chiave):
    scrivi, y, interp = CHIAVI[chiave]
    for corpo in (
        [[[0, y], [50, y], [50, y], [100, y]], 1.0, 2, interp, "exponential"],
        [[[0, y], [100, y]], 1.0, 2, None, {"type": "GEO", "ratio": 1.5}, True],
        [[0, y], [0.3, y], [[[0, y], [100, y]], 1.3, 5]],
        [{"t": 0, "v": y}, {"t": 1, "v": y, "type": "step"}],
        {"points": [[0, y], [1.0, y]]},
    ):
        assert errori(studio(scrivi(corpo))) == [], corpo


def test_la_diagnostica_punta_allo_slot():
    testo = studio({}).replace("base: {", "base: {density: [[[0, 5], [150, 9]], 1.0, 2], ")
    (d,) = errori(testo)
    riga = testo.splitlines()[d.range.start.line]
    assert riga[d.range.start.character:d.range.end.character] == "150"
    assert d.message.startswith("density:")


# --- il tetto delle ripetizioni (PGE #324, gl-ls #82) -------------------------


@pytest.mark.parametrize("scrivi", [
    lambda c: {"density": c},
    lambda c: {"density": [[0, 5], c]},
    lambda c: {"density": {"points": c}},
    lambda c: {"density": c, "time_mode": "normalized"},
], ids=["diretta", "in_lista", "sotto_points", "normalized"])
def test_le_ripetizioni_hanno_un_tetto(scrivi):
    """Centomila passano, una di piu' no: e la frase dice il massimo e dove
    guardare, perche' di solito e' uno zero di troppo."""
    corpo = lambda n: [[[0, 5], [100, 9]], 1.0, n]
    assert errori(studio(scrivi(corpo(100_000)))) == []
    (d,) = errori(studio(scrivi(corpo(100_001))))
    assert d.code == "compact-n-reps"
    assert "sono al piu' 100000" in d.message
    assert "100001" in d.message
    assert "Controlla che non ci sia uno zero di troppo" in d.message


def test_oltre_il_tetto_gli_altri_difetti_si_dicono_lo_stesso():
    ds = errori(studio({"density": [
        [[0, 5], [150, 9]], 1.0, 100_001, "linear", "banana"]}))
    assert [d.code for d in ds] == [
        "compact-x", "compact-n-reps", "compact-time-dist"]


def test_il_tetto_vale_anche_dove_il_builder_non_riconosce_il_compatto():
    """L'interp non e' una parola: per il motore l'elemento e' estraneo, e qui
    si nomina ogni slot da correggere."""
    ds = errori(studio({"density": [[[0, 5], [100, 9]], 1.0, 100_001, 5]}))
    assert {d.code for d in ds} == {"compact-n-reps", "compact-interp"}


def test_un_numero_smisurato_non_costa_niente():
    """Il numero non arriva a nessun conto: ne' ai pesi della distribuzione ne'
    ai breakpoint."""
    ds = errori(studio({"density": [
        [[[0, 5], [100, 9]], 1.0, 10 ** 12, None, "exp"],
        [[[0, 5], [100, 9]], 2.0, 4]]}))
    assert [d.code for d in ds] == ["compact-n-reps"]


def test_un_numero_che_python_non_sa_scrivere_non_ferma_la_diagnostica():
    """Un intero esadecimale si legge a qualunque lunghezza, ma ``repr`` si
    rifiuta di scriverlo oltre le 4300 cifre decimali."""
    testo = studio({"density": [[[0, 5], [100, 9]], 1.0, 77]}).replace(
        "77]", "0x" + "F" * 5000 + "]")
    (d,) = errori(testo)
    assert d.code == "compact-n-reps"
    assert len(d.message) < 400


def test_la_partenza_segue_l_ultimo_breakpoint_del_ciclo_non_il_suo_end_time():
    """Il primo ciclo si ferma al 50%: l'ultimo breakpoint e' a 0.75, e un
    secondo blocco che finisce a 0.8 e' valido. A 0.7 no."""
    primo = [[[0, 5], [50, 9]], 1.0, 2]
    dopo = lambda t: {"density": [primo, [[[0, 5], [100, 9]], t, 1]]}
    assert errori(studio(dopo(0.8))) == []
    assert [d.code for d in errori(studio(dopo(0.7)))] == ["compact-end-time"]


def test_un_ciclo_fra_i_breakpoint_non_e_un_breakpoint():
    """``[pattern, end_time, n_reps]`` ha tre elementi come ``[t, v, type]``: il
    30 e' un tempo, non un volume fuori scala, e il 5 non e' un'interpolazione."""
    assert errori(studio({"volume": [
        [0, 0], [[[0, -3], [100, -6]], 30, 5]]})) == []


# --- cio' che il motore legge, e gli errori che non lo sono -------------------


def test_un_conto_fra_parentesi_e_un_numero():
    """Il caricamento lo valuta prima che l'envelope si costruisca, anche
    dentro una lista."""
    assert errori(studio(
        {"density": [[["(10/10 - 1)", "(2*5)"], [100, 9]], "(4/2)", "(1+1)"]})) == []


def test_un_valore_prodotto_da_un_espressione_non_si_giudica():
    assert errori(studio({"density": {"expr": "d"}}, "let:\n  d: 12\n")) == []


def test_un_espressione_dentro_una_lista_non_si_risolve():
    """``_resolve_expr_nodes`` ricorre nei dict e non nelle liste: al motore
    arriva il dict."""
    ds = errori(studio({"density": [[0, {"expr": "d"}], [1, 5]]}, "let:\n  d: 12\n"))
    assert [d.code for d in ds] == ["envelope-form"]


@pytest.mark.parametrize("base", [
    {"density": [[[0, 5], [150, 9]], 1.0, 2], "fill_factor": 2},
    {"pointer": {"loop_start": 0.1, "loop_end": 0.5,
                 "loop_dur": [[[0, 0.1], [150, 0.2]], 1.0, 2]}},
    {"deviation_probability": {"read_direction": [[[0, 5], [150, 9]], 1.0, 2]}},
])
def test_un_valore_che_il_motore_non_legge_non_e_un_errore(base):
    assert errori(studio(base)) == []


def test_la_progressione_di_accordi_non_e_un_envelope():
    assert errori(studio({"voices": {"num_voices": 3, "pitch": {
        "strategy": "chord_progression",
        "progression": [[0, "maj"], [1, "min7", 1]]}}})) == []


def test_il_kwarg_di_una_strategy_che_non_e_un_envelope():
    ds = errori(studio({"voices": {"num_voices": 2, "pan": {
        "strategy": "step", "step": [1, 2, 3]}}}))
    assert {d.code for d in ds} == {"envelope-form"}


def test_i_nomi_di_finestra_non_sono_un_envelope():
    assert errori(studio({"grain": {"envelope": ["hanning", "bartlett"]}})) == []


# --- streams: il dict si legge fuso -------------------------------------------


def test_uno_stream_completa_il_dict_del_documento():
    """``type`` nel documento e ``points`` nello stream (o il contrario): fusi
    fanno un envelope."""
    resto = "streams:\n  a:\n    base: {density: %s}\n"
    assert errori(studio({"density": {"type": "cubic"}},
                         resto % "{points: [[0, 5], [1, 9]]}")) == []
    assert errori(studio({"density": {"points": [[0, 5], [1, 9]]}},
                         resto % "{type: cubic}")) == []


def test_il_corpo_di_uno_stream_si_controlla():
    ds = errori(studio({}, "streams:\n  a:\n"
                           "    base: {density: [[[0, 5], [150, 9]], 1.0, 2]}\n"))
    assert [d.code for d in ds] == ["compact-x"]


# --- le manopole dello studio -------------------------------------------------


def let_documento(v):
    return studio({"density": {"expr": "s * 3"}}, f"let:\n  s: {flow(v)}\n")


def let_gruppo(v):
    return studio({}, "streams:\n  a:\n"
                      f"    let:\n      s: {flow(v)}\n"
                      '    base: {density: {expr: "s * 3"}}\n')


def banda(v):
    return studio({}).replace("values: [10, 30]",
                              f"base: {flow(v)}\n    range: 1\n    n: 3")


def drift(v):
    return banda(5) + f"    drift: {{step: {flow(v)}}}\n"


def camminata(v):
    return studio({}).replace("values: [10, 30]", "base: 5\n    range: 15") + (
        f"stack:\n  pan:\n    base: {flow(v)}\n    range: 1\n")


MANOPOLE = {"let": let_documento, "let-gruppo": let_gruppo, "banda": banda,
            "drift": drift, "camminata": camminata}

BELLO = [[0, 1], [100, 2]]
DIFETTI = {
    "x_oltre_cento": ([[[0, 1], [150, 2]], 1, 2], "compact-x"),
    "x_indietro": ([[[50, 1], [10, 2]], 1, 2], "compact-x-order"),
    "y_booleana": ([[[0, True], [100, 2]], 1, 2], "compact-point"),
    "y_testo": ([[[0, "a"], [100, 2]], 1, 2], "compact-point"),
    "n_reps_zero": ([BELLO, 1, 0], "compact-n-reps"),
    "n_reps_booleano": ([BELLO, 1, True], "compact-n-reps"),
    "n_reps_oltre_il_tetto": ([BELLO, 1, 100_001], "compact-n-reps"),
    "end_time_booleano": ([BELLO, True, 2], "compact-end-time"),
    "end_time_in_secondi": ([BELLO, 50, 2], "compact-end-time"),
    "end_time_negativo": ([BELLO, -1, 2], "compact-end-time"),
    "pattern_vuoto": ([[], 1, 2], "compact-pattern"),
    "punto_a_tre": ([[[0, 1, "step"], [100, 2]], 1, 2], "compact-point"),
    "distribuzione_ignota": (
        [BELLO, 1, 2, "linear", {"type": "boh"}], "compact-time-dist"),
    "distribuzione_parametro": (
        [BELLO, 1, 2, None, {"type": "log", "base": 1}], "compact-time-dist"),
}


@pytest.mark.parametrize("dove", list(MANOPOLE))
@pytest.mark.parametrize("difetto", list(DIFETTI))
def test_la_manopola_risponde_come_il_motore(dove, difetto):
    corpo, codice = DIFETTI[difetto]
    assert [d.code for d in errori(MANOPOLE[dove](corpo))] == [codice]


@pytest.mark.parametrize("dove", list(MANOPOLE))
def test_la_manopola_ben_formata_resta_pulita(dove):
    for corpo in ([BELLO, 1, 4], [BELLO, 1.0, 4, "linear", None, True],
                  [[[0, 1], [25, 2], [25, 1]], 1, 4, "linear", "exp"]):
        assert errori(MANOPOLE[dove](corpo)) == [], corpo


def test_la_manopola_al_tetto_delle_ripetizioni_passa():
    assert errori(let_documento([BELLO, 1, 100_000])) == []


def test_la_manopola_prodotta_dallo_studio_non_valuta_i_conti():
    """Un ``let:`` si espande prima del caricamento del motore: li' la stringa
    e' ancora una stringa."""
    ds = errori(let_documento([[[0, "(2*5)"], [100, 2]], 1, 2]))
    assert [d.code for d in ds] == ["compact-point"]


@pytest.mark.parametrize("dove", list(MANOPOLE))
def test_un_gruppo_al_posto_del_pattern_si_dice_una_volta(dove):
    gruppo = [[[0, 1], [50, 2], [100, 1]], "cubic"]
    ds = errori(MANOPOLE[dove]([gruppo, 1, 4]))
    assert [d.code for d in ds] == ["bp-group-nested"]


# ---------------------------------------------------------------------------
# Trovati in review


@pytest.mark.parametrize("corpo, codice, colonna", [
    ("[[[0, 0], [120, 1]], 1, 2]", "compact-x", "120"),
    ("[[[0, 0], [100, 1]], 1, 0]", "compact-n-reps", "0]"),
])
def test_la_forma_si_dice_anche_se_la_manopola_non_e_ancora_usata(
        corpo, codice, colonna):
    """``let-unreferenced`` sta sulla manopola intera, ma parla del nome: non
    deve coprire i difetti del valore, che si scrive prima dell'espressione."""
    testo = studio({}, f"let:\n  k: {corpo}\n")
    trovati = errori(testo)
    assert {d.code for d in trovati} == {"let-unreferenced", codice}
    riga = testo.splitlines()[-1]
    d = next(d for d in trovati if d.code == codice)
    assert riga[d.range.start.character:].startswith(colonna)


@pytest.mark.parametrize("corpo", [
    '[[10, -1], "a"]', "[[true, 3], cubic]", "[[{t: 0, v: 1}, [1, 2]], cubic]",
])
def test_un_gruppo_senza_punti_in_testa_non_ferma_la_diagnostica(corpo):
    testo = (f"study_id: t\nbase: {{density: {corpo}}}\n"
             "axes: {pan: {baseline: 0, values: [10, 30]}}\n")
    assert "bp-group-point" in {d.code for d in errori(testo)}
