"""Hover e completamento delle manopole dentro le espressioni (gl-ls #55, B).

Un corredo generato o pescato non ha i valori scritti nel file: l'hover li dice,
e sono quelli che suonano, seed compreso. Il completamento propone i nomi che
l'espressione vede davvero in quel punto, e un corredo col suo indice.
"""
import pytest

from glls import completion, hover, model, yamlpos

STUDIO = """study_id: t
base: {onset: 0, duration: 6, sample: c.wav}
axes:
  density:
    baseline: 20
    base: {expr: "d * ratio[0]"}
    range: 1
stack: {density: {base: 1, range: 2}}
let:
  d: 4
  doppio: {expr: "d * 2"}
  sagoma: {linear_env: [0, 1, 0]}
  ratio: {list: [2, 3, 4, 7]}
  durate: {list: [1, 1, 2], cycle: true}
  scala: {list: {ramp: {start: 1, stop: 4, step: 1}}}
  pesca: {list: {n: 5, base: 0, range: 10}}
  fissa: {list: {n: 4, base: 2, range: 6, seed: 1988}}
  rotto: {list: {base: 1}}
  lungo: {list: {ramp: {start: 1, stop: 200, step: 1}}}
streams:
  cugini:
    let:
      ratio_g: {list: {n: 4, base: 2, range: 6}}
    spread:
      n: {expr: "len(ratio_g)"}
      let:
        r: {expr: "ratio_g[i] * durate[i]"}
      over:
        base.pan: {expr: "ratio_g[i]"}
        base.volume.expr: "scala[i]"
    stack:
      density: {unit: s, base: {expr: "r * d"}}
"""


def _al_cursore(testo):
    """``testo`` senza il ``|``, e dove stava."""
    prima, dopo = testo.split("|")
    riga = prima.count("\n")
    return prima + dopo, riga, len(prima) - (prima.rfind("\n") + 1)


def _hover(vecchio, nuovo, base=STUDIO):
    assert base.count(vecchio) == 1, vecchio
    testo, riga, col = _al_cursore(base.replace(vecchio, nuovo))
    doc = yamlpos.parse(testo)
    h = hover.hover(doc, model.build(doc), riga, col)
    return h.contents.value if h else None


# --- hover sulla dichiarazione -----------------------------------------------


def test_hover_su_un_accordo():
    t = _hover("ratio: {list: [2", "rat|io: {list: [2")
    assert "**Corredo `ratio`**" in t and "4 elementi" in t
    assert "[2, 3, 4, 7]" in t
    assert "Accordo" in t and "0..3" in t


def test_hover_su_un_pattern():
    t = _hover("durate: {", "|durate: {")
    assert "3 elementi" in t and "Pattern" in t and "cycle" in t


def test_hover_su_un_corredo_da_ramp():
    t = _hover("scala: {", "sc|ala: {")
    assert "[1, 2, 3, 4]" in t and "`ramp`" in t


@pytest.mark.parametrize("nome, valori, seed", [
    ("pesca", "[5.501862698, 7.600839923, 1.979260348, 1.667493937, 0.317955183]",
     "t:let:pesca"),
    ("fissa", "[6.874629477, 2.726290325, 5.70987407, 2.451138892]", "1988"),
    ("ratio_g", "[3.34954842, 6.933802318, 5.097498475, 5.32003663]",
     "cugini:let:ratio_g"),
])
def test_hover_su_un_corredo_pescato_ha_i_numeri_che_suonano(nome, valori, seed):
    """I numeri li ha dati ``parse_corredo`` del runtime, col seed del blocco."""
    base = STUDIO
    if nome == "ratio_g":       # il seed viene dal nome: quello dei numeri sopra
        base, nome, seed = STUDIO.replace("ratio_g", "ratio"), "ratio", "cugini:let:ratio"
        base = base.replace("  ratio: {list: [2, 3, 4, 7]}\n", "")
        t = _hover("      ratio: {", "      |ratio: {", base)
    else:
        t = _hover(f"  {nome}: {{", f"  |{nome}: {{", base)
    assert valori in t and seed in t


def test_hover_su_un_corredo_lungo_si_ferma():
    t = _hover("lungo: {", "|lungo: {")
    assert "200 elementi" in t and "200]" not in t and len(t) < 700


def test_hover_su_un_corredo_malformato_non_inventa():
    t = _hover("rotto: {", "|rotto: {")
    assert "Corredo `rotto`" in t and "elementi" not in t
    assert "manca 'n'" in t


