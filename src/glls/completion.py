"""Completamento contestuale per ``study.yml``.

Il contesto si inferisce dal testo (indentazione), non dal parse: mentre si
digita una chiave nuova il documento e' quasi sempre sintatticamente rotto.
La catena delle chiavi antenate si ricostruisce risalendo le righe con indent
minore; se il documento (senza la riga corrente) parsa, le chiavi gia'
presenti nel mapping vengono escluse dalle proposte.
"""
from __future__ import annotations

import os
import re
from typing import Any, List, Optional, Tuple

from lsprotocol import types

from . import engine_info as EI
from . import espressioni, schema, yamlpos
from .merged import axis_slot
from .model import StudyModel, build

_KEY_RE = re.compile(r"^(\s*)(?:-\s+)?([^\s#][^:#]*?):(\s|$)")
_ITEM_RE = re.compile(r"^(\s*)-\s")

#: Aprono la lista solo dentro un'espressione: altrove sarebbero rumore.
EXPR_TRIGGERS = ('"', "'", "[", "(")

_KIND = {
    "keyword": types.CompletionItemKind.Module,
    "property": types.CompletionItemKind.Property,
    "macro": types.CompletionItemKind.Function,
    "string": types.CompletionItemKind.File,
    "internal": types.CompletionItemKind.Text,
    "deprecated": types.CompletionItemKind.Text,
}

# Kind che lo schema conosce ma il completamento non propone: ``internal`` e'
# scritto dal resolver, ``deprecated`` e' una chiave *vietata* tenuta nello
# schema solo per poterla diagnosticare con precisione (e spiegare all'hover
# dove e' finita) invece di liquidarla come sconosciuta.
_NOT_PROPOSED = frozenset({"internal", "deprecated"})


def infer_context(text: str, line: int, character: int) -> Tuple[Tuple[str, ...], str, Optional[str], str]:
    """(path antenati, modo, chiave corrente, prefisso digitato).

    ``modo`` e' ``"key"`` (si sta scrivendo una chiave) o ``"value"`` (il
    cursore e' dopo i due punti di ``chiave:``).
    """
    lines = text.splitlines()
    cur = lines[line][:character] if line < len(lines) else ""
    stripped = cur.lstrip()
    indent = len(cur) - len(stripped)

    in_item = False
    m_item = _ITEM_RE.match(cur) or re.match(r"^(\s*)-$", cur)
    if m_item:
        in_item = True
        indent = len(m_item.group(1))

    mode = "key"
    key: Optional[str] = None
    prefix = stripped
    m = _KEY_RE.match(cur)
    if m and ":" in cur[len(m.group(1)):]:
        colon = cur.index(":", len(m.group(1)))
        if character > colon:
            mode = "value"
            key = m.group(2).strip()
            prefix = cur[colon + 1:].lstrip()
    if mode == "key" and in_item:
        mode = "item"
        prefix = stripped.lstrip("- ").strip()

    # risale gli antenati: chiavi con indent strettamente minore
    path: List[str] = []
    want = indent
    for i in range(line - 1, -1, -1):
        raw = lines[i]
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        km = _KEY_RE.match(raw)
        if not km:
            continue
        k_indent = len(km.group(1))
        # un item di lista sopra abbassa il livello effettivo
        if _ITEM_RE.match(raw) and k_indent < want:
            continue
        if k_indent < want:
            path.append(km.group(2).strip())
            want = k_indent
            if want == 0:
                break
    path.reverse()
    return tuple(path), mode, key, prefix


def _existing_keys(text: str, line: int, path: Tuple[str, ...]) -> set:
    """Chiavi gia' presenti nel mapping (parse col la riga corrente rimossa)."""
    lines = text.splitlines()
    if line < len(lines):
        lines = lines[:line] + [""] + lines[line + 1:]
    doc = yamlpos.parse("\n".join(lines))
    value = doc.get(path) if doc.data is not None else None
    return set(value) if isinstance(value, dict) else set()


