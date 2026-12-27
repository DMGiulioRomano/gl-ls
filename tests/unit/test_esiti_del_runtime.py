"""Documenti su cui gl-ls e il runtime davano esiti diversi (gl-ls #79, #81).

Ogni punto ha accanto i suoi vicini: il caso che il runtime accetta resta verde.
In fondo gli stessi documenti passano dal runtime vero, quando c'e'.
"""
import pytest

from glls import diagnostics, model, yamlpos

TESTA = """study_id: t
base: {onset: 0, duration: 6, sample: c.wav}
axes: {density: {baseline: 20, base: 20, range: 1}}
stack: {density: {base: 1, range: 2}}
"""


def _diags(text):
    doc = yamlpos.parse(text)
    assert doc.syntax_error is None, doc.syntax_error
    return diagnostics.collect(doc, model.build(doc))


def _errori(text):
    return [d for d in _diags(text) if d.severity.name == "Error"]


def _riga(text, d):
    return text.splitlines()[d.range.start.line].strip()


# --- 1. le manopole di voce non si leggono da dentro lo spread ---------------


def _voci(let, over, base=""):
    return (TESTA + "streams:\n  g:\n"
            + (f"    base: {base}\n" if base else "")
            + "    spread:\n      n: 2\n"
            + f"      let: {let}\n      over: {over}\n")


VOCE_IN_OVER = _voci("{v: {base: 1, range: 1}}", '{base.pan: {expr: "v * 10"}}')
VOCE_IN_LET = _voci('{v: {expr: "i + 1"}, w: {expr: "v * 2"}}',
                    '{base.volume: {expr: "i"}}', '{pan: {expr: "w"}}')
VOCE_VERDI = [
    # lo stream generato le vede
    _voci('{v: {expr: "i + 1"}}', '{base.volume: {expr: "i"}}',
          '{pan: {expr: "v * 10"}}'),
    # il nodo ne ha una sua, omonima
    _voci("{v: {base: 1, range: 1}}",
          '{base.volume: {expr: "v[i]", let: {v: {list: [1, 2]}}}}',
          '{pan: {expr: "v * 10"}}'),
    _voci('{v: {expr: "i"}}',
          '{base.volume: {expr: "v", let: {v: {base: 1, range: 1}}}}',
          '{pan: {expr: "v * 10"}}'),
]


def test_una_manopola_di_voce_letta_da_over():
    (d,) = _errori(VOCE_IN_OVER)
    assert d.code == "expr"
    assert d.message == ("spread: base.pan, voce 1 di 2: expr: nome ignoto 'v' "
                         "(disponibili: e, i, n, pi).")
    assert _riga(VOCE_IN_OVER, d).startswith("over:")


def test_una_manopola_di_voce_letta_da_un_altra():
    (d,) = _errori(VOCE_IN_LET)
    assert d.message == ("spread: let:w, voce 1 di 2: expr: nome ignoto 'v' "
                         "(disponibili: e, i, n, pi).")


def test_una_manopola_di_voce_del_globale():
    (d,) = _errori(TESTA + 'spread: {let: {v: {base: 1}}, '
                   'over: {base.pan: {expr: "i"}}}\n'
                   'streams:\n  g:\n    base: {volume: {expr: "v"}}\n'
                   '    spread: {n: 2, over: {base.pan: {expr: "v"}}}\n')
    assert "nome ignoto 'v'" in d.message


@pytest.mark.parametrize("testo", VOCE_VERDI)
def test_le_manopole_di_voce_dove_si_vedono(testo):
    assert _diags(testo) == []


# --- 2. lo ``spread:`` globale non vede le manopole di gruppo ----------------


def _globale(globale, gruppo="{ratio: {list: [1, 2]}}", spread="{n: 2}",
             documento=""):
    return (TESTA + (f"let: {documento}\n" if documento else "")
            + f"spread: {globale}\nstreams:\n  g:\n    let: {gruppo}\n"
            + '    base: {volume: {expr: "ratio[0]"}}\n'
            + f"    spread: {spread}\n")


SUO = '{over: {base.pan: {expr: "ratio[i]", let: {ratio: {list: [5]}}}}}'
SENZA_LET = '{over: {base.pan: {expr: "ratio[i]"}}}'
SUA = '{n: 2, over: {base.pan: {expr: "ratio[i]"}}}'
UNO = "{ratio: {list: [1]}}"
FUORI = ("expr: indice 1 fuori dal corredo 'ratio', che ha 1 elementi (indici "
         "0..0 dall'inizio, -1..-1 dalla fine)")

GLOBALE_ROSSI = [
    (_globale(SUO), "spread: base.pan, voce 2 di 2: " + FUORI),
    (_globale('{let: {r: {expr: "ratio[i]", let: {ratio: {list: [5]}}}}, '
              'over: {base.volume: {values: [1, 2]}}}').replace(
                  '"ratio[0]"}', '"ratio[0]"}, pan: {expr: "r"}'),
     "spread: let:r, voce 2 di 2: " + FUORI),
    # il conteggio e' quello del corredo del globale, non del gruppo
    (_globale('{n: {expr: "len(ratio)", let: {ratio: {list: [5, 6, 7]}}}, '
              'over: {base.pan: {expr: "1 / (i - 2)"}}}', spread="{}"),
     "spread: base.pan, voce 3 di 3: expr: divisione o modulo per zero"),
]
GLOBALE_VERDI = [
    _globale(SUO.replace("[5]", "[5, 6]"), gruppo=UNO),
    # il nodo dello stream le vede, anche sopra un let ereditato
    _globale(SUO, spread=SUA),
    _globale(SUO.replace("[5]", "[5], cycle: true"), gruppo=UNO, spread=SUA),
    # la manopola di documento invece vince, nel globale come altrove
    _globale(SUO.replace("ratio", "k"), documento="{k: {list: [1, 2]}}"),
    _globale('{n: {expr: "len(ratio)", let: {ratio: {list: [5, 6]}}}, '
             'over: {base.pan: {values: [1, 2]}}}', gruppo=UNO, spread="{}"),
]