def test_hover_su_un_corredo_mosso_dice_che_e_a_riposo():
    base = STUDIO + "versions: {a: {x: {ratio: {list: [1, 2]}}}, duration: 6}\n"
    t = _hover("ratio: {list: [2", "|ratio: {list: [2", base)
    assert "[2, 3, 4, 7]" in t and "riposo" in t


def test_hover_su_una_manopola_che_non_e_un_corredo_resta_com_era():
    assert _hover("  d: 4", "  |d: 4") is None


# --- hover dentro un'espressione ---------------------------------------------


@pytest.mark.parametrize("vecchio, nuovo, atteso", [
    ('"d * ratio[0]"', '"d * ra|tio[0]"', "[2, 3, 4, 7]"),
    ('"len(ratio_g)"', '"len(ratio|_g)"', "`ratio_g`"),
    ('ratio_g[i] * durate[i]', 'ratio_g[i] * |durate[i]', "[1, 1, 2]"),
    ('"scala[i]"', '"sca|la[i]"', "[1, 2, 3, 4]"),
])
def test_hover_sul_nome_dentro_una_expr(vecchio, nuovo, atteso):
    assert atteso in _hover(vecchio, nuovo)


@pytest.mark.parametrize("vecchio, nuovo", [
    ('"d * ratio[0]"', '"|d * ratio[0]"'),
    ('"d * ratio[0]"', '"d |* ratio[0]"'),
    ('ratio_g[i] * durate[i]', 'ratio_g[|i] * durate[i]'),
])
def test_hover_sul_resto_di_una_expr_tace(vecchio, nuovo):
    assert _hover(vecchio, nuovo) is None


def test_hover_su_un_corredo_del_let_locale():
    base = STUDIO.replace('base.pan: {expr: "ratio_g[i]"}',
                          'base.pan: {expr: "qui[i]", let: {qui: {list: [5, 6]}}}')
    assert "[5, 6]" in _hover('"qui[i]"', '"q|ui[i]"', base)
    assert "[5, 6]" in _hover("qui: {list", "q|ui: {list", base)


def test_un_gruppo_non_vede_il_corredo_di_un_altro():
    base = STUDIO + "  altri:\n    stack: {density: {base: {expr: \"ratio_g[0]\"}}}\n"
    assert _hover('"ratio_g[0]"', '"ra|tio_g[0]"', base) is None


# --- completamento -----------------------------------------------------------


def _voci(vecchio, nuovo, base=STUDIO):
    assert base.count(vecchio) == 1, vecchio
    testo, riga, col = _al_cursore(base.replace(vecchio, nuovo))
    doc = yamlpos.parse(testo)
    return {i.label: i for i in completion.complete(doc, model.build(doc), riga, col)}


DOCUMENTO = {"d", "doppio", "sagoma", "ratio", "durate", "scala", "pesca",
             "fissa", "rotto", "lungo"}


@pytest.mark.parametrize("vecchio, nuovo, nomi", [
    ('"d * ratio[0]"', '"|"', DOCUMENTO),
    ('"len(ratio_g)"', '"|"', DOCUMENTO | {"ratio_g"}),
    ('"ratio_g[i] * durate[i]"', '"|"', DOCUMENTO | {"ratio_g", "i", "n"}),
    ('"ratio_g[i]"', '"|"', DOCUMENTO | {"ratio_g", "i", "n"}),
    ('"scala[i]"', '"|"', DOCUMENTO | {"ratio_g", "i", "n"}),
    ('"r * d"', '"|"', DOCUMENTO | {"ratio_g", "r"}),
    ('"d * 2"', '"|"', DOCUMENTO - {"doppio"}),
])
def test_si_propongono_i_nomi_che_l_espressione_vede(vecchio, nuovo, nomi):
    assert set(_voci(vecchio, nuovo)) == nomi


@pytest.mark.parametrize("nuovo", [
    '"d * |"', '"d * ra|"', '"ratio[|"', '"d * |', "d * |", "'d * |'",
    '"d * |ratio[0]"',
])
def test_a_meta_scrittura(nuovo):
    """Virgolette aperte, parentesi aperte, niente virgolette."""
    base = STUDIO.replace('{expr: "d * ratio[0]"}', '{expr: @@}')
    assert set(_voci("@@", nuovo, base)) == DOCUMENTO


