"""Le espressioni di uno spread si valutano **per ogni voce** (gl-ls #55, A).

``ratio[i]`` con piu' voci che elementi cade alla voce ``len(ratio)``, non alla
prima: valutare la sola voce 0 era un falso verde. E per valutare le altre
servono i **valori veri** delle manopole: legate tutte a ``1.0``, come prima,
``n: {expr: "k"}`` generava una voce sola e ``ratio[d]`` con ``d: 0`` leggeva
l'elemento sbagliato.
"""
import pytest

from glls import diagnostics, model, yamlpos

TESTA = """study_id: t
base: {onset: 0, duration: 6, sample: c.wav}
axes: {density: {baseline: 20, base: 20, range: 1}}
stack: {density: {base: 1, range: 2}}
"""


def _studio(spread, let="", gruppo="", asse="", extra=""):
    """Uno studio a uno stream-spread ``g``: le righe vuote si omettono."""
    return (TESTA + extra
            + (f"let: {let}\n" if let else "")
            + "streams:\n  g:\n"
            + (f"    let: {gruppo}\n" if gruppo else "")
            + f"    spread: {spread}\n"
            + (f"    stack: {{density: {{unit: s, base: {{expr: '{asse}'}}}}}}\n"
               if asse else ""))


def _diags(text):
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


def _errori(text):
    return [d for d in _diags(text) if d.severity.name == "Error"]


OVER_I = "over: {base.pan: {expr: 'i'}}"
FUORI = ("expr: indice 2 fuori dal corredo 'ratio', che ha 2 elementi (indici "
         "0..1 dall'inizio, -1..-2 dalla fine)")

NELLA_VOCE = _studio(
    "{n: 4, let: {r: {expr: 'ratio[i]'}}, %s}" % OVER_I,
    gruppo="{ratio: {list: [2, 3]}}", asse="r")
IN_OVER = _studio("{n: 4, over: {base.pan: {expr: 'ratio[i]'}}}",
                  gruppo="{ratio: {list: [2, 3]}}")


# --- il falso verde ----------------------------------------------------------


def test_n_oltre_il_corredo_in_spread_let_nomina_la_voce():
    (d,) = _errori(NELLA_VOCE)
    assert d.code == "expr"
    assert d.message.startswith(f"spread: let:r, voce 3 di 4: {FUORI}")
    riga = NELLA_VOCE.splitlines()[d.range.start.line]
    assert riga[d.range.start.character:d.range.end.character] == "'ratio[i]'"


def test_n_oltre_il_corredo_in_una_strategy_expr_di_over():
    (d,) = _errori(IN_OVER)
    assert d.message.startswith(f"spread: base.pan, voce 3 di 4: {FUORI}")


def test_vale_anche_per_la_forma_puntata():
    (d,) = _errori(_studio("{n: 3, over.base.pan.expr: 'ratio[i]'}",
                           let="{ratio: {list: [2, 3]}}"))
    assert "voce 3 di 3" in d.message


def test_il_primo_errore_ferma_la_ricerca():
    """Un errore per espressione, sulla prima voce che rompe."""
    assert len(_errori(IN_OVER.replace("n: 4", "n: 40"))) == 1


def test_indice_calcolato_e_senso_invertito():
    corredo = "{ratio: {list: [2, 3, 5]}}"
    assert "voce 2 di 3" in _errori(_studio(
        "{n: 3, over: {base.pan: {expr: 'ratio[i + 2]'}}}", let=corredo))[0].message
    assert _errori(_studio(
        "{n: 3, over: {base.pan: {expr: 'ratio[-1 - i]'}}}", let=corredo)) == []


def test_ogni_errore_che_dipende_dalla_voce():
    (d,) = _errori(_studio("{n: 4, over: {base.pan: {expr: '1 / (i - 2)'}}}"))
    assert "voce 3 di 4" in d.message and "divisione" in d.message


# --- da dove viene n ---------------------------------------------------------