@pytest.mark.parametrize("testo, atteso", GLOBALE_ROSSI)
def test_un_nodo_del_globale_usa_il_suo_let(testo, atteso):
    (d,) = _errori(testo)
    assert d.message.startswith(atteso)
    assert _riga(testo, d).startswith("spread:")
    assert d.range.start.line > testo.splitlines().index("streams:")


@pytest.mark.parametrize("testo", GLOBALE_VERDI)
def test_chi_vince_fra_globale_gruppo_e_documento(testo):
    assert _diags(testo) == []


def test_un_nome_ignoto_del_globale_si_dice_una_volta():
    """Senza il ``let`` omonimo la manopola di gruppo resta un nome ignoto:
    l'errore sta sul blocco globale, e chi lo eredita non lo ripete."""
    for testo in (_globale(SENZA_LET),
                  _globale('{n: {expr: "len(ratio)"}, '
                           'over: {base.pan: {values: [1, 2]}}}', spread="{}"),
                  _globale(SENZA_LET.replace("ratio[i]", "foo"))):
        (d,) = _errori(testo)
        assert d.message.startswith("expr: nome ignoto")
        assert d.range.start.line < testo.splitlines().index("streams:")


def test_un_valore_mosso_del_gruppo_non_copre_quello_del_globale():
    """``for_each:`` muove la ``k`` del gruppo, non quella del globale."""
    testo = _globale('{over: {base.pan: {expr: "ratio[i + k]", '
                     'let: {k: 0, ratio: {list: [5]}}}}}',
                     gruppo="{k: 0, ratio: {list: [1, 2]}}").replace(
        '"ratio[0]"', '"ratio[k]"').replace(
        "streams:", "for_each: {streams.g.let.k: [0, 1]}\nstreams:")
    (d,) = _errori(testo)
    assert d.message.startswith("spread: base.pan, voce 2 di 2: " + FUORI)


def test_una_manopola_che_si_chiama_come_l_indice():
    """Iniettata nel ``let`` del nodo, ridefinisce un nome dello spread."""
    testo = _globale('{over: {base.pan: {expr: "i"}}}',
                     gruppo="{i: 1, ratio: {list: [1]}}").replace(
        '"ratio[0]"', '"ratio[0] * i"')
    assert _diags(testo) == []          # il globale non la vede
    testo = testo.replace("{n: 2}", '{n: 2, over: {base.pan: {expr: "i"}}}')
    (d,) = _errori(testo)
    assert d.code == "expr-reserved"
    assert _riga(testo, d).startswith("spread: {n: 2")
    # quella di documento si inietta anche nel globale, e si dice una volta
    testo = _globale('{over: {base.pan: {expr: "n"}}}', documento="{n: 3}")
    (d,) = _errori(testo)
    assert _riga(testo, d).startswith("spread: {over")


# --- 3. ``n`` sull'asse insieme alla camminata -------------------------------

CAMMINATA = "stack: {density: {base: 1, range: 2}}"
CON_N = TESTA.replace("20, base", "20, n: 4, base")
CON_VALUES = TESTA.replace("base: 20, range: 1", "values: [10, 20]")
ENTRY = "{base: {pan: 1}}"


def _stream(*entry, testa=TESTA, camminata=True):
    if not camminata:
        testa = testa.replace(CAMMINATA, "stack: {}")
    return testa + "streams:\n" + "".join(
        f"  g{k}: {e}\n" for k, e in enumerate(entry))


# (documento, inizio della riga segnalata, stream nominati)
N_ROSSI = [
    (CON_N, "stack:", ""),
    (_stream(ENTRY, testa=CON_N), "stack:", ""),
    (_stream("{stack: {density: null}}", ENTRY, testa=CON_N), "stack:", "'g1'"),
    (_stream("{%s}" % CAMMINATA, ENTRY, testa=CON_N, camminata=False),
     "g0:", "'g0'"),
    # chi scrive ``n`` nella entry: il rilievo sta li'
    (_stream("{axes: {density: {n: 3}}}", ENTRY), "g0:", "'g0'"),
    (_stream(ENTRY, "{axes.density.n: 3}"), "g1:", "'g1'"),
    (_stream("{spread: {over: {axes.density.n: {values: [2, 3]}}}}"), "g0:", ""),
    (_stream("{spread: {over: {stack.density.base: {values: [2, 3]}}}}",
             testa=CON_N, camminata=False), "g0:", ""),
    # il documento da solo non regge gia': una causa, un rilievo
    (_stream("{stack: {density: {base: 2}}}", "{axes: {density: {n: 3}}}",
             testa=CON_N), "stack:", ""),
    (_stream(ENTRY, testa=CON_VALUES), "stack:", ""),
    (_stream("{axes: {density: {values: [1, 2]}}}"), "g0:", ""),
]
N_VERDI = [
    TESTA,
    _stream(ENTRY),
    _stream("{stack: {density: null}}", "{stack.density: null}", testa=CON_N),
    _stream(ENTRY, testa=CON_N, camminata=False),
    _stream("{axes: {density: {base: 20, range: 1}}}", testa=CON_VALUES),
]


@pytest.mark.parametrize("testo, riga, quali", N_ROSSI)
def test_la_camminata_e_l_asse_non_contano_tutti_e_due(testo, riga, quali):
    (d,) = _errori(testo)
    assert d.code == "n-ownership"
    gen = "values" if "generatore Y 'values'" in d.message else "band"
    assert gen == ("values" if "density: {values" in testo
                   or testo.startswith(CON_VALUES) else "band")
    assert d.message == (
        "Asse 'density': la camminata-X 'base' possiede n, ma il generatore Y "
        f"'{gen}' enumera i valori. Usa la banda senza 'n' su axes.density, "
        "oppure togli la camminata-X (stack.density)."
        + (f" Stream: {quali}." if quali else ""))
    assert _riga(testo, d).startswith(riga)


@pytest.mark.parametrize("testo", N_VERDI)
def test_conta_uno_solo(testo):
    assert _errori(testo) == []


# --- 4. una variabile di ``versions:`` senza valore a riposo -----------------

LEGGE = '{base: {pan: {expr: "apertura * 10"}}}'