def test_documento_rotto_dalla_riga_che_si_scrive():
    base = STUDIO.replace('        r: {expr: "ratio_g[i] * durate[i]"}\n', "@@\n")
    assert set(_voci("@@", '        r: {expr: "ratio_g[|', base)) == (
        DOCUMENTO | {"ratio_g", "i", "n"})


def test_un_corredo_si_propone_col_suo_indice():
    it = _voci('"ratio_g[i]"', '"|"')["ratio"]
    assert it.insert_text == "ratio[${1:i}]"
    assert "corredo" in it.detail and "4 elementi" in it.detail
    assert "[2, 3, 4, 7]" in it.documentation.value
    # dove ``i`` non c'e', l'indice e' costante
    assert _voci('"r * d"', '"|"')["ratio"].insert_text == "ratio[${1:0}]"


def test_uno_scalare_si_propone_nudo():
    voci = _voci('"r * d"', '"|"')
    assert voci["d"].insert_text in (None, "d") and "4" in voci["d"].detail
    assert "voce" in voci["r"].detail
    assert "envelope" in voci["sagoma"].detail


def test_dentro_len_solo_i_corredi_e_senza_indice():
    voci = _voci('"len(ratio_g)"', '"len(|)"')
    assert set(voci) == DOCUMENTO - {"d", "doppio", "sagoma"} | {"ratio_g"}
    assert voci["ratio_g"].insert_text in (None, "ratio_g")


def test_l_indice_gia_scritto_non_si_raddoppia():
    voci = _voci('"ratio_g[i]"', '"ra|[i]"')
    assert voci["ratio"].insert_text in (None, "ratio")


def test_i_nomi_del_let_locale():
    base = STUDIO.replace('{expr: "ratio_g[i]"}',
                          '{let: {mio: 3}, expr: "@@"}')
    assert "mio" in _voci("@@", "|", base)


def test_forma_a_blocco():
    base = STUDIO.replace('    base: {expr: "d * ratio[0]"}\n',
                          '    base:\n      expr: "@@"\n')
    assert set(_voci("@@", "|", base)) == DOCUMENTO


@pytest.mark.parametrize("vecchio, nuovo", [
    ('"ratio_g[i]"', '"ratio_g[i]"|'),
    ("  d: 4", "  d: |4"),
    ("study_id: t", "study_id: t # expr: \"|"),
])
def test_fuori_da_una_expr_niente_nomi(vecchio, nuovo):
    assert not {"ratio", "d", "i"} & set(_voci(vecchio, nuovo))


def test_il_nome_sostituisce_solo_cio_che_si_e_scritto():
    """L'intervallo e' esplicito: per certi editor la parola sotto il cursore
    comprende le virgolette che aprono la stringa."""
    it = _voci('"d * ratio[0]"', '"ra|"')["ratio"]
    assert it.text_edit.new_text == "ratio[${1:0}]"
    r = it.text_edit.range
    assert r.end.character - r.start.character == len("ra")


@pytest.mark.parametrize("scritto", ["mix(d, |", "d * |", "ratio[0] * |"])
def test_a_blocco_senza_virgolette(scritto):
    base = STUDIO.replace('    base: {expr: "d * ratio[0]"}\n',
                          "    base:\n      expr: @@\n")
    assert set(_voci("@@", scritto, base)) == DOCUMENTO


def test_il_let_di_una_strategy_a_chiave_puntata():
    base = STUDIO.replace('base.volume.expr: "scala[i]"',
                          'base.volume.expr: "qui[i]"\n'
                          '        base.volume.let: {qui: {list: [5, 6]}}')
    assert "qui" in _voci('"qui[i]"', '"|"', base)
    assert "[5, 6]" in _hover('"qui[i]"', '"q|ui[i]"', base)


def test_una_manopola_iniettata_vince_sul_let_del_nodo():
    """Al runtime l'iniezione sostituisce per nome anche dentro il ``let``."""
    base = STUDIO.replace('{expr: "ratio_g[i]"}',
                          '{let: {scala: {list: [9, 9]}}, expr: "scala[ i]"}')
    assert "[1, 2, 3, 4]" in _hover('"scala[ i]"', '"sc|ala[ i]"', base)


@pytest.mark.parametrize("apre", ['"', "'", "[", "("])
def test_le_aperture_non_aprono_la_lista_altrove(apre):
    doc = yamlpos.parse(STUDIO)
    m = model.build(doc)
    assert completion.complete(doc, m, 4, 4, trigger=apre) == []
    assert completion.complete(doc, m, 4, 4) != []