@pytest.mark.parametrize("spread", [
    "{n: 3, over: {base.pan: {expr: 'ratio[i]'}}}",
    "{over: {base.onset: {values: [0, 1, 2]}, base.pan: {expr: 'ratio[i]'}}}",
    "{over: {base.onset: {ramp: {start: 0, stop: 2, step: 1}}, "
    "base.pan: {expr: 'ratio[i]'}}}",
    "{n: [[0, 1], [1, 2.5]], over: {base.pan: {expr: 'ratio[i]'}}}",
    "{n: {expr: 'k'}, over: {base.pan: {expr: 'ratio[i]'}}}",
    "{n: {expr: 'len(ratio) + 1'}, over: {base.pan: {expr: 'ratio[i]'}}}",
])
def test_n_noto_da_ogni_sua_fonte(spread):
    (d,) = [d for d in _errori(_studio(spread, let="{k: 3, ratio: {list: [2, 3]}}"))
            if d.code == "expr"]
    assert "voce 3 di 3" in d.message


def test_ciclo_e_popolazione_dal_corredo_non_danno_niente():
    assert _errori(NELLA_VOCE.replace("[2, 3]}}", "[2, 3], cycle: true}}")) == []
    assert _errori(NELLA_VOCE.replace("n: 4", "n: {expr: 'len(ratio)'}")) == []


def test_il_globale_ereditato_si_giudica_nella_entry():
    """``spread:`` al root e' un default: conta l'``n`` di chi lo eredita."""
    globale = "spread: {n: 4, over: {base.pan: {expr: 'ratio[i]'}}}\n"
    corredo = "{ratio: {list: [2, 3]}}"
    testo = _studio("{}", let=corredo, extra=globale)
    (d,) = _errori(testo)
    assert "voce 3 di 4" in d.message
    assert testo.splitlines()[d.range.start.line].startswith("    spread:")
    assert _errori(_studio("{n: 2}", let=corredo, extra=globale)) == []


# --- n o indice non noti: si tace --------------------------------------------


@pytest.mark.parametrize("extra", [
    "versions: {k: {values: [1, 2]}, duration: 6}\n",
    "versions: {coro: {pochi: {k: 1}, molti: {k: 2}}, duration: 6}\n",
    "percorso: {k: {base: 1, range: 1}, passo: 6}\n".replace("{k:", "{q:"),
    "for_each: {let.k: [1, 2]}\n",
])
def test_n_mosso_non_si_giudica(extra):
    nome = "q" if "percorso" in extra else "k"
    testo = _studio("{n: {expr: '%s'}, over: {base.pan: {expr: 'ratio[i]'}}}" % nome,
                    let="{%s: 4, ratio: {list: [2, 3]}}" % nome, extra=extra)
    assert _diags(testo) == []


def test_corredo_mosso_non_si_giudica():
    testo = _studio("{n: 3, over: {base.pan: {expr: 'ratio[i]'}}}",
                    let="{ratio: {list: [2, 3]}}",
                    extra="versions: {accordo: {a: {ratio: {list: [1, 2, 3]}}}, "
                          "duration: 6}\n")
    assert _errori(testo) == []


def test_spread_n_scritto_da_for_each():
    testo = _studio("{n: 4, over: {base.pan: {expr: 'ratio[i]'}}}",
                    let="{ratio: {list: [2, 3]}}",
                    extra="for_each: {streams.g.spread.n: [1, 2]}\n")
    assert _errori(testo) == []


def test_un_fattore_ignoto_non_copre_un_indice_noto():
    """``pesca`` cambia da voce a voce, ma non sposta l'indice di ``ratio``."""
    testo = _studio("{n: 3, over: {base.pan: {expr: 'ratio[i] * pesca', "
                    "let: {pesca: {base: 1, range: 2}}}}}",
                    let="{ratio: {list: [2, 3]}}")
    assert "voce 3 di 3" in _errori(testo)[0].message
    testo = testo.replace("ratio[i] * pesca", "ratio[floor(pesca)] * i")
    assert _errori(testo) == []


# --- i valori veri delle manopole --------------------------------------------


