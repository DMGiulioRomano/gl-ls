"""Le tre frasi che divergevano dal runtime (gl-ls #55, C), e i loro strascichi.

L'errore c'era gia', ma diceva un'altra cosa: chi lo legge deve trovare la causa
vera, una volta sola.
"""
import pytest

from glls import diagnostics, model, yamlpos

TESTA = """study_id: t
base: {onset: 0, duration: 6, sample: c.wav}
axes: {density: {baseline: 20, base: 20, range: 1}}
stack: {density: {base: 1, range: 2}}
"""


def _diags(corpo):
    doc = yamlpos.parse(TESTA + corpo)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


def _g(spread, gruppo=""):
    return ("streams:\n  g:\n" + (f"    let: {gruppo}\n" if gruppo else "")
            + f"    spread: {spread}\n")


# --- 1. un corredo come strategy di over -------------------------------------


@pytest.mark.parametrize("strategy", [
    "{list: [1, 2]}", "{list: [1, 2], cycle: true}",
    "{list: {n: 2, base: 1}}", "{list: [1, 2], values: [1, 2]}",
])
@pytest.mark.parametrize("n", ["", "n: 2, "])
def test_un_corredo_non_e_una_strategy(strategy, n):
    """Una segnalazione sola: ne' «nessuna trovata», ne' chiave ignota, ne'
    «nessuna fonte per n»."""
    (d,) = _diags(_g("{%sover: {base.pan: %s}}" % (n, strategy)))
    assert d.code == "corredo"
    assert d.message == (
        "spread: il path 'base.pan' dichiara un corredo — un corredo non e' "
        "una strategy: si dichiara in un 'let:' e si legge per indice. "
        "Rimedio: per un valore per voce scritto a mano usa 'values'; per "
        "leggere un corredo, dichiaralo nel 'let:' di gruppo e usa "
        "\"{expr: 'ratio[i]'}\".")


def test_vale_anche_nel_blocco_globale_e_nella_chiave_puntata():
    (d,) = _diags("spread: {over: {base.pan: {list: [1, 2]}}}\n")
    assert d.code == "corredo"
    (d,) = _diags(_g("{n: 2, over.base.pan: {list: [1, 2]}}"))
    assert d.code == "corredo"


def test_cycle_da_solo_resta_una_chiave_ignota():
    codici = {d.code for d in _diags(_g(
        "{over: {base.pan: {values: [1, 2], cycle: true}}}"))}
    assert codici == {"unknown-key"}


# --- 2. len di un envelope ---------------------------------------------------


@pytest.mark.parametrize("sagoma", [
    "{linear_env: [0, 1, 0]}", "[0, 1]", "[[0, 0], [1, 1]]",
    "{points: [[0, 0], [1, 1]]}", "[[[0, 0], [100, 1]], 1, 2]",
    "{linear_env: {n: 3, base: 0, range: 1}}",
])
def test_len_di_un_envelope_dice_envelope(sagoma):
    (d,) = _diags(f"let: {{sag: {sagoma}}}\n"
                  + _g("{n: {expr: 'len(sag)'}, over: {base.pan: {expr: 'i'}}}"))
    assert d.code == "expr"
    assert d.message == (
        "expr: 'len' vuole un corredo, ma 'sag' e' un envelope — la lunghezza "
        "di un envelope e' un dettaglio di rappresentazione, non un fatto del "
        "linguaggio.")


def test_len_di_uno_scalare_dice_scalare():
    (d,) = _diags("let: {k: 3}\n" + _g(
        "{n: 2, over: {base.pan: {expr: 'len(k)'}}}"))
    assert "'k' e' uno scalare" in d.message


# --- 3. un errore non se ne porta dietro altri -------------------------------


@pytest.mark.parametrize("corredo", [
    "{list: {ramp: {start: 1, step: 1}}}",
    "{list: {base: 1, range: 2}}",
    "{list: {n: 0, base: 1}}",
    "{list: {ramp: {start: 1, stop: 3, step: 0}}}",
    "{list: []}",
    "{list: [1, ciao]}",
    "{list: [1, 2], cycle: forse}",
    "{list: [1, 2], pippo: 3}",
])
@pytest.mark.parametrize("n", ["2", "{expr: 'len(ratio)'}"])
def test_l_uso_di_un_corredo_malformato_tace(corredo, n):
    got = _diags(_g("{n: %s, let: {r: {expr: 'ratio[i]'}}, over: "
                    "{base.pan: {expr: 'ratio[-1] * len(ratio)'}}}" % n,
                    gruppo="{ratio: %s}" % corredo)
                 + "    stack: {density: {unit: s, base: {expr: 'r * ratio[0]'}}}\n")
    # la chiave estranea ha anche il suo warning, sulla chiave
    (d,) = [d for d in got if d.code != "unknown-key"]
    assert d.code == "corredo"


def test_l_uso_di_un_corredo_nel_blocco_sbagliato_tace():
    (d,) = _diags(_g("{n: 2, let: {ratio: {list: [1, 2]}}, over: {base.pan: "
                     "{expr: 'i'}}}")
                  + "    stack: {density: {unit: s, base: {expr: 'ratio[0]'}}}\n")
    assert d.code == "corredo" and "livello di voce" in d.message


def test_generato_nel_let_locale_resta_errore():
    """Li' la frase e' vera: il ``let`` del nodo entra nello scope com'e'."""
    (d,) = _diags(_g("{n: 2, over: {base.pan: {expr: 'ratio[i]', let: "
                     "{ratio: {list: {n: 2, base: 1}}}}}}"))
    assert "non e' stato generato" in d.message


@pytest.mark.parametrize("n", ["{expr: 'len(sag)'}", "{expr: 'k +'}", "0",
                               "{expr: 'k / 2'}", "tre"])
def test_un_n_dichiarato_male_e_comunque_dichiarato(n):
    (d,) = _diags("let: {k: 1, sag: [0, 1]}\n"
                  + _g("{n: %s, over: {base.pan: {expr: 'k'}, base.volume: "
                       "{expr: 'sag'}}}" % n))
    assert d.code in ("expr", "bad-n")


def test_n_assente_resta_senza_fonte():
    (d,) = _diags(_g("{over: {base.pan: {expr: 'i'}}}"))
    assert d.code == "spread-no-n"


# --- valori a riposo che nessuna combinazione usa ----------------------------


@pytest.mark.parametrize("dentro, asse", [
    ("{n: 0, base: 1}", "let.ratio.list.n"),
    ("{ramp: {start: 0, stop: 3, step: 0}}", "let.ratio.list.ramp.step"),
])
def test_un_numero_riscritto_da_for_each_non_si_giudica(dentro, asse):
    """``for_each:`` scrive il valore prima che ``let:`` si risolva: quello a
    riposo non gira mai. La forma della dichiarazione si guarda lo stesso."""
    corpo = (f"let: {{ratio: {{list: {dentro}}}}}\n"
             + _g("{n: 2, over: {base.pan: {expr: 'ratio[0] * i'}}}"))
    assert [d.code for d in _diags(corpo)] == ["corredo"]
    corpo += f"for_each: {{{asse}: {{values: [1, 2]}}}}\n"
    assert _diags(corpo) == []
    malformato = corpo.replace("{list:", "{boh: 1, list:")
    assert "corredo" in {d.code for d in _diags(malformato)}