def _versioni(*entry, versioni="apertura: {values: [1, 2]}", let=""):
    return (TESTA + (f"let: {let}\n" if let else "")
            + f"versions: {{duration: 8, {versioni}}}\n"
            + "streams:\n" + "".join(f"  g{k}: {e}\n"
                                     for k, e in enumerate(entry)))


GRUPPO = '{let: {k: {expr: "apertura"}}, base: {pan: {expr: "k"}}}'
CORO = '{spread: {n: 2, over: {base.pan: {expr: "i"}}}}'

# ``versions`` genera, ``stack`` si ferma
SENZA_RIPOSO = [
    _versioni(LEGGE),
    _versioni(LEGGE, LEGGE),
    _versioni(GRUPPO),
    _versioni('{base: {pan: {expr: "a", let: {a: {expr: "apertura"}}}}}'),
    _versioni("{stack: {density: {base: {expr: 'apertura'}}}}"),
    _versioni('{base: {volume: {expr: "apertura"}}, '
              'spread: {n: 2, over: {base.pan: {expr: "i"}}}}'),
    _versioni(LEGGE, versioni="apertura: [1, 2]"),
    _versioni(LEGGE, versioni="a: {x: {apertura: 1}, y: {apertura: 2}}"),
    _versioni('{base: {pan: {expr: "apertura[0]"}}}',
              versioni="a: {x: {apertura: {list: [1]}}, y: {apertura: {list: [2]}}}"),
]
# si fermano tutti e due
SENZA_RIPOSO_ROSSI = [
    (_versioni('{spread: {n: 2, over: {base.pan: {expr: "apertura"}}}}'),
     "nome ignoto 'apertura'"),
    (_versioni('{spread: {n: {expr: "apertura"}, over: {base.pan: {expr: "i"}}}}'),
     "nome ignoto 'apertura'"),
    (_versioni('{base: {pan: {expr: "k"}}}', let='{k: {expr: "apertura"}}'),
     "nome ignoto 'apertura'"),
    # con uno spread nel documento ``versions`` risolve i gruppi a riposo
    (_versioni(GRUPPO, CORO), "nome ignoto 'apertura'"),
    # uno stato non la fornisce
    (_versioni(LEGGE, '{base: {volume: {expr: "altro", let: {altro: 0}}}}',
               versioni="a: {x: {apertura: 1}, y: {altro: 2}}"),
     "nome ignoto 'apertura'"),
    (_versioni(LEGGE, versioni="apertura: 3"), "nome ignoto 'apertura'"),
    # l'errore vero, dietro la variabile che manca
    (_versioni('{base: {pan: {expr: "apertura * foo"}}}'), "nome ignoto 'foo'"),
    (_versioni(LEGGE).replace(CAMMINATA + "\n", "").replace(
        "range: 1", "range: 1, n: 3"), "nome ignoto 'apertura'"),
]


@pytest.mark.parametrize("testo", SENZA_RIPOSO)
def test_una_variabile_senza_riposo_e_un_avviso(testo):
    (d,) = _diags(testo)        # uno, anche se la leggono in due
    assert (d.severity.name, d.code) == ("Warning", "versions-no-rest")
    assert "'versions' funziona" in d.message
    assert "'stack'" in d.message and "'let:'" in d.message
    assert "'apertura'" in d.message


@pytest.mark.parametrize("testo, atteso", SENZA_RIPOSO_ROSSI)
def test_dove_si_ferma_anche_versions_resta_un_errore(testo, atteso):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", "expr")
    assert atteso in d.message


def test_due_variabili_nella_stessa_espressione():
    testo = _versioni('{base: {pan: {expr: "apertura * giro"}}}',
                      versioni="apertura: [1, 2], giro: [1, 2]")
    avvisi = _diags(testo)
    assert [d.code for d in avvisi] == ["versions-no-rest"] * 2
    assert [d.message.split("'")[1] for d in avvisi] == ["apertura", "giro"]


def test_col_riposo_non_si_dice_niente():
    assert _diags(_versioni(LEGGE, let="{apertura: 1}")) == []
    assert _diags(_versioni('{base: {pan: {expr: "apertura", '
                            'let: {apertura: 0}}}}')) == []


# --- 5. ``versions:`` senza un passo -----------------------------------------


def _passo(chiavi, extra=""):
    return (TESTA + extra + "let: {apertura: 1}\n"
            f"versions: {{{chiavi}}}\nstreams:\n  g: {LEGGE}\n")


ASSE = "apertura: {values: [1, 2]}"
PASSO_ROSSI = [_passo(ASSE), _passo(ASSE + ", chunk: 1"),
               _passo(ASSE + ", duration: null, onset:")]
PASSO_VERDI = [
    _passo(ASSE + ", duration: 8"),
    _passo(ASSE + ", onset: {values: [0, 5]}"),
    # la mette ogni combinazione
    _passo(ASSE, extra="for_each: {versions.duration: [6, 8]}\n"),
]


@pytest.mark.parametrize("testo", PASSO_ROSSI)
def test_senza_onset_ne_duration_le_versioni_non_si_concatenano(testo):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", "versions-no-step")
    assert d.message.startswith(
        "versions: senza 'versions.onset' serve 'versions.duration' come passo "
        "per concatenare le versioni.")
    assert _riga(testo, d).startswith("versions:")


@pytest.mark.parametrize("testo", PASSO_VERDI)
def test_un_passo_basta(testo):
    assert _diags(testo) == []


def test_una_duration_fuori_posto_si_dice_una_volta():
    """Quella top-level offre gia' di spostarsi in ``versions:``."""
    testo = _passo(ASSE, extra="duration: 8\n")
    assert [d.code for d in _errori(testo)] == ["top-level-duration"]


# --- 6. una traiettoria di ``percorso:`` senza valore a riposo (#81) ---------

LEGGE_A = '{base: {pan: {expr: "a * 10"}}}'
CAMMINA = "arco: 20, passo: 5"


def _percorso(*entry, chiavi=CAMMINA + ", a: {base: 1, range: 2}", let="",
              versioni=""):
    return (TESTA + (f"let: {let}\n" if let else "")
            + (f"versions: {{duration: 8, {versioni}}}\n" if versioni else "")
            + f"percorso: {{{chiavi}}}\nstreams:\n"
            + "".join(f"  g{k}: {e}\n" for k, e in enumerate(entry)))