def _samples(root_hint: Optional[str], samples_dir: str) -> List[str]:
    if not root_hint:
        return []
    d = root_hint
    for _ in range(6):
        cand = os.path.join(d, samples_dir)
        if os.path.isdir(cand):
            try:
                return sorted(
                    f for f in os.listdir(cand)
                    if f.lower().endswith((".wav", ".aif", ".aiff", ".flac"))
                )
            except OSError:
                return []
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return []


def _item(label: str, doc: str = "", kind: types.CompletionItemKind = types.CompletionItemKind.Value,
          snippet: Optional[str] = None, sort: str = "5") -> types.CompletionItem:
    return types.CompletionItem(
        label=label,
        kind=kind,
        sort_text=sort + label,
        documentation=types.MarkupContent(kind=types.MarkupKind.Markdown, value=doc) if doc else None,
        insert_text=snippet if snippet else None,
        insert_text_format=types.InsertTextFormat.Snippet if snippet else None,
        filter_text=label,
    )


def complete(
    doc: yamlpos.Document,
    m: StudyModel,
    line: int,
    character: int,
    file_dir: Optional[str] = None,
    trigger: Optional[str] = None,
) -> List[types.CompletionItem]:
    in_expr = espressioni.cursore(doc.text, line, character)
    if in_expr is not None:
        return _complete_expr(in_expr, line, character)
    if trigger in EXPR_TRIGGERS:
        return []
    path, mode, key, _prefix = infer_context(doc.text, line, character)
    if mode == "value" and key:
        return (_enumerated_items(doc, m, path + (key,), line)
                or _complete_value(doc, m, path, key, file_dir))
    if mode == "item":
        return (_enumerated_items(doc, m, path, line)
                or _complete_item(doc, m, path))
    return _complete_key(doc, m, path, line)


def _complete_expr(c: espressioni.Cursore, line: int,
                   character: int) -> List[types.CompletionItem]:
    """I nomi che l'espressione sotto il cursore vede. Un corredo si legge per
    indice, e si propone gia' con le quadre; dentro ``len(`` va nudo, ed e'
    l'unica cosa che ci sta."""
    in_len = re.search(r"\blen\(\s*\w*$", c.prima) is not None
    ha_indice = re.match(r"\w*\s*\[", c.dopo) is not None
    voce = espressioni.vede_la_voce(c.path)
    scritto = re.search(r"\w*$", c.prima)
    inizio = character - len(scritto.group() if scritto else "")

    out = []
    for v in espressioni.nomi_visti(c.doc, c.path).values():
        if in_len and not v.corredo:
            continue
        indice = v.corredo and not in_len and not ha_indice
        item = _item(v.nome,
                     espressioni.scheda_corredo(v)
                     if v.corredo and v.livello != espressioni.VOCE else "",
                     types.CompletionItemKind.Variable,
                     f"{v.nome}[${{1:{'i' if voce else '0'}}}]" if indice else None,
                     sort="1" if v.corredo else "2")
        item.detail = espressioni.dettaglio(v)
        out.append(item)
    if voce and not in_len:
        for nome, che in (("i", "indice della voce, da 0"),
                          ("n", "quante voci genera lo spread")):
            item = _item(nome, kind=types.CompletionItemKind.Constant, sort="0")
            item.detail = che
            out.append(item)
    for item in out:
        # il range e' esplicito: per l'editor la parola puo' comprendere le
        # virgolette che aprono la stringa
        item.text_edit = types.TextEdit(
            range=types.Range(types.Position(line, inizio),
                              types.Position(line, character)),
            new_text=item.insert_text or item.label)
    return out


