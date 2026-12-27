"""Documenti su cui gl-ls e il runtime davano esiti diversi (gl-ls #79).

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