GRUPPO_A = '{let: {k: {expr: "a"}}, base: {pan: {expr: "k"}}}'

# ``percorso`` genera, ``stack`` si ferma
TRAIETTORIE = [
    _percorso(LEGGE_A, chiavi=CAMMINA + ", duration: 6, a: {base: 1, range: 2}"),
    _percorso(LEGGE_A, LEGGE_A, chiavi=CAMMINA + ", a: 3"),
    _percorso(LEGGE_A, chiavi="onset: {values: [0, 10]}, a: {expr: '1 + 1'}"),
    _percorso(LEGGE_A, chiavi="k: 2, onset: {ramp: {start: 0, stop: 9}}, a: 3"),
    _percorso(GRUPPO_A),
    # la mette solo ``percorso``: ``versions`` si ferma come ``stack``
    _percorso('{base: {pan: {expr: "a"}, volume: {expr: "b"}}}',
              let="{b: 1}", versioni="b: [1, 2]"),
]
# si fermano tutti
TRAIETTORIE_ROSSE = [
    (_percorso('{spread: {n: 2, over: {base.pan: {expr: "a * i"}}}}'), "'a'"),
    (_percorso(LEGGE_A.replace("a *", "k *"), let='{k: {expr: "a"}}'), "'a'"),
    (_percorso(GRUPPO_A, CORO), "'a'"),
    (_percorso('{base: {pan: {expr: "a * foo"}}}'), "'foo'"),
    (_percorso(LEGGE_A).replace(CAMMINATA + "\n", "").replace(
        "range: 1", "range: 1, n: 3"), "'a'"),
    # il blocco non regge: manca la timeline, o una sua chiave
    (_percorso(LEGGE_A, chiavi="duration: 6, a: 3"), "'a'"),
    (_percorso(LEGGE_A, chiavi="arco: 20, a: 3"), "'a'"),
    (_percorso(LEGGE_A, chiavi=CAMMINA + ", onset: {values: [0]}, a: 3"), "'a'"),
    (_percorso(LEGGE_A, chiavi="onset: {base: 3}, a: 3"), "'a'"),
    (_percorso(LEGGE_A, chiavi="k: 3, onset: {values: [0, 10]}, a: 3"), "'a'"),
    (_percorso(LEGGE_A, chiavi="k: 1.5, onset: {ramp: {start: 0, stop: 9}}, a: 3"),
     "'a'"),
    # una traiettoria che il percorso rifiuta, sua o di un'altra manopola
    (_percorso(LEGGE_A, chiavi=CAMMINA + ", a: {values: [1, 2]}"), "'a'"),
    (_percorso(LEGGE_A, chiavi=CAMMINA + ", a: 3, b: 2"), "'a'"),
    (_percorso(LEGGE_A.replace("a *", "i *"), chiavi=CAMMINA + ", i: 3"), "'i'"),
    # nessuno dei due blocchi le mette tutte
    (_percorso('{base: {pan: {expr: "a + b"}}}', versioni="b: [1, 2]"), "'b'"),
]


@pytest.mark.parametrize("testo", TRAIETTORIE)
def test_una_traiettoria_senza_riposo_e_un_avviso(testo):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Warning", "percorso-no-rest")
    assert "'percorso' funziona" in d.message
    assert "'stack'" in d.message and "'let:'" in d.message
    assert "'a'" in d.message


@pytest.mark.parametrize("testo, nome", TRAIETTORIE_ROSSE)
def test_dove_si_ferma_anche_percorso_resta_un_errore(testo, nome):
    errori = [d for d in _diags(testo) if d.code == "expr"]
    assert errori and {d.severity.name for d in _diags(testo)} == {"Error"}
    assert f"nome ignoto {nome}" in errori[0].message


def test_una_traiettoria_e_un_numero():
    """``percorso`` non puo' mettere un corredo: l'indice rompe comunque."""
    (d,) = _diags(_percorso('{base: {pan: {expr: "a[0]"}}}'))
    assert (d.severity.name, d.code) == ("Error", "expr")
    assert "non e' un corredo" in d.message


def test_la_mettono_tutti_e_due():
    (d,) = _diags(_percorso(LEGGE_A, versioni="a: [1, 2]"))
    assert (d.severity.name, d.code) == ("Warning", "versions-no-rest")
    assert "'versions' e 'percorso' funzionano" in d.message


def test_un_nome_per_blocco_in_due_espressioni_ferma_tutti():
    testo = _percorso('{base: {pan: {expr: "a"}, volume: {expr: "b"}}}',
                      versioni="b: [1, 2]")
    assert [(d.severity.name, d.code) for d in _diags(testo)] == [
        ("Error", "expr")] * 2


def test_una_traiettoria_col_riposo_non_si_dice():
    assert _diags(_percorso(LEGGE_A, let="{a: 1}")) == []


# --- 7. uno ``spread:`` globale che gli stream completano (#81) --------------

OVER = "over: {base.pan: {values: [0, 1]}}"
LEGGE_V = "base: {volume: {expr: 'v'}}, "


def _incompleto(globale, *spread, altro=""):
    return (TESTA + f"spread: {globale}\nstreams:\n"
            + "".join(f"  g{k}: {{{altro}spread: {s}}}\n"
                      for k, s in enumerate(spread)))