def _complete_key(doc: yamlpos.Document, m: StudyModel,
                  path: Tuple[str, ...], line: int) -> List[types.CompletionItem]:
    ctx = schema.context_for_path(path, frozenset(m.axes))
    items: List[types.CompletionItem] = []
    present = _existing_keys(doc.text, line, path)

    for k in schema.keys_for(ctx):
        if k.name in present or k.kind in _NOT_PROPOSED:
            continue
        snippet = k.snippet
        insert = snippet if snippet else (k.name + ": ")
        items.append(_item(
            k.name, k.doc, _KIND.get(k.kind, types.CompletionItemKind.Property),
            snippet=insert if snippet else None, sort="2",
        ))
        if not snippet:
            items[-1].insert_text = insert

    # contesti a chiavi dinamiche
    if ctx == "stack":
        for name, ax in zip(_axis_names(doc, m), m.axes.values()):
            if name in present:
                continue
            items.append(_item(
                name,
                f"Camminata-X per l'asse **{name}** (`{ax.path or '?'}`): la X "
                "possiede n, la Y va dichiarata come banda senza n.",
                types.CompletionItemKind.Class,
                snippet=f"{name}:\n  base: ${{1:5}}\n  range: ${{2:2}}",
                sort="1",
            ))
    elif ctx == "axes":
        # i path engine come chiavi d'asse dirette (anche dotted): senza
        # 'path:' il path e' la chiave stessa (granstudies #32)
        for dotted in EI.AXIS_PATHS:
            if dotted in present:
                continue
            info = EI.PARAMS[dotted]
            items.append(_item(
                dotted,
                f"Asse su `{dotted}` (path derivato dalla chiave). {info.doc} "
                f"— {EI.bounds_phrase(info)}",
                types.CompletionItemKind.Class,
                snippet=f"{dotted}:\n  ",
                sort="2",
            ))
        items.append(_item(
            "nuovo_asse",
            "Snippet: nuovo asse con alias esplicito ('path:' diverso dalla "
            "chiave) e banda.",
            types.CompletionItemKind.Class,
            snippet="${1:alias}:\n  path: ${2:density}\n  baseline: ${3:20}\n"
                    "  n: ${4:40}\n  base: ${5:5}\n  range: ${6:10}",
            sort="3",
        ))
    elif ctx == "over":
        for dotted in _over_paths(m):
            if dotted not in present:
                items.append(_item(dotted, "", types.CompletionItemKind.Reference,
                                   snippet=dotted + ":\n  ", sort="2"))
        # forme puntate terminali: il marcatore come suffisso dopo il path
        # (equivalgono alla forma annidata; la disambiguazione le tiene
        # distinte dalle strategy a valore-dict, che restano annidate)
        for label, snip, doc_md in _over_dotted_terminals(m):
            if label not in present:
                items.append(_item(label, doc_md, types.CompletionItemKind.Reference,
                                   snippet=snip, sort="3"))
    elif ctx == "for_each_state":
        for dotted in _over_paths(m) + [f"axes.{name}.values" for name in m.axes]:
            if dotted not in present:
                items.append(_item(
                    dotted, "Path puntato: lo stato assegna qui il suo valore.",
                    types.CompletionItemKind.Reference,
                    snippet=dotted + ": ", sort="3"))
    elif ctx == "for_each":
        items.append(_item(
            "asse_a_stati",
            "Snippet: asse esterno a **stati nominati** — "
            + schema.FOR_EACH_STATES_DOC,
            types.CompletionItemKind.Class,
            snippet="${1:griglia}:\n  ${2:fitta}: {${3:base.volume}: ${4:0}}\n"
                    "  ${5:rada}: {}",
            sort="2",
        ))
        # la manopola singola ha per nome un path nel documento: i parametri
        # engine sotto ``base.`` sono i piu' probabili, e scriverli a memoria
        # e' dove si dimentica il prefisso
        for dotted in EI.AXIS_PATHS:
            path_key = "base." + dotted
            if path_key in present:
                continue
            info = EI.PARAMS[dotted]
            items.append(_item(
                path_key,
                f"Asse esterno su `{path_key}`: una cartella per valore. "
                f"{info.doc} — {EI.bounds_phrase(info)}",
                types.CompletionItemKind.Reference,
                snippet=f"{path_key}: [${{1}}]",
                sort="3",
            ))
    elif ctx == "spread":
        # 'n' nel tempo: la forma si scrive in fretta ma la conseguenza (il
        # gate sul volume) non si indovina — vale uno snippet suo
        if "n" not in present:
            items.append(_item(
                "n_nel_tempo",
                "Snippet: **`n` come envelope** — le voci entrano ed escono "
                "nel tempo.\n\n" + schema.SPREAD_N_ENV_DOC,
                types.CompletionItemKind.Class,
                snippet="n: [[0, ${1:1}], [1, ${2:4}]]",
                sort="3",
            ))
        # forma dotted di ``over``: ``over.<path>`` al primo livello, dopo le
        # chiavi letterali (equivale a ``over:`` annidato)
        for label, snip, doc_md in _over_dotted_terminals(m):
            dotted = "over." + label
            if dotted not in present:
                items.append(_item(dotted, doc_md + " (Forma dotted di `over`.)",
                                   types.CompletionItemKind.Reference,
                                   snippet="over." + snip, sort="4"))
    elif ctx == "let":
        # i nomi delle manopole sono liberi: l'unica cosa da proporre e' la
        # forma del valore piu' difficile da scrivere a memoria (posizionale)
        items.append(_item(
            "manopola_ciclica",
            "Snippet: **forma compatta a cicli** come valore di manopola "
            "(ventaglio asimmetrico ripetuto).\n\n" + schema.COMPACT_ENV_DOC,
            types.CompletionItemKind.Class,
            snippet="${1:s}: [[[0, ${2:0}], [${3:25}, ${4:1}]], 1, ${5:4}, "
                    "'${6|linear,cubic,step|}', null, ${7|true,false|}]",
            sort="3",
        ))
    elif ctx == "streams":
        items.append(_item(
            "ventaglio",
            "Snippet: entry-spread che genera n stream.",
            types.CompletionItemKind.Class,
            snippet="${1:ventaglio}:\n  spread:\n    n: ${2:8}\n    over:\n"
                    "      ${3:base.onset}:\n        ramp: {start: ${4:0}, step: ${5:2}}",
            sort="3",
        ))
    return items