@pytest.mark.parametrize("spread, let", [
    ("{n: {expr: 'k'}, over: {base.pan: {values: [1, 2, 3, 4]}}}", "{k: 4}"),
    ("{n: {expr: 'k * 2'}, over: {base.pan: {values: [1, 2, 3, 4]}}}",
     "{k: {expr: 'j + 1'}, j: 1}"),
    ("{n: 1, over: {base.pan: {expr: 'ratio[d]'}}}",
     "{d: 0, ratio: {list: [2]}}"),
    ("{n: 2, over: {base.pan: {expr: 'ratio[passi[i]]'}}}",
     "{passi: {list: [0, 3]}, ratio: {list: [1, 2, 3, 4]}}"),
])
def test_nessun_falso_rosso_da_un_segnaposto(spread, let):
    assert _errori(_studio(spread, let=let)) == []


def test_la_manopola_vince_sul_let_locale_come_nel_runtime():
    """L'iniezione per nome ombreggia il default del ``let`` del nodo."""
    testo = _studio("{n: 4, over: {base.pan: {expr: 'ratio[i]', "
                    "let: {ratio: {list: [1]}}}}}",
                    let="{ratio: {list: [1, 2, 3, 4]}}")
    assert _errori(testo) == []


# --- il conto non si allunga -------------------------------------------------


def test_numeri_enormi_non_bloccano_il_server():
    """Una popolazione o un corredo generato da milioni: si guarda fin dove
    costa poco, e oltre si tace."""
    import time

    t0 = time.perf_counter()
    _diags(_studio("{n: 100000000, over: {base.pan: {expr: 'ratio[i]'}}}",
                   let="{ratio: {list: [2, 3], cycle: true}}"))
    _diags(_studio("{n: 3, over: {base.pan: {expr: 'ratio[i]'}}}",
                   let="{ratio: {list: {ramp: {start: 0, stop: 1.0e+12, step: 1}}}}"))
    _diags(_studio("{n: 3, over: {base.pan: {expr: 'ratio[i]'}}}",
                   let="{ratio: {list: {n: 1000000000, base: 1}}}"))
    assert time.perf_counter() - t0 < 2


def test_una_potenza_che_trabocca_a_una_voce_non_ferma_la_diagnostica():
    _diags(_studio("{n: 200, over: {base.pan: {expr: '1000.5 ** i'}}}"))
    _diags(_studio("{n: 9, over: {base.pan: {expr: 'floor((i - 3) ** 0.5)'}}}"))


# --- il confronto col runtime ------------------------------------------------


def _runtime():
    try:
        from granstudies.document_let import apply_document_let
        from granstudies.group_let import apply_group_let
        from granstudies.spread import expand_spreads
    except Exception:
        return None

    def errore(text):
        import yaml

        data = apply_document_let(yaml.safe_load(text))
        try:
            expand_spreads(apply_group_let(data["streams"]),
                           global_spread=data.get("spread"))
        except ValueError as exc:
            return str(exc)
        return None
    return errore


runtime = _runtime()


@pytest.mark.skipif(runtime is None, reason="granstudies non importabile")
@pytest.mark.parametrize("testo", [
    NELLA_VOCE, IN_OVER,
    NELLA_VOCE.replace("n: 4", "n: 2"),
    NELLA_VOCE.replace("[2, 3]}}", "[2, 3], cycle: true}}"),
    _studio("{n: 4, over: {base.pan: {expr: '1 / (i - 2)'}}}"),
    _studio("{n: 4, over: {base.pan: {expr: 'sqrt(1 - i)'}}}"),
    _studio("{n: 3, over: {base.pan: {expr: 'ratio[i / 2]'}}}",
            let="{ratio: {list: [2, 3]}}"),
    _studio("{n: 3, over: {base.pan: {expr: 'ratio[q]', let: {q: {expr: 'i'}}}}}",
            let="{ratio: {list: [2, 3]}}"),
])
def test_lo_stesso_verdetto_e_lo_stesso_testo_del_runtime(testo):
    atteso, avuti = runtime(testo), [d.message for d in _errori(testo)]
    if atteso is None:
        assert avuti == []
    else:
        (avuto,) = avuti
        assert avuto in atteso