COMPLETATI = [
    _incompleto("{n: 2}", f"{{{OVER}}}"),
    _incompleto("{n: 2}", "{over.base.pan: {values: [0, 1]}}"),
    _incompleto("{n: 2, over: {}}", f"{{{OVER}}}"),
    _incompleto("{let: {v: {expr: 'i + 1'}}}", f"{{{OVER}}}", altro=LEGGE_V),
    # cio' che la entry riscrive non conta
    _incompleto("{n: 0}", f"{{n: 2, {OVER}}}"),
    _incompleto("{let: {v: {expr: 'z'}}}", f"{{let: {{v: {{expr: 'i'}}}}, {OVER}}}",
                altro=LEGGE_V),
    # nessuno lo eredita: non genera niente
    _incompleto("{n: 2}") + f"  g: {ENTRY}\n",
    TESTA + "spread: {n: 2}\n",
]
# (documento, codice, riga)
NON_COMPLETATI = [
    (_incompleto("{n: 2}", "{}"), "spread-no-over", "g0:"),
    (_incompleto("{n: 2}", ""), "spread-no-over", "g0:"),
    (_incompleto("{n: 2}", f"{{{OVER}}}", "{}"), "spread-no-over", "g1:"),
    (_incompleto("{n: 3}", f"{{{OVER}}}"), "spread-count", "g0:"),
    (_incompleto("{n: 0}", f"{{{OVER}}}"), "bad-n", "g0:"),
    (_incompleto("{let: {v: {expr: 'z'}}}", f"{{{OVER}}}", altro=LEGGE_V),
     "expr", "g0:"),
    (_incompleto("{let: {v: {values: [1, 2]}}}", f"{{{OVER}}}", altro=LEGGE_V),
     "spread-let-form", "g0:"),
    (_incompleto("{let: {v: {list: [1, 2]}}}", f"{{{OVER}}}",
                 altro=LEGGE_V.replace("'v'", "'v[0]'")), "corredo", "g0:"),
]


@pytest.mark.parametrize("testo", COMPLETATI)
def test_un_globale_incompleto_non_e_un_errore(testo):
    assert _diags(testo) == []


@pytest.mark.parametrize("testo, codice, riga", NON_COMPLETATI)
def test_il_globale_si_giudica_fuso_con_ogni_entry(testo, codice, riga):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", codice)
    assert _riga(testo, d).startswith(riga)


# --- 8. una banda nel ``let`` di un'espressione di ``spread.let`` (#81) ------


def _banda(let, expr="i + q"):
    return _voci(f'{{v: {{expr: "{expr}", let: {let}}}}}',
                 "{base.volume: {values: [0, -3]}}", '{pan: {expr: "v"}}')


BANDE_VERDI = [
    _banda("{q: {base: 0, range: 1}}"),
    _banda("{q: {base: 0, range: 1, seed: 3, distribution: gaussian}, z: 2}",
           "i * z + q"),
    _banda("{q: {base: 0}}", "10 / q"),     # quanto vale non si sa
    _incompleto("{let: {v: {expr: 'i + q', let: {q: {base: 0, range: 1}}}}}",
                f"{{{OVER}}}", altro=LEGGE_V),
]
BANDE_ROSSE = [
    (_banda("{q: {values: [1, 2]}}"), "expr-let-band",
     "in 'let' l'unico generatore ammesso e' la banda ('base')."),
    (_banda("{q: {base: 0, n: 2}}"), "expr-let-band", "dichiara 'n'"),
    (_banda("{q: {base: 0, foo: 2}}"), "expr-let-band",
     "chiavi non ammesse ['foo']"),
    (_banda("{i: {base: 0}}", "i"), "expr-reserved", "['i'] riservati"),
    (_banda("{q: {base: 0}}", "i + q + z"), "expr", "nome ignoto 'z'"),
    # solo al primo livello: piu' sotto nessuno la pesca
    (_banda('{w: {expr: "q", let: {q: {base: 0}}}}', "w"), "expr",
     "forma non riconosciuta"),
]


@pytest.mark.parametrize("testo", BANDE_VERDI)
def test_una_banda_nel_let_di_una_manopola_di_voce(testo):
    assert _diags(testo) == []


@pytest.mark.parametrize("testo, codice, atteso", BANDE_ROSSE)
def test_le_regole_della_banda_valgono_anche_li(testo, codice, atteso):
    (d,) = _errori(testo)
    assert d.code == codice and atteso in d.message
    if codice != "expr":
        assert d.message.startswith("spread.let['v'] expr")


# --- 9. ``spread.n`` come envelope e il volume scritto come espressione (#81) -


def _gate(volume, base="", n="[[0, 1], [6, 3]]", testa=TESTA, let="{k: -3}"):
    """``volume`` nella entry, ``base`` nel documento."""
    if base:
        testa = testa.replace("sample: c.wav", f"sample: c.wav, volume: {base}")
    legge = '{expr: "i + k"}' if let else '{expr: "i"}'
    return (testa + "streams:\n  g:\n" + (f"    let: {let}\n" if let else "")
            + (f"    base: {{volume: {volume}}}\n" if volume else "")
            + f"    spread: {{n: {n}, over: {{base.pan: {legge}}}}}\n")


GATE_ROSSI = [
    (_gate('{expr: "k"}'), "base: {volume"),
    (_gate('{expr: "0 - 3"}', let=""), "base: {volume"),
    (_gate("", base='{expr: "0 - 3"}'), "base: {onset"),
]
MOSSO = "for_each: {streams.g.base.volume: [-3, -6]}\n"
GATE_VERDI = [
    _gate("-3"),
    _gate(""),
    _gate('{expr: "k"}', n="3"),
    # il numero lo mette ogni combinazione
    _gate('{expr: "k"}', testa=TESTA + MOSSO),
    _gate("[[0, -3], [1, -6]]", testa=TESTA + MOSSO),
]


@pytest.mark.parametrize("testo, riga", GATE_ROSSI)
def test_il_gate_vuole_un_numero_non_un_espressione(testo, riga):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", "spread-n-gate")
    assert "e' un'espressione" in d.message
    assert "dev'essere uno scalare" in d.message
    assert _riga(testo, d).startswith(riga)


@pytest.mark.parametrize("testo", GATE_VERDI)
def test_il_gate_con_un_volume_scalare(testo):
    assert _diags(testo) == []


# --- 10. una variabile di ``versions:`` che nessuno legge (#81) --------------


def _versions(blocco, *entry, testa=TESTA, let="", altro=""):
    return (testa + (f"let: {let}\n" if let else "") + altro
            + f"versions: {{duration: 8, {blocco}}}\nstreams:\n"
            + "".join(f"  g{k}: {e}\n" for k, e in enumerate(entry)))