def _over_paths(m: StudyModel) -> List[str]:
    out: List[str] = []
    for dotted in EI.AXIS_PATHS:
        out.append("base." + dotted)
    for name in m.axes:
        out += [f"axes.{name}.baseline", f"axes.{name}.base", f"axes.{name}.range",
                f"axes.{name}.n", f"axes.{name}.seed"]
    for name in m.walks:
        out += [f"stack.{name}.seed", f"stack.{name}.base", f"stack.{name}.range"]
    return out


def _over_dotted_terminals(m: StudyModel):
    """Forme puntate terminali per l'autocomplete di ``spread.over``.

    Il marcatore ``values``/``expr`` come suffisso di un path engine, con lo
    snippet del valore terminale: e' la notazione a punti equivalente alla
    forma annidata, coerente con l'espansione degli override di stream."""
    for dotted in EI.AXIS_PATHS:
        base = "base." + dotted
        yield (f"{base}.values",
               f"{base}.values: [${{1}}]",
               "Lista esplicita di valori (uno per stream generato).")
        yield (f"{base}.expr",
               f'{base}.expr: "${{1:i}}"',
               "Espressione su `i`/`n` (indice e conteggio degli stream).")


def _complete_value(doc: yamlpos.Document, m: StudyModel, path: Tuple[str, ...],
                    key: str, file_dir: Optional[str]) -> List[types.CompletionItem]:
    ctx = schema.context_for_path(path, frozenset(m.axes))
    k = schema.key_in(ctx, key)
    items: List[types.CompletionItem] = []
    if k and k.values:
        for v in k.values:
            doc_md = EI.WINDOWS.get(v, "") if key == "envelope" else ""
            if key == "unit" and v in EI.X_UNITS:
                doc_md = EI.X_UNITS[v]
            if key == "path" and v in EI.PARAMS:
                info = EI.PARAMS[v]
                doc_md = f"{info.doc} — {EI.bounds_phrase(info)}"
            items.append(_item(v, doc_md, types.CompletionItemKind.EnumMember, sort="1"))
    if key == "sample":
        samples_dir = doc.get(("samples_dir",), "samples") or "samples"
        for f in _samples(file_dir, str(samples_dir)):
            items.append(_item(f, "", types.CompletionItemKind.File, sort="1"))
    # forme di envelope posizionali dell'engine: si scrivono a memoria male, e
    # il BP group in particolare non ha una chiave su cui appendere l'enum di
    # ``interp`` — lo snippet e' il posto dove offrirlo
    if _engine_env_path(path, key) is not None:
        items.append(_item(
            "zona_interp",
            "Snippet: **BP group** `[points, interp]` — macrozona con "
            "interpolazione propria e tempi assoluti.\n\n" + schema.BP_GROUP_DOC,
            types.CompletionItemKind.Class,
            snippet="[[[${1:0}, ${2:0}], [${3:1}, ${4:30}]], "
                    "'${5|linear,cubic,step|}']",
            sort="3",
        ))
    return items