LEGGE_RIPOSO = '{base: {pan: {expr: "a", let: {a: 1}}}}'
SPOSTA_EXPR = "for_each: {streams.g0.base.pan.expr: ['a', 'a * 2']}\n"
NON_LETTE = [
    (_versions("a: {values: [1, 2]}", ENTRY), ["a"]),
    (_versions("a: [1, 2], b: {ramp: {start: 1, stop: 2, step: 1}}", ENTRY),
     ["a", "b"]),
    (_versions("x: {a: [1, 2], b: [3, 4]}", LEGGE_RIPOSO), ["b"]),
    (_versions("x: {s1: {a: 1}, s2: {a: 2, b: 2}}", LEGGE_RIPOSO), ["b"]),
    # il ``let:`` di documento si risolve al load, e sparisce
    (_versions("a: [1, 2]", '{base: {pan: {expr: "k"}}}',
               let='{a: 1, k: {expr: "a * 2"}}'), ["a"]),
]
LETTE = [
    _versions("a: [1, 2]", LEGGE_RIPOSO),
    _versions("a: [1, 2]", '{spread: {n: 2, over: {base.pan: {expr: "a * i"}}}}',
              let="{a: 1}"),
    _versions("a: [1, 2]", ENTRY, let="{a: 1}",
              testa=TESTA.replace("base: 20,", "base: {expr: 'a * 10'},")),
    # la legge una traiettoria, o il magazzino privato
    _versions("a: [1, 2]", '{base: {pan: {expr: "b", let: {b: 1}}}}',
              let="{a: 1}",
              altro='percorso: {arco: 20, passo: 5, b: {expr: "a"}}\n'),
    _versions("a: [1, 2]", ENTRY, altro='_m: {x: {expr: "a", let: {a: 1}}}\n'),
    # l'espressione la mette ``for_each:``
    _versions("a: [1, 2]", '{base: {pan: {expr: "1", let: {a: 1}}}}',
              altro=SPOSTA_EXPR),
]


@pytest.mark.parametrize("testo, nomi", NON_LETTE)
def test_una_variabile_che_nessuno_legge(testo, nomi):
    trovati = _diags(testo)
    assert [(d.severity.name, d.code) for d in trovati] == [
        ("Error", "versions-unreferenced")] * len(nomi)
    for d, nome in zip(trovati, nomi):
        assert d.message.startswith(
            f"versions: la manopola '{nome}' non e' referenziata da nessuna "
            "espressione del documento.")
        riga = testo.splitlines()[d.range.start.line]
        assert riga[d.range.start.character:].startswith(nome + ":")


@pytest.mark.parametrize("testo", LETTE)
def test_una_variabile_letta_da_qualcuno(testo):
    assert _diags(testo) == []


def test_un_asse_che_for_each_riscrive_non_si_giudica():
    testo = _versions("x: {a: [1, 2]}",
                      '{base: {pan: {expr: "b", let: {b: 1}}}}',
                      altro="for_each: {q: {u: {versions.x: {b: [1, 2]}}, "
                            "w: {versions.x: {b: [3]}}}}\n")
    assert _diags(testo) == []
    assert runtime is None or runtime(testo, "versions") is None


def test_una_manopola_di_documento_letta_da_for_each():
    testo = _versions("a: [1, 2]", '{base: {pan: {expr: "1"}}}', let="{a: 1}",
                      altro=SPOSTA_EXPR)
    assert "let-unreferenced" not in {d.code for d in _diags(testo)}


# --- 11. ``versions:`` senza nessun asse (#81) -------------------------------

SENZA_ASSI = [
    TESTA + "versions: {duration: 8}\n",
    TESTA + "versions: {chunk: 2, onset: 0}\n",
    TESTA + "for_each: {versions.duration: [6, 8]}\nversions: {duration: 8}\n",
]
CON_UN_ASSE = [
    _versions("a: [1, 2]", LEGGE_RIPOSO),
    # lo mette ogni combinazione
    _versions("chunk: 1", LEGGE_RIPOSO,
              altro="for_each: {q: {u: {versions.a: {values: [1]}}, "
                    "w: {versions.a: {values: [2, 3]}}}}\n"),
]


@pytest.mark.parametrize("testo", SENZA_ASSI)
def test_versions_senza_assi(testo):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", "versions-no-axes")
    assert d.message.startswith(
        "versions: servono assi oltre alle chiavi riservate "
        "'onset'/'duration'/'chunk'.")
    assert _riga(testo, d).startswith("versions:")


@pytest.mark.parametrize("testo", CON_UN_ASSE)
def test_versions_con_un_asse(testo):
    assert _diags(testo) == []


@pytest.mark.parametrize("blocco", ["versions: {}\n", "versions:\n"])
def test_versions_lasciato_vuoto_tace(blocco):
    assert _diags(TESTA + blocco) == []


# --- 12. un corredo di gruppo mosso da ``versions:`` (#81) -------------------


def _corredi(st, *corredi, altro=""):
    return _versions(st, *('{let: {r: %s}, base: {pan: {expr: "r[0]"}}}' % c
                           for c in corredi), altro=altro)


ACCORDO, PATTERN = "{list: [5, 6]}", "{list: [5, 6], cycle: true}"
A_PATTERN = "st: {s1: {r: {list: [1, 2], cycle: true}}}"
AD_ACCORDO = "st: {s1: {r: {list: [1, 2]}}}"
CICLO = "for_each: {streams.g0.let.r.cycle: [true]}\n"
MOSSI = [
    (_corredi("st: {s1: {r: {list: [1, 2], cycle: true}}, "
              "s2: {r: {list: [3, 4]}}}", ACCORDO), "un accordo"),
    (_corredi(AD_ACCORDO, PATTERN), "un pattern (cycle: true)"),
    (_corredi("r: [1, 2]", ACCORDO), "lo sostituisce con [1, 2]"),
    # il runtime li guarda per nome, e vince l'ultimo gruppo
    (_corredi(AD_ACCORDO, ACCORDO, PATTERN), "un pattern (cycle: true)"),
    (_corredi(A_PATTERN, ACCORDO,
              altro="for_each: {q: {u: {streams.g0.let.r.list: [1]}, "
                    "w: {streams.g0.let.r.list: [2]}}}\n"), "un accordo"),
]
NON_MOSSI = [
    _corredi(AD_ACCORDO, ACCORDO),
    _corredi(A_PATTERN, PATTERN),
    _corredi(AD_ACCORDO, PATTERN, ACCORDO),
    # la politica la cambia ogni combinazione
    _corredi(A_PATTERN, ACCORDO, altro=CICLO),
    _versions(A_PATTERN, '{base: {pan: {expr: "r[0]"}}}', let=f"{{r: {ACCORDO}}}",
              altro=CICLO.replace("streams.g0.", "")),
]