def _engine_env_path(path: Tuple[str, ...], key: str) -> Optional[str]:
    """Path engine dotted se ``key`` sotto ``path`` e' un parametro che accetta
    un envelope (dentro ``base:`` o ``streams.*.base:``)."""
    parts = list(path)
    while parts and parts[0] == "streams":
        parts = parts[2:]
    if not parts or parts[0] != "base":
        return None
    dotted = ".".join([*(str(p) for p in parts[1:]), key])
    return dotted if dotted in EI.PARAMS else None


def _enumerated_items(doc: yamlpos.Document, m: StudyModel, path: Tuple[str, ...],
                      line: int) -> List[types.CompletionItem]:
    """I valori di un asse a dominio enumerato, in ``baseline`` e ``values``.

    Una lista aperta (``values: [``) e' YAML rotto e il modello e' vuoto: se
    l'asse ha un alias, il suo ``path`` si legge togliendo la riga che si sta
    scrivendo."""
    if doc.data is None or doc.syntax_error is not None:
        lines = doc.text.splitlines()
        lines[line:line + 1] = [""]
        m = build(yamlpos.parse("\n".join(lines)))
    dom = EI.enumerated_domain(axis_slot(m, path))
    if dom is None:
        return []
    return [_item(str(v), EI.WINDOWS.get(str(v), ""),
                  types.CompletionItemKind.EnumMember, sort="1")
            for v in dom.values]


def _axis_names(doc: yamlpos.Document, m: StudyModel) -> List[str]:
    """I nomi d'asse com'erano scritti: ``on:`` nei dati e' ``True``."""
    return [str(doc.written_path(("axes", name))[-1]) for name in m.axes]


def _complete_item(doc: yamlpos.Document, m: StudyModel,
                   path: Tuple[str, ...]) -> List[types.CompletionItem]:
    # item di lista: orderings -> nomi d'asse
    if path and path[-1] == "orderings":
        names = _axis_names(doc, m)
        return [
            _item(f"[{', '.join(names)}]", "Permutazione completa degli assi.",
                  types.CompletionItemKind.Value, sort="1")
        ] + [_item(name, "", types.CompletionItemKind.Class, sort="2") for name in names]
    if path and path[-1] == "orders":
        return [_item(str(i), f"Ordine {i}: {'un asse alla volta' if i == 1 else f'{i}-uple di assi'}.",
                      types.CompletionItemKind.Value, sort="1")
                for i in range(1, max(2, len(m.axes) + 1))]
    return []