@pytest.mark.parametrize("testo, atteso", MOSSI)
def test_il_tipo_di_un_corredo_di_gruppo_non_si_muove(testo, atteso):
    (d,) = _errori(testo)
    assert d.code == "corredo-mosso" and atteso in d.message
    assert _riga(testo, d).startswith("versions:")


@pytest.mark.parametrize("testo", NON_MOSSI)
def test_il_valore_di_un_corredo_di_gruppo_si_muove(testo):
    assert _diags(testo) == []


def test_la_politica_dello_stato_la_cambia_for_each():
    testo = _corredi(AD_ACCORDO, PATTERN,
                     altro="for_each: {versions.st.s1.r.cycle: [true]}\n")
    assert _errori(testo) == []
    assert runtime is None or runtime(testo, "versions") is None


def test_una_traiettoria_su_un_corredo_di_gruppo():
    testo = _percorso('{let: {r: {list: [5]}}, base: {pan: {expr: "r[0]"}}}',
                      chiavi=CAMMINA + ", r: 3")
    (d,) = _errori(testo)
    assert d.code == "corredo-mosso"
    assert _riga(testo, d).startswith("percorso:")
    assert runtime is None or "e' dichiarato come corredo" in runtime(
        testo, "stack")


# --- 13. una manopola di gruppo mai letta, con un'omonima altrove (#81) ------

SUA_K = '{let: {k: 2}, base: {pan: {expr: "k"}}}'


def _gruppi(*entry, altro=""):
    return (TESTA + altro + "streams:\n"
            + "".join(f"  g{k}: {e}\n" for k, e in enumerate(entry)))


# mai letta nella entry che la dichiara: e' sempre la prima
MAI_LETTA = [
    _gruppi("{let: {k: 1}}", SUA_K),
    _gruppi("{let: {k: 1}, spread: {n: 2, over: {base.pan: {expr: 'i'}}}}", SUA_K),
    _gruppi("{let: {k: {list: [1]}}}", SUA_K),
    # la legge il ``base:`` di documento, che ne ha una sua
    _gruppi("{let: {k: 1}}").replace(
        "c.wav", 'c.wav, pan: {expr: "k", let: {k: 1}}'),
]
LETTA = [
    _gruppi(SUA_K, SUA_K),
    _gruppi('{let: {k: 1, j: {expr: "k + 1"}}, base: {pan: {expr: "j"}}}', SUA_K),
    _gruppi('{let: {k: 1}, spread: {n: 2, over: {base.pan: {expr: "i * k"}}}}',
            SUA_K),
    _gruppi('{let: {k: 1}, spread: {n: 2, let: {v: {expr: "i * k"}}, '
            'over: {base.volume: {values: [0, -3]}}}, base: {pan: {expr: "v"}}}',
            SUA_K),
    _gruppi('{let: {k: 1}, base: {pan: {expr: "1"}}}', SUA_K,
            altro=SPOSTA_EXPR.replace("'a'", "'k'").replace("a * 2", "k * 2")),
]


@pytest.mark.parametrize("testo", MAI_LETTA)
def test_una_manopola_di_gruppo_letta_solo_altrove(testo):
    (d,) = _diags(testo)
    assert (d.severity.name, d.code) == ("Error", "let-unreferenced")
    assert "'k' (gruppo 'g0') non e' referenziata da nessuna espressione" in (
        d.message)
    assert "omonima" in d.message
    assert _riga(testo, d).startswith("g0:")


@pytest.mark.parametrize("testo", LETTA)
def test_una_manopola_letta_dal_suo_gruppo(testo):
    assert _diags(testo) == []


def test_senza_omonime_il_messaggio_e_quello_di_sempre():
    (d,) = _diags(_gruppi("{let: {k: 1}}"))
    assert d.code == "let-unreferenced" and "omonima" not in d.message


def test_la_forma_puntata_tace():
    """Il runtime non ci inietta le manopole: si corregge la'
    (granulation-studies #111)."""
    assert _diags(_gruppi('{let: {k: 1}, base.pan.expr: "k"}', SUA_K)) == []


# --- il confronto coi comandi veri -------------------------------------------


def _runtime():
    """``esito(testo, comando)``: l'errore di ``stack``, ``versions`` o
    ``percorso``, o None."""
    try:
        import yaml
        from granstudies import bounds, for_each
        from granstudies.document_let import apply_document_let
        from granstudies.group_let import apply_group_let
        from granstudies.percorso import generate_percorso_document
        from granstudies.spread import expand_spreads
        from granstudies.stack import build_stack_stream
        from granstudies.study_spec import (reject_non_dict_sections,
                                            resolve_streams)
        from granstudies.versions import generate_versions_documents

        bounds.default_output_sr()
    except Exception:
        return None

    def genera(data, comando):
        reject_non_dict_sections(data)
        data = apply_document_let(data)
        if comando == "stack":
            for spec in resolve_streams(data, "t"):
                build_stack_stream(spec)
            return
        streams = data.get("streams") or {}
        if any("spread" in e for e in streams.values()):
            # ``_write_expanded_streams``, che i due comandi chiamano prima
            expand_spreads(apply_group_let(streams),
                           global_spread=data.get("spread"))
        if comando == "percorso":
            generate_percorso_document(data, "t")
        else:
            generate_versions_documents(data, "t")

    def esito(testo, comando):
        data = yaml.safe_load(testo)
        try:
            for combo in for_each.parse(data) or [for_each.EMPTY]:
                genera(for_each.apply(data, combo), comando)
        except ValueError as exc:
            return str(exc)
        return None
    return esito


runtime = _runtime()
serve_il_runtime = pytest.mark.skipif(
    runtime is None, reason="granstudies (col submodule engine) non importabile")

ROSSI = ([VOCE_IN_OVER, VOCE_IN_LET] + [t for t, _m in GLOBALE_ROSSI]
         + [_globale(SENZA_LET)] + [t for t, _r, _q in N_ROSSI]
         + [t for t, _m in SENZA_RIPOSO_ROSSI])
VERDI = (VOCE_VERDI + GLOBALE_VERDI + N_VERDI + PASSO_VERDI
         + [_versioni(LEGGE, let="{apertura: 1}")])


def _comandi(testo):
    return [c for c in ("stack", "versions", "percorso") if f"\n{c}:" in testo]


@serve_il_runtime
@pytest.mark.parametrize("testo", ROSSI)
def test_rossi_anche_per_il_runtime(testo):
    esiti = [runtime(testo, c) for c in _comandi(testo)]
    assert esiti and None not in esiti
    # lo stesso testo, dove la regola e' una espressione
    (d,) = _errori(testo)
    if d.message.startswith("spread:"):
        assert any(d.message in e for e in esiti)


@serve_il_runtime
@pytest.mark.parametrize("testo", VERDI)
def test_verdi_anche_per_il_runtime(testo):
    for comando in _comandi(testo):
        assert runtime(testo, comando) is None


@serve_il_runtime
@pytest.mark.parametrize("testo", SENZA_RIPOSO)
def test_senza_riposo_solo_stack_si_ferma(testo):
    assert runtime(testo, "versions") is None
    assert runtime(testo, "stack") is not None


@serve_il_runtime
@pytest.mark.parametrize("testo", PASSO_ROSSI)
def test_senza_passo_solo_versions_si_ferma(testo):
    assert runtime(testo, "stack") is None
    (d,) = _diags(testo)
    assert d.message.startswith(runtime(testo, "versions").split(" Rimedio:")[0])


@serve_il_runtime
@pytest.mark.parametrize("testo", TRAIETTORIE)
def test_una_traiettoria_senza_riposo_ferma_solo_stack(testo):
    assert runtime(testo, "percorso") is None
    assert runtime(testo, "stack") is not None


@serve_il_runtime
@pytest.mark.parametrize("testo", [t for t, _n in TRAIETTORIE_ROSSE])
def test_le_traiettorie_rosse_fermano_tutti(testo):
    if "\nstack:" in testo:
        assert None not in [runtime(testo, c) for c in _comandi(testo)]
    else:
        assert runtime(testo, "percorso") is not None


@serve_il_runtime
def test_i_casi_singoli_del_percorso():
    tutti = _percorso(LEGGE_A, versioni="a: [1, 2]")
    assert [runtime(tutti, c) is None for c in _comandi(tutti)] == [
        False, True, True]
    nessuno = _percorso('{base: {pan: {expr: "a"}, volume: {expr: "b"}}}',
                        versioni="b: [1, 2]")
    assert None not in [runtime(nessuno, c) for c in _comandi(nessuno)]
    assert "non e' un corredo" in runtime(
        _percorso('{base: {pan: {expr: "a[0]"}}}'), "percorso")
    riposo = _percorso(LEGGE_A, let="{a: 1}")
    assert [runtime(riposo, c) for c in _comandi(riposo)] == [None, None]


@serve_il_runtime
@pytest.mark.parametrize("testo", COMPLETATI)
def test_i_completati_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is None


@serve_il_runtime
@pytest.mark.parametrize("testo", [t for t, _c, _r in NON_COMPLETATI])
def test_i_non_completati_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is not None


@serve_il_runtime
@pytest.mark.parametrize("testo", [t for t in BANDE_VERDI if "10 / q" not in t])
def test_le_bande_verdi_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is None


@serve_il_runtime
@pytest.mark.parametrize("testo", [t for t, _c, _m in BANDE_ROSSE])
def test_le_bande_rosse_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is not None


@serve_il_runtime
@pytest.mark.parametrize("testo", [t for t, _r in GATE_ROSSI])
def test_il_gate_rosso_anche_per_il_runtime(testo):
    assert "genera il gate su 'volume'" in runtime(testo, "stack")


@serve_il_runtime
@pytest.mark.parametrize("testo", GATE_VERDI)
def test_il_gate_verde_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is None


@serve_il_runtime
@pytest.mark.parametrize("testo, nomi", NON_LETTE)
def test_le_non_lette_fermano_solo_versions(testo, nomi):
    assert runtime(testo, "stack") is None
    assert _diags(testo)[0].message.startswith(
        runtime(testo, "versions").split(" Rimedio:")[0])


@serve_il_runtime
@pytest.mark.parametrize("testo", LETTE)
def test_le_lette_anche_per_il_runtime(testo):
    for comando in _comandi(testo):
        assert runtime(testo, comando) is None


@serve_il_runtime
@pytest.mark.parametrize("testo", SENZA_ASSI)
def test_senza_assi_solo_versions_si_ferma(testo):
    assert runtime(testo, "stack") is None
    (d,) = _diags(testo)
    assert d.message.startswith(runtime(testo, "versions").split(" Rimedio:")[0])


@serve_il_runtime
@pytest.mark.parametrize("testo", CON_UN_ASSE)
def test_con_un_asse_anche_per_il_runtime(testo):
    for comando in _comandi(testo):
        assert runtime(testo, comando) is None


@serve_il_runtime
@pytest.mark.parametrize("testo, atteso", MOSSI)
def test_i_mossi_anche_per_il_runtime(testo, atteso):
    for comando in _comandi(testo):
        assert atteso in runtime(testo, comando)


@serve_il_runtime
@pytest.mark.parametrize("testo", NON_MOSSI)
def test_i_non_mossi_anche_per_il_runtime(testo):
    assert [runtime(testo, c) for c in _comandi(testo)] == [None, None]


@serve_il_runtime
@pytest.mark.parametrize("testo", MAI_LETTA)
def test_le_mai_lette_anche_per_il_runtime(testo):
    assert "'k' non e' referenziata da nessuna espressione" in runtime(
        testo, "stack")


@serve_il_runtime
@pytest.mark.parametrize("testo", LETTA)
def test_le_lette_dal_gruppo_anche_per_il_runtime(testo):
    assert runtime(testo, "stack") is None
