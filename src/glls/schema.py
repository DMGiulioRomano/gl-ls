"""Schema dichiarativo di ``study.yml``: contesti, chiavi, doc, enum, snippet.

Ogni posizione del documento appartiene a un *contesto* (root, axis, walk,
sweep, ...); ogni contesto elenca le chiavi ammesse con la documentazione
markdown mostrata in hover/completion. ``context_for_path`` mappa un key-path
concreto al contesto, gestendo la simmetria degli override di stream (che
rispecchiano il documento top-level) e la ricorsione dei generatori annidati
negli Env.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import engine_info as EI
from .for_each import GEN_VOCAB

KeyPath = Tuple[object, ...]


@dataclass(frozen=True)
class Key:
    name: str
    doc: str
    values: Optional[List[str]] = None      # enum per il completamento del valore
    snippet: Optional[str] = None           # insertText (formato snippet LSP)
    kind: str = "property"                  # semantic token / completion kind


def _k(name: str, doc: str, **kw) -> Key:
    return Key(name=name, doc=doc, **kw)


# ---------------------------------------------------------------------------
# Vocabolario condiviso dei generatori/Env (riusato in piu' contesti).

_GEN_DOC = {
    "values": "**Generatore Y — lista esplicita.** I valori cosi' come sono "
              "(rimpiazza, non concatena). Possiede `n` (= len).\n\n"
              "Marca la **Famiglia 1**: la lista si legge **per indice**, la "
              "posizione k e' l'elemento k. Se invece i valori devono "
              "diventare i breakpoint di un envelope su tempi equispaziati, "
              "il ruolo si dichiara con `linear_env:`.",
    "linear_env": "**Wrapper di ruolo — forma nel tempo (Famiglia 2).** I "
                  "valori diventano i **breakpoint** di un envelope su tempi "
                  "equispaziati, e il valore in mezzo esce "
                  "dall'interpolazione.\n\n"
                  "Dentro ci sta l'intero vocabolario dei generatori — lista "
                  "letterale, `values`, `ramp`, banda — che dice solo *da "
                  "dove vengono i numeri*; il wrapper dice *come si leggono*. "
                  "`type`/`curve` stanno **accanto** al wrapper, non dentro: "
                  "descrivono l'envelope prodotto, non il generatore.\n\n"
                  "Serve nei tre contesti in cui la posizione non basta a "
                  "disambiguare: un bordo di `Env`, un `let:` di documento o "
                  "di gruppo, un bundle di `versions:` Forma 2. Es. "
                  "`{linear_env: [0, 1, 0], type: step}`.",
    "list": "**Il corredo — una lista letta per indice.** Una lista "
            "**nominata**, dichiarata in un `let:` di documento o di gruppo e "
            "letta solo per indice da un'espressione: `ratio[0]` la "
            "fondamentale, `ratio[i]` il valore di questa voce.\n\n"
            "Dentro ci sta il vocabolario dei generatori, ma **un corredo "
            "possiede la propria lunghezza**: passano la lista letterale, "
            "`values`, il `ramp` pieno `{start, stop, step}` e la banda con "
            "`n` esplicito; non il `ramp` parziale ne' la banda senza `n`.\n\n"
            "Una lista non e' mai un valore: puo' comparire solo come "
            "`nome[expr]` o `len(nome)`.",
    "cycle": "**La politica del corredo: accordo o pattern.** Assente o "
             "`false` = **accordo**, un insieme fisso: un indice fuori range "
             "e' errore. `true` = **pattern**, periodico per natura: l'indice "
             "si avvolge (`i % len`), e il quinto elemento di quattro *e'* il "
             "primo.\n\n"
             "Non e' un flag di comodo, sono due oggetti compositivi diversi. "
             "Vale solo accanto a `list:`.",
    "ramp": "**Generatore Y — rampa aritmetica** `{start, stop, step}`. "
            "`step > 0` (la direzione si deduce da start/stop); `step` e' un "
            "Env: con step mobile la rampa accelera o ritarda.",
    "base": "**Banda — estremo inferiore** di `[base, base+range]`. La presenza "
            "di `base` marca il generatore-banda. E' un **Env**: scalare · "
            "`[a, b]` · `[[t, v], ...]` (t in [0,1]) · `{type, points, curve}` "
            "· nodo generatore annidato · nodo-expr `{expr, let}`.",
    "range": "**Banda — ampiezza** (default 0 = banda collassata: la sequenza "
             "segue `base` deterministicamente). Env come `base`; un valore "
             "negativo in un punto della sequenza e' errore.",
    "n": "**Quanti valori** pescare nella banda (>= 1). Ricorda la "
         "*n-ownership*: con la camminata-X in `stack:` la X possiede `n` e "
         "la banda va dichiarata **senza** `n`.",
    "seed": "Seed della banda (riproducibilita'). Default: `axes.seed` globale, "
            "poi auto-derivazione stabile per-stream (decorrelazione gratuita).",
    "distribution": "Come si pesca dentro la banda: `uniform` (default, "
                    "equiprobabile) | `gaussian` (media al centro banda, "
                    "sigma = larghezza/6, clamp ai bordi).",
    "drift": "Pescaggio **correlato** (random walk): `precedente + passo` "
             "invece di estrazioni indipendenti. `{step, seed?}`; `step` e' "
             "frazione della banda corrente, Env. Riflessione ai bordi.",
    "expr": "**Nodo-expr**: Env calcolato da un'espressione aritmetica su "
            "sagome e scalari. Grammatica: numeri, nomi, `+ - * / **`, meno "
            "unario, parentesi. Env⊙scalare agisce sulle y; Env⊙Env e' "
            "errore. **Sempre tra virgolette.**",
    "let": "Nomi in scope per `expr`: scalari, forme *statiche* di Env, "
           "oppure altri nodi-expr `{expr, let}` (risoluzione lazy alla prima "
           "referenza: l'ordine non conta, un `let` interno ombreggia, i "
           "cicli sono errore). Niente nodi-generatore.",
    "type": "Interpolazione dei breakpoint dell'Env: `linear` | `step` "
            "(niente cubic nelle bande).",
    "points": "Breakpoint `[[t, v], ...]` con `t` in `[0, 1]`, hold fuori dai bordi.",
    "curve": "Piega non lineare del segmento (`u' = u^k`): 1 = lineare, >1 "
             "parte lento e accelera, <1 parte ripido. Deve essere > 0; con "
             "`type: step` e' errore.",
}

_ENV_KEYS = [
    _k("type", _GEN_DOC["type"], values=["linear", "step"], kind="macro"),
    _k("points", _GEN_DOC["points"], kind="macro"),
    _k("curve", _GEN_DOC["curve"], kind="macro"),
    _k("values", _GEN_DOC["values"], kind="macro"),
    _k("ramp", _GEN_DOC["ramp"], kind="macro",
       snippet="ramp: {start: ${1:5}, stop: ${2:100}, step: ${3:5}}"),
    _k("n", _GEN_DOC["n"], kind="macro"),
    _k("base", _GEN_DOC["base"], kind="macro"),
    _k("range", _GEN_DOC["range"], kind="macro"),
    _k("seed", _GEN_DOC["seed"], kind="macro"),
    _k("distribution", _GEN_DOC["distribution"], values=EI.DISTRIBUTIONS, kind="macro"),
    _k("drift", _GEN_DOC["drift"], kind="macro",
       snippet="drift:\n  step: ${1:0.1}"),
    _k("expr", _GEN_DOC["expr"], kind="macro", snippet='expr: "${1:env * 50}"'),
    _k("let", _GEN_DOC["let"], kind="macro"),
]

# I wrapper di **ruolo**, che non appartengono al vocabolario condiviso: quello
# dice da dove vengono i numeri, questi dicono come si leggono. Valgono dove la
# lista si legge **per tempo** o **per indice per nome** — il valore di una
# manopola di ``let:`` e i bordi di un ``Env`` — e **non** in Famiglia 1, dove
# la posizione gia' disambigua: assi, strategy di ``spread.over``, ``versions``
# Forma 1, ``percorso.onset``. Proporli li' sarebbe suggerire l'errore che il
# runtime rifiuta.
_ROLE_KEYS = [
    _k("linear_env", _GEN_DOC["linear_env"], kind="macro",
       snippet="linear_env: [${1:0}, ${2:1}, ${3:0}]"),
    _k("list", _GEN_DOC["list"], kind="macro",
       snippet="list: [${1:2}, ${2:3}, ${3:4}, ${4:7}]"),
    _k("cycle", _GEN_DOC["cycle"], values=["true", "false"], kind="macro"),
]

# Manopole ``let:`` a tre livelli (documento / gruppo / voce). Il blocco lega
# nomi a valori riusati dalle espressioni; il livello ne cambia i valori
# ammessi e le regole di scope (vedi diagnostics._check_let_blocks).
_LET_DOC_DOCUMENT = (
    "**Manopole di documento.** Blocco `let: {nome: valore}` sibling di "
    "`base:`/`axes:`/`stack:`/`versions:`: nomi in scope su tutto il documento "
    "(ogni gruppo e voce li vede). Valori ammessi: scalare, envelope disegnato "
    "`[[t, v], ...]`, banda/`ramp`/`values` (compilati in envelope una volta), "
    "**forma compatta a cicli** `[pattern, 1, n_reps, ...]`, nodo-expr derivato "
    "che referenzia altre manopole. Una manopola non "
    "referenziata da nessuna espressione e' un errore; un gruppo/una voce non "
    "puo' ridichiararne il nome (ombreggiamento)."
)
_LET_DOC_GROUP = (
    "**Manopole di gruppo.** Blocco `let:` in una entry di `streams:`: nomi in "
    "scope per lo stream (e per il suo `spread.let`). Stessi valori del `let:` "
    "di documento (inclusa la **forma compatta a cicli**); non puo' "
    "ridichiarare un nome gia' definito nel `let:` di "
    "documento. Due gruppi diversi possono usare lo stesso nome (fratelli)."
)
# Forma compatta a cicli dell'engine (``yaml.md`` §5) come valore di ``let:``:
# la sintassi e' posizionale, quindi la doc va letta come una legenda.
COMPACT_ENV_DOC = (
    "**Forma compatta a cicli** — `[pattern, end_time, n_reps, interp?, "
    "time_dist?, wrap?]`, la sintassi loop dell'engine ammessa dovunque lo "
    "studio accetti un Env: valore di `let:`, `base`/`range` di banda e "
    "camminata, `drift.step`. Il `pattern` e' una lista di coppie `[x%, y]` con la X "
    "in **percentuale del ciclo**; il ciclo si ripete `n_reps` volte sull'arco "
    "e si espande in breakpoint alla risoluzione delle manopole (a valle e' un "
    "Env statico come ogni altro). E' l'unico modo di scrivere un ventaglio "
    "**asimmetrico** ripetuto — vertice al 25%, rientro lento — che `values:` "
    "non sa dare (tempi equispaziati per costruzione).\n\n"
    "Valgono due vincoli propri dello studio, in ogni posizione:\n"
    "- **`end_time` deve essere `1`**: l'Env vive su un asse *normalizzato* in "
    "[0, 1], non in secondi (un `end_time` in secondi mette i breakpoint "
    "tutti oltre il bordo, appiattiti in hold **senza errore**);\n"
    "- i punti del pattern devono essere **coppie**: il tipo per-punto "
    "(3-tuple dell'engine) non esiste in un Env di studio, dove `type` e' "
    "globale — e' il quarto elemento posizionale.\n\n"
    "Posizionali: `interp` = `linear` | `cubic` | `step`; `time_dist` = "
    "`linear`, `exponential`/`exp`, `logarithmic`/`log`, `geometric`/`geo`, "
    "`power`, o dict `{type, ...}`; `wrap` = booleano. Il quinto elemento "
    "`null` esiste solo per raggiungere il sesto."
)
# ``duration:`` top-level (granstudies #42): non e' piu' una chiave dello
# studio. Faceva tre lavori diversi e ora ognuno sta accanto alla cosa di cui
# e' la durata — la tabella e' il modo piu' corto di dirlo.
DURATION_DEPRECATED_DOC = (
    "**Chiave vietata.** `duration:` non e' (piu') una chiave top-level dello "
    "studio: la durata del **documento** e' dedotta, `max(onset + duration)` "
    "sugli stream costruiti, non dichiarata. Simmetrica al divieto di "
    "`onset:` top-level.\n\n"
    "Faceva tre lavori insieme — default della durata di stream, passo di "
    "concatenazione di `versions:`, durata del documento nel ramo discrete. "
    "Le quattro `duration` di oggi:\n\n"
    "| Cos'e' | Dove si scrive |\n"
    "|---|---|\n"
    "| durata di **uno stream** (default di documento) | `base.duration` |\n"
    "| durata di **uno stream** (override) | `duration:` di una entry di "
    "`streams:` |\n"
    "| durata / **passo** di una versione | `versions.duration` |\n"
    "| durata di una **istanza** di percorso | `percorso.duration` (o dedotta "
    "da `arco`/`passo`) |\n"
    "| durata del **documento** | *non si scrive*: `max(onset + duration)` |\n\n"
    "Il runtime la rifiuta con `SpecError` in tutti i rami "
    "(`study_spec.reject_top_level_duration`), anche dentro `versions:` e "
    "`percorso:`. Quick fix disponibile: spostala dove ora vive."
)
# BP group dell'engine (``yaml.md`` §2.7, PGE #64): come la forma compatta e'
# posizionale, quindi la doc e' una legenda — e la cosa da dire subito e' che i
# tempi sono assoluti, perche' e' l'unica forma di envelope dove NON sono ne'
# percentuali del ciclo ne' normalizzati.
BP_GROUP_DOC = (
    "**BP group** — `[points, interp]`: un run di breakpoint avvolto in un "
    "gruppo che dichiara l'interpolazione della **propria macrozona**, "
    "simmetrico ai loop block. Si usa da solo (envelope a una zona) o dentro "
    "un envelope misto, accanto a loop block e breakpoint nudi:\n\n"
    "```yaml\n"
    "density: [[[0.0, 0], [0.5, 30], [1.0, 5]], 'cubic']\n"
    "density: [\n"
    "  [[[0.0, 0], [0.2, 12]], 'cubic'],      # macrozona cubic\n"
    "  [[[0, 8], [50, 18], [100, 8]], 0.7, 4, 'linear'],   # loop block\n"
    "  [[[0.75, 6], [1.0, 0]], 'step'],       # macrozona step\n"
    "]\n"
    "```\n\n"
    "- i `points` sono `[t, v]` o `[t, v, type]` con **tempi assoluti** — non "
    "percentuali del ciclo come il `pattern` della forma compatta;\n"
    "- `interp` = `linear` | `cubic` | `step`, e governa i soli segmenti "
    "**interni**: n punti = n-1 segmenti (quindi un gruppo con meno di 2 punti "
    "e' un errore). Il gap in uscita resta al default globale, e l'interp del "
    "gruppo **non** diventa il tipo globale dell'envelope;\n"
    "- un `type` per-punto fa override dell'interp del gruppo per il suo "
    "segmento;\n"
    "- se il primo punto non e' oltre l'ultimo breakpoint della zona "
    "precedente, l'engine trasla il bordo di `DISCONTINUITY_OFFSET` **senza "
    "segnalarlo** (come per i loop block);\n"
    "- niente annidamento: ne' gruppi dentro pattern compatti ne' viceversa.\n\n"
    "Disambiguazione: il BP group e' l'unica lista a **2 elementi** con il "
    "primo lista di punti e il secondo stringa (un breakpoint `[t, v]` ha il "
    "primo numerico, un loop block ha 3-6 elementi)."
)
# ``deviation_probability`` (PGE #204: si chiamava ``dephase``). La doc dice
# subito la trappola, perche' e' la scrittura che piu' somiglia a «non voglio
# deviazione» e fa l'opposto.
DEVIATION_PROBABILITY_DOC = (
    "**Probabilita' per-grano di applicare le deviazioni** (`_range` e "
    "compagnia). Cinque scritture, tre delle quali si somigliano e non "
    "significano la stessa cosa:\n\n"
    "| Scrittura | Cosa fa |\n"
    "|---|---|\n"
    "| assente | i `_range` dichiarati sono sempre attivi |\n"
    "| `false` | idem: nessuna probabilita', solo i range espliciti |\n"
    "| **scritta e lasciata vuota** (`null`) | **jitter implicito**, ~1% dei "
    "grani — non e' «assente» |\n"
    "| `0-100` | probabilita' globale |\n"
    "| envelope | probabilita' che varia nel tempo |\n"
    "| `{<chiave>: ...}` | per-parametro: volume, pan, duration, envelope, "
    "reverse, read_direction, pointer, pitch |\n\n"
    "Da PGE v8 un corpo che **non si costruisce come envelope** (lista vuota, "
    "lista di non-breakpoint, dict che non e' ne' envelope ne' per-parametro) "
    "e' un `InvalidFieldValueError`: prima ricadeva su `AlwaysGate`, cioe' il "
    "100% dei grani — il gate piu' lontano da quanto scritto."
)
# ``dephase``: rinominata da PGE #204 **senza alias di compatibilita'**, quindi
# oggi la chiave non e' un sinonimo — e' una chiave che nessuno legge.
DEPHASE_DEPRECATED_DOC = (
    "**Chiave morta.** Rinominata `deviation_probability` da PGE v7.0.0 "
    "(#204) **senza alias di compatibilita'**: l'engine non la legge piu' e "
    "non se ne lamenta, quindi lo stream perde in silenzio la probabilita' "
    "che si voleva dichiarare. Quick fix disponibile: rinominala.\n\n"
    + DEVIATION_PROBABILITY_DOC
)
# ``pointer.loop_unit`` (engine #222, PGE v9): il pezzo che sorprende non e' il
# vocabolario ma la fine dell'ereditarieta', quindi la doc la dice per prima.
LOOP_UNIT_DOC = (
    "**Unita' delle posizioni nel sample** — governa `start`, `loop_start`, "
    "`loop_end` e `loop_dur`, che sono tutte posizioni nello stesso dominio.\n\n"
    "- `seconds` (default, grafia canonica) · `absolute` (alias storico): i "
    "valori sono gia' in secondi;\n"
    "- `normalized`: valori in [0, 1], scalati su `sample_dur_sec` (asse **Y**, "
    "il valore — non l'asse X del tempo).\n\n"
    "**Non eredita da `time_mode`** (engine #222, PGE v9). Fino alla v8 lo "
    "faceva, e uno stream `normalized` si vedeva scalare anche la testina di "
    "lettura senza aver detto niente al riguardo: le due chiavi governano assi "
    "diversi con riferimenti diversi — `time_mode` scala il **tempo** degli "
    "envelope sulla `duration` dello stream, `loop_unit` il **valore** sulla "
    "durata del file audio. Per riavere la lettura di prima si scrive "
    "`loop_unit: normalized`.\n\n"
    "Il vocabolario e' **chiuso**: qualunque altra stringa e' un "
    "`InvalidFieldValueError`, e lo e' anche la chiave scritta e lasciata "
    "vuota (prima era falsy, quindi ereditarieta')."
)
# ``grain.read_direction`` (PGE #207): il verso di lettura INTERNO al grano,
# dichiarato come funzione del tempo. Due stati, non una rampa fra i due.
READ_DIRECTION_DOC = (
    "**Verso di lettura interno al grano** (PGE v7.3.0): `-1` indietro, `+1` "
    "avanti. Scalare o envelope.\n\n"
    "- il dominio e' l'**insieme** `{-1, +1}`, non l'intervallo: `0.3` non e' "
    "un verso e `0` non ha un segno, quindi ogni altro valore e' rifiutato al "
    "parse, senza arrotondamento;\n"
    "- l'interpolazione e' `step`, **imposta dalla chiave e implicita**: "
    "l'envelope si scrive come una spezzata qualsiasi. `type: step` esplicito "
    "e' ridondanza accettata; `linear`/`cubic` — in forma dict, per-punto o "
    "come interp di un BP group — sono errore, mai una correzione silenziosa;\n"
    "- e' **alternativa** a `grain.reverse`, non un suo complemento: le due "
    "chiavi insieme sono un errore esplicito (governano la stessa grandezza "
    "con semantiche opposte). Con entrambe assenti vale la modalita' `auto`, "
    "il verso segue il segno di `pointer.speed_ratio`;\n"
    "- il verso stocastico si dichiara con `deviation_probability: "
    "{read_direction: N}` — la probabilita' per-grano di **ribaltare** il "
    "verso dichiarato. `{reverse: N}` resta legata a `grain.reverse` e non "
    "tocca questa chiave."
)
# ``spread.n`` come Env: il coro cresce e cala nel tempo. Il pezzo che sorprende
# non e' la sintassi ma la conseguenza sul volume, quindi la doc la dice subito.
SPREAD_N_ENV_DOC = (
    "**`n` come envelope** — oltre a scalare e nodo-expr, `n` accetta un Env "
    "(`[[t, n], ...]`, `[a, b]`, `{type, points, curve}`): il numero di voci "
    "*udibili* varia nel tempo dentro la singola versione.\n\n"
    "Uno stream engine e' statico, il loro numero non puo' cambiare in corsa: "
    "le voci si generano **tutte fino al picco** di `n(t)` (arrotondato in su "
    "— ed e' il picco che deve coincidere coi conteggi posseduti da `over`) e "
    "un gate su `base.volume` le accende e spegne:\n\n"
    "    gain(voce i) = clamp(n(t) - i, 0, 1)\n\n"
    "La curva la decide l'interpolazione dell'Env: `type: step` le accende di "
    "scatto, la rampa le fa entrare sfumando.\n\n"
    "Di conseguenza il `volume` di quelle voci e' **generato**, non e' piu' "
    "quello scritto nel documento. Il livello «voce accesa» e' il `volume` "
    "scalare della entry, o in mancanza quello di `base:` del documento: un "
    "`volume` gia' envelope, o un `over.base.volume` dichiarato insieme al "
    "gate, sono **errore** (si sovrascriverebbero). Per un profilo di volume "
    "proprio, usa `n` scalare e scrivi gli envelope in `over.base.volume`."
)

# ``for_each:`` (granstudies ``for_each.py``): una batteria di cartelle, una per
# combinazione. La cosa da dire subito e' che la forma di un asse la dice il
# valore: nessun nome e' riservato (gl-ls #57).
FOR_EACH_DOC = (
    "**Assi esterni: una cartella per combinazione.** Ogni combinazione dei "
    "valori e' una patch sul documento e un render intero, in "
    "`generated/<study_id>/<label>/`. `COMBO=<segmenti>` ne seleziona una "
    "fetta (`COMBO=griglia=rada`).\n\n"
    "La forma di un asse la dice il **valore**, nessun nome e' riservato:\n\n"
    "- **manopola singola** — una lista o un generatore (`values`/`ramp`/banda "
    "con `n`). La chiave e' il **path puntato** da patchare "
    "(`base.pitch.range`, `axes.grain.duration.values`), non un nome d'asse, e "
    "i valori sono scalari: nominano la cartella;\n"
    "- **stati nominati** — un dict di stati. La chiave e' un **nome libero**, "
    "ogni stato un bundle `{path puntato: valore}`, anche vuoto. E' la forma "
    "per gli override non scalari. Nessuno stato puo' chiamarsi `values`, "
    "`ramp` o `base`.\n\n"
    "La patch **assegna**: crea una chiave, non una sezione che manca, e "
    "`axes.x.values` su un asse a banda gli affianca un secondo generatore."
)
FOR_EACH_STATES_DOC = (
    "la chiave e' un **nome libero**, e ogni stato un bundle "
    "`{path puntato: valore}` applicato al documento."
)

# Chiavi private al root (gl-ls #48): convenzione dei magazzini di valori
# (``_assi:``) riusati via alias YAML. La pipeline le ignora, e il sottoalbero
# non appartiene al linguaggio: nessun contesto da cui leggere un vocabolario.
PRIVATE_PREFIX = "_"
PRIVATE_DOC = (
    "**Chiave privata** (prefisso `_`): la pipeline la ignora, e gl-ls non "
    "valida ne' lei ne' il suo sottoalbero. E' la convenzione dei magazzini di "
    "valori — `_assi:` — che tengono i `values` in un posto solo per riusarli "
    "via alias YAML (`&ax_duration` / `*ax_duration`). Cio' che l'alias porta "
    "altrove si valida li', dove e' letto."
)


def is_private_key(name: object) -> bool:
    """True per una chiave privata al root: stringa col prefisso ``_``."""
    return isinstance(name, str) and name.startswith(PRIVATE_PREFIX)


# ``distribution_mode`` / ``range_anchor`` (``StreamConfig`` dell'engine, PGE
# v9): la banda dei ``_range``. Due assi ortogonali, e nessuno dei due e' la
# ``distribution`` di Truax — che e' la chiave con cui l'editor la confondeva.
DISTRIBUTION_MODE_DOC = (
    "**Forma della banda dei `_range`**: `uniform` (default, piatta) | "
    "`gaussian` (troncata, sigma = larghezza/6, picco al centro della banda). "
    "Dice *come* la banda si riempie, non quanto e' larga (quello e' il valore "
    "del `_range`) ne' dove cade il valore base (quello e' `range_anchor`).\n\n"
    "Non e' `distribution`: quella e' il modello di Truax (0 = sincrono, 1 = "
    "asincrono), sull'emissione dei grani. Fuori vocabolario l'engine alza "
    "`StrategyNotFoundError`."
)
RANGE_ANCHOR_DOC = (
    "**Ancora della banda dei `_range`**: `center` (default, banda "
    "`[base - range/2, base + range/2]`) | `min` (banda `[base, base + range]`: "
    "base e' il minimo). Governa i `_range` che passano da `Parameter` — "
    "`volume_range`, `pan_range`, `grain.duration_range`, "
    "`pointer.offset_range`, `pitch.range` — non il jitter implicito ne' lo "
    "spread delle voci. Con `min` il tetto della banda puo' sforare il massimo "
    "del parametro: l'engine lo verifica al parse. Fuori vocabolario e' un "
    "`InvalidFieldValueError`."
)
RANGE_UNIT_DOC = (
    "**Unita' della banda `duration_range`** (PGE #267): `absolute` "
    "(default, la lettura storica: una larghezza nell'unita' di "
    "`duration_unit`) | `relative` (una **frazione della durata base**, letta "
    "istante per istante: banda `frazione × |duration(t)|`, dominio [0, 1]). "
    "Serve quando la base spazia su piu' ordini di grandezza — da un campione "
    "a 500 ms — e una banda assoluta cambierebbe carattere da sola lungo "
    "l'envelope. Con `relative` la frazione e' adimensionale: `duration_unit` "
    "converte la sola base, e il dominio relativo **sostituisce** quello "
    "assoluto (che sia 1 in entrambi e' una coincidenza). Pretende una "
    "`duration_range` esplicita (senza, varrebbe il jitter implicito, che e' "
    "assoluto). Assente e' `absolute`; scritta e lasciata vuota, o fuori "
    "vocabolario, e' un `InvalidFieldValueError`."
)

_LET_DOC_SPREAD = (
    "**Manopole di voce.** Blocco `let:` dentro `spread:`, accanto a `n`/`over`: "
    "un valore pescato/derivato per stream generato. Solo `expr` (con `i`/`n`) e "
    "banda; `values`/`ramp` sono errore (conteggio ridondante con `over`), e la "
    "**forma compatta a cicli** non vale qui (la risolve il `let:` di documento "
    "o di gruppo). Non "
    "puo' ridichiarare un nome del `let:` di gruppo o documento, ne' omonimo di "
    "una variabile di `versions:`."
)

_RAMP_KEYS = [
    _k("start", "Primo valore della rampa."),
    _k("stop", "Ultimo valore (incluso se cade sulla griglia, mai oltrepassato). "
               "Omesso in spread: progressione aperta `start + i*step`."),
    _k("step", "Passo (> 0; la direzione la danno start/stop). E' un Env: con "
               "step mobile la rampa accelera (`[10, 1]`) o ritarda (`[1, 10]`); "
               "letto sul progresso in valore, non sull'indice."),
]

_DRIFT_KEYS = [
    _k("step", "Frazione della banda corrente per passo (Env, >= 0; 0 congela). "
               "Il passo reale e' `step(frac) * larghezza_banda(frac)`."),
    _k("seed", "Seed dell'RNG del passo (separato da quello della banda). "
               "Assente: derivato dal seed della banda con salt `:drift`."),
]

# ---------------------------------------------------------------------------
# Superficie engine dentro `base:` (e `streams.*.base:`).

MAPS_DOC = (
    "**Mappe iterate dello stream** (PGE #308, #310, #313): `nome -> mappa`, "
    "con `type` fra " + ", ".join(EI.MAP_TYPE_VALUES) + ". Un parametro la "
    "legge con un'**espressione del motore** fra parentesi, valutata a ogni "
    "grano: `grain.duration: (0.02 + 0.08*m1)`. Le espressioni valgono sul "
    "valore base di volume, pan, grain.duration, grain.iot, "
    "grain.read_direction, pointer.position, pitch (ogni unita'), density, "
    "fill_factor, distribution; leggono le mappe, `<nome>.y` per quelle a due "
    "variabili, e `t` (secondi dall'inizio dello stream). Non sono i "
    "nodi-expr dello studio: quelli si risolvono quando lo studio si espande, "
    "queste attraversano lo studio intatte e le valuta il motore."
)

_ENGINE_STREAM_KEYS = [
    _k("onset", "Tempo di inizio assoluto dello stream (s). **Opzionale** "
                "(PGE #220): assente vale 0, l'origine della timeline. Un "
                "`null` esplicito vale come chiave assente, uno `0` scritto "
                "resta una dichiarazione — e' la differenza che tiene lo "
                "stack dal calpestare un `base.onset` ereditato."),
    _k("duration", "**Durata di uno stream** (s) — e in `base:` e' il default "
                   "per tutti gli stream del documento, scavalcabile dalla "
                   "`duration:` di una entry di `streams:`. Non e' la durata "
                   "del documento: quella e' dedotta, `max(onset + duration)`. "
                   "**Opzionale per l'engine** (PGE #205): assente vale la "
                   "durata del sample, e le condizioni di esistenza di uno "
                   "stream restano due, `stream_id` e `sample`. Con `stack:` "
                   "il processo degli studi ne pretende comunque una, propria "
                   "o ereditata da qui: le fasi si misurano sul tempo dello "
                   "stream, non su quello del file audio. Cambiandola, gl-ls "
                   "offre il ricalcolo dei breakpoint assoluti degli "
                   "envelope."),
    _k("sample", "File audio sorgente (cercato in `samples_dir`).", kind="string"),
    _k("time_mode", "Unita' dell'asse X degli envelope: `absolute` (secondi, "
                    "default) | `normalized` ([0,1] mappato su duration alla "
                    "generazione).", values=EI.TIME_MODES),
    _k("time_scale", "Fattore di scala temporale globale (default 1.0)."),
    _k("clip_strategy", "Filtro grain out-of-bounds: `overflow_margin` "
                        "(default) | `passthrough`.", values=EI.CLIP_STRATEGIES),
    _k("clip_margin", "Tolleranza in secondi per la coda dei grain (default 0)."),
    _k("density", "Grani al secondo (scalare o envelope). Minimo 0.01, nessun "
                  "tetto. Mutuamente esclusivo con `fill_factor` (che ha "
                  "priorita'); con `grain.iot` e' un errore dell'engine."),
    _k("fill_factor", "density = fill_factor / grain.duration. Bounds [0.001, 50]."),
    _k("distribution", "Modello Truax: 0 = sincrono, 1 = asincrono; blend lineare. "
                       "Scalare o envelope. Non e' `distribution_mode`, che e' "
                       "la forma della banda dei `_range`."),
    _k("distribution_mode", DISTRIBUTION_MODE_DOC, values=EI.DISTRIBUTION_MODES),
    _k("range_anchor", RANGE_ANCHOR_DOC, values=EI.RANGE_ANCHORS),
    _k("volume", f"dB (default 0). Bounds [-120, {EI.VOLUME_MAX_DB:g}]. "
                 "Scalare o envelope. Sopra 0 dBFS il renderer non normalizza: "
                 "il range positivo e' clipping reale, non headroom."),
    _k("volume_range", "±dB randomizzazione per grano."),
    _k("pan", "Gradi: 0 centro, ±180 estremi. Bounds [-3600, 3600]."),
    _k("pan_range", "±gradi randomizzazione per grano."),
    _k("grain", "Blocco grano: duration, duration_range (+ "
                "duration_range_unit), duration_unit, "
                "envelope (finestra), reverse | read_direction, iot.",
       snippet="grain:\n  duration: ${1:0.05}\n  envelope: ${2:hanning}"),
    _k("pointer", "Posizione di lettura nel sample: start, speed_ratio, "
                  "offset_range, loop_start/loop_end/loop_dur, loop_unit; "
                  "oppure position (al posto di start e speed_ratio)."),
    _k("pitch", "Trasposizione unit-driven: UNA sola chiave-unita' tra "
                "semitones, quarter_tone, eighth_tone, cents, edo(+value), ratio."),
    _k("deviation_probability", DEVIATION_PROBABILITY_DOC),
    _k("dephase", DEPHASE_DEPRECATED_DOC, kind="deprecated"),
    _k("range_always_active", "true: i `_range` sono sempre attivi anche senza "
                              "deviation_probability."),
    _k("voices", "Multi-voice: num_voices, scatter, pitch, onset_offset, "
                 "pointer, pan (strategy per dimensione)."),
    _k("maps", MAPS_DOC,
       snippet="maps:\n  ${1:m1}: {type: ${2:logistic}, r: ${3:3.5}}"),
    _k("seed", "**Ignorato dall'engine.** Il seed e' top-level, non per-stream: "
               "`StreamConfig.from_yaml` sovrascrive sempre questa chiave col "
               "seed del documento. Per la riproducibilita' del run usa `seed:` "
               "top-level; per far condividere la stessa sequenza a piu' stream "
               "usa `rng_group` (PGE #169)."),
    _k("rng_group", "**Identita' RNG condivisa fra stream** (PGE #169, stringa). "
                    "Stream con lo stesso gruppo — e stessi parametri stocastici — "
                    "pescano le stesse sequenze pseudo-casuali (variazioni `_range`, "
                    "gate, iot, window, detune, voci stocastiche): i cugini di uno "
                    "spread diventano un oggetto verticale coerente. Assente "
                    "(default): identita' = `stream_id`, isolamento per-stream. "
                    "Richiede `seed:` engine per la riproducibilita' fra run. "
                    "Limite: con `density`/`distribution` diverse le griglie IOT si "
                    "desincronizzano pur condividendo l'RNG.\n\n"
                    "Entra nel **fingerprint della cache stems**: cambiarlo rende "
                    "lo stem dirty, quindi il render lo rifa'.", kind="string"),
    _k("solo", "Solo gli stream con questo flag vengono renderizzati."),
    _k("mute", "Stream ignorato (salvo solo mode). In stack e' il gate "
               "d'ascolto: si esclude uno stream mutandolo col volume."),
]

_GRAIN_KEYS = [
    _k("duration", "Durata del grano nell'unita' di `duration_unit`: secondi "
                   "(default 0.05), campioni o millisecondi. Bounds "
                   "[1 campione, 10 s] — sono in **secondi**, i valori si "
                   "convertono prima del confronto. Scalare o envelope."),
    _k("duration_range", "± randomizzazione della durata per grano, nell'unita' "
                         "di `duration_unit` — salvo con "
                         "`duration_range_unit: relative`, dove e' una "
                         "frazione della durata base, adimensionale, in "
                         "[0, 1], e l'unita' non la converte."),
    _k("duration_range_unit", RANGE_UNIT_DOC, values=EI.RANGE_UNITS),
    _k("duration_unit", "`seconds` (default) | `samples` (campioni a 48 kHz) | "
                        "`milliseconds` (fattore fisso 1e-3, non dipende da "
                        "`output_sr`). Convertita al parse. Con un'unita' "
                        "non-secondi la `duration` esplicita e' obbligatoria, e "
                        "un asse su `grain.duration` pretende il `baseline` (il "
                        "default engine e' in secondi e non verrebbe "
                        "convertito).",
       values=EI.DURATION_UNITS),
    _k("envelope", "Finestra del grano: nome, lista (selezione casuale), "
                   "`{from, to, curve}` (morphing) o `{states, curve}` "
                   "(percorso multi-stato).", values=sorted(EI.WINDOWS)),
    _k("reverse", "Chiave **presente vuota** = reverse forzato; assente = auto "
                  "(segue pointer.speed_ratio). `true`/`false` e' errore. "
                  "Esclusiva con `read_direction`: insieme sono un errore, non "
                  "una priorita'."),
    _k("read_direction", READ_DIRECTION_DOC, values=["-1", "1"]),
    _k("iot", "**Attesa fino al grano successivo** (PGE #311), nell'unita' di "
              "`duration_unit`: il terzo modo della densita', accanto a "
              "`density` e `fill_factor`, scelto per presenza della chiave. "
              "Numero, envelope o espressione del motore (`(0.02 + "
              "0.18*m1)`). Da un campione a 100 s. Con lei la densita' non si "
              "decide, **emerge** dagli onset, e niente distribuzione di "
              "Truax sopra: insieme a `density`, `fill_factor` o "
              "`distribution` e' un errore dell'engine, non una priorita'."),
]

_POINTER_KEYS = [
    _k("start", "Posizione iniziale di lettura (default 0), nell'unita' di "
                "`loop_unit` — secondi se non dichiarata. Scalare o "
                "envelope."),
    _k("speed_ratio", "Velocita' di lettura: 1 normale, -1 indietro, 0 fermo, "
                      "2 doppia. Bounds [-100, 100]."),
    _k("offset_range", "Deviazione per-grano in [-x, +x], scalata e confinata "
                       "alla finestra di loop (wrap modulare)."),
    _k("loop_start", "Inizio loop (richiesto per attivare il loop), "
                     "nell'unita' di `loop_unit`."),
    _k("loop_end", "Fine loop, nell'unita' di `loop_unit`. Mutuamente "
                   "esclusivo con loop_dur (loop_end ha priorita')."),
    _k("loop_dur", "Durata loop, nell'unita' di `loop_unit`. Unica forma per "
                   "un loop a cavallo della fine del file."),
    _k("loop_unit", LOOP_UNIT_DOC, values=EI.LOOP_UNITS),
    _k("position", "**Posizione di lettura scritta** (PGE #312), da 0 a 1 "
                   "della finestra attiva: la finestra di loop se c'e', "
                   "altrimenti il file. Numero, envelope o espressione del "
                   "motore (`(m1)`). Fuori da 0–1 **rientra a capo** (`1.25` "
                   "e' `0.25`), non e' un errore; `loop_unit` non la riscala. "
                   "Sta al posto di `speed_ratio` e `start`: scritte insieme "
                   "sono un errore dell'engine. Il verso `auto` del grano vale "
                   "«avanti»: per leggere indietro `grain.read_direction`."),
]

_PITCH_KEYS = [
    _k("semitones", "Trasposizione in semitoni (12-EDO). Bounds [-36, 36]."),
    _k("quarter_tone", "Quarti di tono (24-EDO). Bounds [-72, 72]."),
    _k("eighth_tone", "Ottavi di tono (48-EDO). Bounds [-144, 144]."),
    _k("cents", "Cents (1200-EDO). Bounds [-3600, 3600]."),
    _k("edo", "Divisioni per ottava (intero); il valore va in `value:` a fianco."),
    _k("value", "Gradi EDO (solo con `edo:`). Scalare o envelope."),
    _k("ratio", "Moltiplicatore diretto. Bounds [0.001, 8]."),
    _k("range", "± variazione random per grano nell'unita' attiva."),
]

_VOICES_KEYS = [
    _k("num_voices", "Numero di voci (default 1, bounds [1, 256]). Envelope "
                     "ammesso; valori frazionari = fade della voce di confine."),
    _k("scatter", "0 = voci sincrone sullo stesso IOT, 1 = IOT indipendenti."),
    _k("pitch", "Strategy pitch: step | range | chord | chord_progression | "
                "stochastic | spectral (+ unit)."),
    _k("onset_offset", "Strategy onset: linear | geometric | stochastic."),
    _k("pointer", "Strategy pointer: linear | stochastic (+ normalized)."),
    _k("pan", "Strategy pan: range | stochastic | step."),
]

_VOICES_PITCH_KEYS = [
    _k("strategy", "step | range | chord | chord_progression | stochastic | spectral.",
       values=["step", "range", "chord", "chord_progression", "stochastic", "spectral"]),
    _k("step", "Semitoni per passo (voce i -> i*step). Scalare o envelope."),
    _k("pitch_range", "Ampiezza totale nell'unita' attiva (range/stochastic)."),
    _k("chord", "Nome accordo (maj, min7, dom9, ...).", values=EI.CHORDS),
    _k("inversion", "Rivolto (0 = root position)."),
    _k("progression", "Lista `[tempo, accordo(, inversione)]`, tempi non decrescenti."),
    _k("interp", "linear/cubic = glissando · step = blocchi.", values=EI.INTERPOLATIONS),
    _k("voice_leading", "nearest (default) | positional.", values=["nearest", "positional"]),
    _k("unit", "Geometria della distribuzione: semitones | cents | quarter_tone "
               "| eighth_tone | {edo: N} | ratio.",
       values=["semitones", "cents", "quarter_tone", "eighth_tone", "ratio"]),
]

_VOICES_ONSET_KEYS = [
    _k("strategy", "linear | geometric | stochastic.",
       values=["linear", "geometric", "stochastic"]),
    _k("step", "Secondi per passo (linear) o passo iniziale (geometric)."),
    _k("base", "Base esponenziale (geometric)."),
    _k("max_offset", "Offset massimo in secondi (stochastic)."),
]

_VOICES_POINTER_KEYS = [
    _k("strategy", "linear | stochastic.", values=["linear", "stochastic"]),
    _k("step", "Offset per voce (linear); negativo = voci indietro."),
    _k("pointer_range", "Range massimo (stochastic)."),
    _k("normalized", "true: i valori sono frazione di sample_dur invece di secondi.",
       values=["true", "false"]),
]

_VOICES_PAN_KEYS = [
    _k("strategy", "range | stochastic | step.", values=["range", "stochastic", "step"]),
    _k("spread", "Gradi totali distribuiti (range/stochastic)."),
    _k("step", "Gradi per voce (step; puo' essere negativo)."),
]

# Le chiavi della forma per-parametro di ``deviation_probability``. ``reverse``
# e ``read_direction`` sono due chiavi distinte, ognuna legata alla propria
# chiave di ``grain:``: la prima ribalta ``grain.reverse``, la seconda il verso
# dichiarato con ``grain.read_direction``.
_DEVIATION_PROBABILITY_KEYS = [
    _k(name, f"Probabilita' 0-100 (o envelope) di applicare il range di `{name}` "
             "per grano. Chiave assente o `null` = range sempre attivo se "
             "dichiarato (semantica range-only), non jitter implicito."
             + (" Con `read_direction`/`reverse` non c'e' un range: e' la "
                "probabilita' per-grano di **ribaltare** il verso dichiarato."
                if name in ("reverse", "read_direction") else ""))
    for name in EI.DEVIATION_PROBABILITY_KEYS
]

_MAP_KEYS = [
    _k("type", "Tipo della mappa: " + ", ".join(EI.MAP_TYPE_VALUES)
               + ". `custom` scrive l'equazione in `x:` (e `y:`).",
       values=list(EI.MAP_TYPE_VALUES)),
    _k("r", "Parametro della mappa: numero o envelope (sui tempi dello stream, "
            "segue `time_mode`). Obbligatorio, tranne con una `custom` la cui "
            "equazione non lo legge."),
    _k("clock", "Quando la mappa avanza: `grain` (default, un passo per "
                "grano) | passi al secondo, un numero o un envelope positivo e "
                f"finito, al piu' {EI.OUTPUT_SR} (un passo per campione). "
                "Esclusivo con `iterate`."),
    _k("iterate", f"Intero da 1 a {EI.MAP_ITERATE_MAX}: a ogni lettura la mappa "
                  "riparte da `x0` e fa tanti passi. Al posto di `clock`, e "
                  "senza `transient`."),
    _k("x0", "Stato iniziale (default del tipo; 0.1 per `custom`)."),
    _k("transient", f"Passi scartati prima del primo grano: intero da 0 a "
                    f"{EI.MAP_TRANSIENT_MAX} (default "
                    f"{EI.MAP_TRANSIENT_DEFAULT}). Non con `iterate`."),
    _k("y0", "Stato iniziale della seconda variabile: solo per una mappa che "
             "ne ha due (`henon`, una `custom` con `y:`)."),
    _k("x", "Equazione di una mappa `custom`: testo nel linguaggio delle "
            "espressioni del motore, con le variabili `x`, `y`, `r`, senza "
            "parentesi esterne (`sin(r*x)*cos(x)`). Solo con `type: custom`.",
       kind="string"),
    _k("y", "Equazione della seconda variabile di una `custom` (`0.3*x`): la "
            "mappa diventa a due variabili, e si legge anche come "
            "`<nome>.y`. Solo con `type: custom`.", kind="string"),
]

_GRAIN_ENVELOPE_KEYS = [
    _k("from", "Finestra di partenza (morphing).", values=sorted(EI.WINDOWS)),
    _k("to", "Finestra di arrivo (morphing).", values=sorted(EI.WINDOWS)),
    _k("states", "Percorso multi-stato: lista `[posizione 0..1, finestra]`."),
    _k("curve", "Envelope 0..1 che guida la transizione (0 = 100% from)."),
]

# ---------------------------------------------------------------------------
# Contesti del linguaggio degli studi.

_ROOT_KEYS = [
    _k("study_id", "Identificatore dello studio (usato come nome cartella).", kind="keyword"),
    _k("title", "Titolo libero; finisce nell'header dei file generati.", kind="keyword"),
    _k("seed", "Seed globale engine (render NumPy riproducibili).", kind="keyword"),
    _k("duration", DURATION_DEPRECATED_DOC, kind="deprecated"),
    _k("samples_dir", "Path relativo alla root del repo (default `samples/`).", kind="keyword"),
    _k("base", "Parametri fissi dello stream: tutto cio' che non e' un asse "
               "(superficie engine PGE).", kind="keyword",
       snippet="base:\n  onset: 0\n  duration: ${1:6}\n  sample: ${2:corpus.wav}\n"
               "  time_mode: normalized\n  grain:\n    envelope: hanning"),
    _k("axes", "Assi (parametri sotto osservazione): conosce solo Y — quali "
               "parametri si muovono, con che valori e con che curva. Il timing "
               "e' dello sweep.", kind="keyword"),
    _k("sweep", "Config del processo sweep (possiede X: plateau/transition, "
                "mode, orders, orderings).", kind="keyword"),
    _k("stack", "Processo stack (attivo per presenza, anche `stack: {}`): tutti "
                "gli stream sommati in un documento multi-stream. Chiavi "
                "riservate `seed`/`unit`; ogni altra chiave e' un asse con "
                "camminata-X.", kind="keyword"),
    _k("streams", "Varianti di ascolto con override parziali (deep-merge; le "
                  "liste rimpiazzano). Entry con `spread:` generano n stream.", kind="keyword"),
    _k("versions", "Genera piu' file (una batteria di studi): ogni chiave e' una "
                   "variabile-generatore Y (`values` | `ramp` | banda), il "
                   "prodotto cartesiano delle variabili fa i file. Chiavi "
                   "riservate `onset`/`duration` e `chunk` (raggruppamento "
                   "diagonale) non sono variabili del prodotto.", kind="keyword"),
    _k("spread", "**Spread globale**: default che ogni entry di `streams:` con "
                 "la chiave `spread` eredita via deep-merge (come `sweep:`). "
                 "Puo' essere parziale (es. solo `n`); da solo non espande "
                 "nulla, serve una entry con `spread:` a valle.", kind="keyword"),
    _k("gain_compensation", "**Blocco opzionale**: stima il livello di ogni "
                            "stream *prima* del render (RMS del buffer sulla "
                            "finestra di lettura) e scrive un offset di `volume` "
                            "per stream, cosi' stream che granulano lo stesso "
                            "sample in punti di lettura diversi arrivano al mix "
                            "appaiati invece di mascherarsi. Vale **solo** sui "
                            "documenti multi-stream (`stack:`, `versions:`, "
                            "`percorso:`); su uno studio senza di essi e' inerte "
                            "(la correzione e' relativa: uno stream da solo non "
                            "maschera nessuno). Su `percorso:` il riferimento "
                            "resta **locale** — la media degli stream "
                            "contemporanei, per istanza, sulla sovrapposizione "
                            "`[onset, onset+duration)` — con una traslazione in "
                            "sottrazione **unica** per l'intero percorso. "
                            "Due sole chiavi: `alpha` e `max_shift`.",
       kind="keyword", snippet="gain_compensation:\n  alpha: ${1:0.7}"),
    _k("percorso", "**Blocco top-level** (batteria di studi lungo un percorso): "
                   "come gli altri processi multi-documento genera piu' "
                   "stream/file, e come gli altri accetta `gain_compensation:`.",
       kind="keyword"),
    _k("let", _LET_DOC_DOCUMENT, kind="keyword",
       snippet="let:\n  ${1:manopola}: ${2:valore}"),
    _k("for_each", FOR_EACH_DOC, kind="keyword",
       snippet="for_each:\n  ${1:base.distribution}: [${2:0}, ${3:1}]"),
]

_AXES_RESERVED = [
    _k("interpolation", "Default di studio per la curva Y tra i breakpoint: "
                        "linear | cubic | step. Ogni asse puo' fare override.",
       values=EI.INTERPOLATIONS, kind="keyword"),
    _k("seed", "Seed-Y globale (default per ogni banda Y senza seed proprio).",
       kind="keyword"),
]

_AXIS_KEYS = [
    _k("path", "**Path YAML nell'engine** da muovere (notazione punto): "
               "`density`, `grain.duration`, `volume`, ... **Opzionale**: se "
               "omesso, il path e' la chiave dell'asse stessa (anche dotted); "
               "dichiararlo serve solo come alias (nome leggibile diverso "
               "dal path reale).",
       values=EI.AXIS_PATHS),
    _k("baseline", "Valore a riposo dell'asse; obbligatorio se l'engine non ha "
                   "default per il path (density, pitch.*, loop_*). **Slot "
                   "strutturale**: vuole un numero — al pari degli elementi di "
                   "`values`, che enumerano. Non e' un Env come `base`/`range` "
                   "di una banda: un nodo-expr `{expr, let}` qui non e' "
                   "ammesso. Su un path a dominio enumerato vuole un elemento "
                   "del dominio: un nome di finestra per `grain.envelope`, -1 o "
                   "1 per `grain.read_direction`."),
    _k("interpolation", "Override per-asse della curva Y: linear | cubic | step. "
                        "`step` = tiene-e-salta (collasso durata solo se TUTTI "
                        "gli assi sono step). Obbligatorio su un asse a dominio "
                        "enumerato (`grain.envelope`, `grain.read_direction`), anche se `axes:` ne "
                        "dichiara un'altra per tutti.", values=EI.INTERPOLATIONS),
] + _ENV_KEYS

_SWEEP_KEYS = [
    _k("mode", "discrete | envelope | both (default discrete). Il ramo "
               "`discrete` legge solo `orders`: gli `orderings` sono "
               "traversate temporali e hanno effetto solo in `envelope` (e "
               "nella meta' envelope di `both`).", values=EI.SWEEP_MODES),
    _k("plateau", "Secondi di ascolto stabile per valore (default 5.0)."),
    _k("transition", "Secondi di transizione tra plateau (default 5.0)."),
    _k("orders", "Ordini da generare: 1 = un asse alla volta, 2 = coppie, ... "
                 "Assente: `[1..n]`, ma `[]` se `orderings` e' popolato."),
    _k("orderings", "Permutazioni esplicite: primo = asse lento (outer), "
                    "ultimo = veloce (inner). Sono traversate temporali: in "
                    "`mode: discrete` (il default) non hanno effetto, e con "
                    "`orders` assente lo azzerano — `orders` diventa `[]` e lo "
                    "sweep non genera nessuna variante."),
    _k("stream_id", "(interno) id stream impostato dal resolver.", kind="internal"),
]

_VERSIONS_RESERVED = [
    _k("onset", "Chiave riservata di `versions:`: onset assoluto (s), non una "
                "variabile del prodotto cartesiano. Scalare broadcastato su N "
                "(tutte le versioni allo stesso istante: **sovrapposte**) o "
                "generatore. Assente: gli onset si accumulano dal passo "
                "`versions.duration`.", kind="keyword"),
    _k("duration", "Chiave riservata di `versions:`: **passo della "
                   "concatenazione** (s) *e* default della durata degli stream "
                   "della versione — le due cose insieme, perche' viene "
                   "iniettata come `base.duration` del documento della combo "
                   "(una `duration:` di entry la scavalca come sempre). "
                   "Scalare broadcastato su N (`duration: 50` = una versione "
                   "ogni 50 s) o generatore. E' l'**unico** modo di "
                   "concatenare: senza `versions.onset` ne' "
                   "`versions.duration` il runtime da' errore, e "
                   "`base.duration` non vale come ripiego (e' la durata di uno "
                   "stream, non il passo). Non e' una variabile del prodotto "
                   "cartesiano.", kind="keyword"),
    _k("chunk", "Chiave riservata di `versions:`: intero `>= 1`. Riordina le "
                "combinazioni per **traversata diagonale** della griglia (somma "
                "degli indici crescente, non nesting lessicografico) e le taglia "
                "in blocchi consecutivi di `chunk`, un file per blocco — cosi' "
                "ogni file attraversa tutte le variabili da subito. Assente = "
                "prodotto cartesiano lessicografico (un file per valore della "
                "prima variabile dichiarata).", kind="keyword"),
]

_GAIN_COMPENSATION_KEYS = [
    _k("alpha", "Intensita' della correzione: float in `[0, 1]` (default 1.0). "
                "`0` = nessuna correzione, `1` = stream contemporanei appaiati. "
                "Interpola linearmente fra i due estremi.", kind="macro"),
    _k("max_shift", "Tetto in dB alla correzione del singolo stream: float `> 0` "
                    "(default 24.0). Limita di quanto il `volume` di uno stream "
                    "puo' essere spostato.", kind="macro"),
]

_STACK_RESERVED = [
    _k("seed", "Seed-X globale (chiave riservata; il per-asse vince).", kind="keyword"),
    _k("unit", "Unita' globale della banda X: `hz` (frequenza, default) | `s` "
               "(periodo) | `bpm` (battiti/minuto). Sceglie lo **spazio** della "
               "camminata, non una notazione.", values=sorted(EI.X_UNITS), kind="keyword"),
]

_WALK_KEYS = [
    _k("base", "Banda della camminata-X (Env, nell'unita' di `unit`): a ogni "
               "punto si pesca in `[base(t), base(t)+range(t)]` e il punto "
               "successivo cade a `t + passo`. **La X possiede n.**", kind="macro"),
    _k("range", "Ampiezza della banda X (Env). Assente = camminata "
                "deterministica (segue base; il seed non influisce sui tempi).", kind="macro"),
    _k("seed", "Seed-X per-asse (vince sul globale `stack.seed`).", kind="macro"),
    _k("unit", "Unit per-asse (vince sul globale): hz | s | bpm. gl-ls offre la "
               "**conversione con ricalcolo** di base/range.",
       values=sorted(EI.X_UNITS), kind="macro"),
    _k("distribution", _GEN_DOC["distribution"], values=EI.DISTRIBUTIONS, kind="macro"),
    _k("drift", "La frequenza (o il periodo) di generazione **deriva** invece "
                "di saltare: accelerandi/ritardandi stocastici. `{step, seed?}` "
                "sul tempo reale normalizzato.", kind="macro"),
]

_STREAM_OVERRIDE_KEYS = [
    # ``onset``/``duration`` sono chiavi della entry, non del documento: dopo il
    # merge diventano top-level del documento merged (ed e' per questo che il
    # divieto top-level vale solo sul documento originale). Sulla ``duration``
    # la entry e' *la* forma dell'override (granstudies #26, #42).
    _k("onset", "Tempo di inizio assoluto di questo stream (s). L'onset e' solo "
                "per-stream: al top del documento e' vietato (un onset globale "
                "che sposta tutti gli stream insieme e' ambiguo)."),
    _k("duration", "**Durata di questo stream** (s): scavalca il default "
                   "`base.duration` del documento. E' la forma dell'override — "
                   "al top del documento `duration:` e' vietata."),
    _k("base", "Override parziale di `base` (deep-merge; i campi non toccati restano).", kind="keyword"),
    _k("axes", "Override parziale di `axes`: un generatore nuovo **rimpiazza** "
               "quello ereditato sullo stesso asse (via anche le chiavi banda).", kind="keyword"),
    _k("sweep", "Override parziale di `sweep` (es. orders, plateau).", kind="keyword"),
    _k("stack", "Override parziale di `stack` (deep-merge). `asse: null` annulla "
                "una camminata ereditata (torna linear).", kind="keyword"),
    _k("spread", "**Entry-spread**: genera `n` stream distribuendo valori su "
                 "path puntati. L'entry sparisce, compaiono `nome_1..nome_n`.",
       kind="keyword",
       snippet="spread:\n  n: ${1:8}\n  over:\n    ${2:base.onset}:\n"
               "      ramp: {start: ${3:0}, step: ${4:2}}"),
    _k("let", _LET_DOC_GROUP, kind="keyword",
       snippet="let:\n  ${1:manopola}: ${2:valore}"),
]

_SPREAD_KEYS = [
    _k("n", "Quanti stream generare. Se una strategy possiede il conteggio "
            "(values/ramp piena/banda con n) deve **coincidere**; se omesso lo "
            "definisce l'unico conteggio posseduto.\n\n" + SPREAD_N_ENV_DOC),
    _k("over", "`{path puntato: strategy}` — i valori si appaiano **per "
               "indice** tra i path (niente prodotto cartesiano). Ammessa "
               "anche la forma dotted `over.<path>: ...` al primo livello."),
    _k("sweep", "Blocco sweep esplicito: **riattiva** lo sweep dei generati "
                "(di default spread lo spegne: ascolto verticale)."),
    _k("let", _LET_DOC_SPREAD, kind="macro",
       snippet="let:\n  ${1:manopola}: {expr: \"${2:i}\"}"),
]

_SPREAD_STRATEGY_KEYS = _ENV_KEYS  # values | ramp | banda | expr (+n/seed/...)

_ENGINE_ENV_KEYS = [
    _k("type", "Interpolazione: linear (default) | cubic (Fritsch-Carlson, "
               "monotona) | step (hold-left).", values=EI.INTERPOLATIONS),
    _k("points", "Breakpoint `[[t, v], ...]`; ammessi `[t, v, type]` per-punto, "
                 "formati compatti `[pattern, end_time, n_reps, ...]` e **BP "
                 "group** `[points, interp]` (macrozona con interpolazione "
                 "propria, tempi assoluti)."),
    _k("time_mode", "Override locale: absolute (secondi) | normalized ([0,1] "
                    "su duration).", values=EI.TIME_MODES),
    _k("time_unit", "Alias locale di time_mode.", values=EI.TIME_MODES),
    _k("expr", _GEN_DOC["expr"], kind="macro"),
    _k("let", _GEN_DOC["let"], kind="macro"),
]

CONTEXTS: Dict[str, List[Key]] = {
    "root": _ROOT_KEYS,
    "engine_stream": _ENGINE_STREAM_KEYS,
    "grain": _GRAIN_KEYS,
    "grain_envelope": _GRAIN_ENVELOPE_KEYS,
    "pointer": _POINTER_KEYS,
    "pitch": _PITCH_KEYS,
    "voices": _VOICES_KEYS,
    "voices_pitch": _VOICES_PITCH_KEYS,
    "voices_onset": _VOICES_ONSET_KEYS,
    "voices_pointer": _VOICES_POINTER_KEYS,
    "voices_pan": _VOICES_PAN_KEYS,
    "deviation_probability": _DEVIATION_PROBABILITY_KEYS,
    "maps": [],                      # nomi di mappa liberi
    "map": _MAP_KEYS,
    "engine_env": _ENGINE_ENV_KEYS,
    "axes": _AXES_RESERVED,          # + nomi d'asse liberi
    "axis": _AXIS_KEYS,
    "env": _ENV_KEYS + _ROLE_KEYS,
    "ramp": _RAMP_KEYS,
    "drift": _DRIFT_KEYS,
    "sweep": _SWEEP_KEYS,
    "stack": _STACK_RESERVED,        # + nomi d'asse (camminate)
    "walk": _WALK_KEYS,
    "streams": [],                   # nomi liberi
    "versions": _VERSIONS_RESERVED,  # + variabili-generatore Y libere
    "stream_override": _STREAM_OVERRIDE_KEYS,
    "spread": _SPREAD_KEYS,
    "over": [],                      # path puntati
    "spread_strategy": _SPREAD_STRATEGY_KEYS,
    "gain_compensation": _GAIN_COMPENSATION_KEYS,
    "percorso": [],                  # schema interno non modellato: nomi liberi
    "for_each": [],                  # path puntati, o nomi liberi (a stati)
    "for_each_state": [],            # path puntati nel documento
    "private": [],                   # sottoalbero di una chiave privata
    "let": [],
    "value": [],
}

# Contesti in cui una chiave sconosciuta e' un errore/warning (i contesti a
# chiavi libere — axes, stack, streams, over, let — non segnalano).
CLOSED_CONTEXTS = frozenset({
    "root", "engine_stream", "grain", "grain_envelope", "pointer", "pitch",
    "voices", "voices_pitch", "voices_onset", "voices_pointer", "voices_pan",
    "deviation_probability", "map",
    "axis", "env", "engine_env", "ramp", "drift", "sweep", "walk",
    "stream_override", "spread", "spread_strategy", "gain_compensation",
})


def keys_for(ctx: str) -> List[Key]:
    return CONTEXTS.get(ctx, [])


def key_in(ctx: str, name: str) -> Optional[Key]:
    for k in CONTEXTS.get(ctx, []):
        if k.name == name:
            return k
    return None


# ---------------------------------------------------------------------------
# Risoluzione path -> contesto

_ENV_CHILD = {"base", "range"}          # figli che riaprono un ctx env
_GEN_MARKERS = {"values", "ramp", "base"}


def _engine_context(rest: KeyPath) -> str:
    if not rest:
        return "engine_stream"
    if "let" in rest:
        # stesso trattamento dei let negli Env: nomi liberi al primo livello,
        # contesto ricorsivo dentro i valori (nodi-expr annidati)
        return _env_context(rest[rest.index("let"):])
    head = rest[0]
    table: Dict[object, str] = {
        "grain": "grain", "pointer": "pointer", "pitch": "pitch",
        "voices": "voices",
        "deviation_probability": "deviation_probability",
        "dephase": "deviation_probability",
    }
    if head == "maps":
        # i figli di ``maps:`` sono nomi liberi; dentro una mappa il
        # vocabolario e' chiuso; sotto, l'envelope di ``r``/``clock``
        return {1: "maps", 2: "map"}.get(len(rest), "engine_env")
    if head == "grain" and len(rest) >= 2 and rest[1] == "envelope":
        return "grain_envelope" if len(rest) == 2 else "value"
    if head == "voices" and len(rest) >= 2:
        sub = {"pitch": "voices_pitch", "onset_offset": "voices_onset",
               "pointer": "voices_pointer", "pan": "voices_pan"}.get(rest[1])
        if sub:
            return sub if len(rest) == 2 else "engine_env"
    if head in table:
        return table[head] if len(rest) == 1 else "engine_env"
    return "engine_env"


def _env_context(rest: KeyPath) -> str:
    """Contesto dentro un Env/generatore (ricorsivo: nodi annidati)."""
    if not rest:
        return "env"
    head = rest[0]
    if head == "ramp":
        return "ramp" if len(rest) == 1 else _env_context(rest[2:]) if len(rest) > 1 and rest[1] == "step" else "value"
    if head == "drift":
        return "drift" if len(rest) == 1 else _env_context(rest[2:]) if len(rest) > 1 and rest[1] == "step" else "value"
    if head in _ENV_CHILD:
        return _env_context(rest[1:])
    if head == "let":
        if len(rest) == 1:
            return "let"  # i nomi dichiarati in let sono liberi
        # dentro il valore di una variabile: contesto env ricorsivo, cosi' un
        # nodo-expr annidato (o una banda-let) ha hover/completion delle sue
        # chiavi come un nodo top-level
        return _env_context(rest[2:])
    return "value"


def _let_context(rest: KeyPath) -> str:
    """Contesto dentro un blocco ``let:`` di manopole (documento / gruppo /
    voce): ``rest`` e' il path dopo la chiave ``let`` stessa. I nomi delle
    manopole sono liberi; il loro valore riapre un contesto Env ricorsivo
    (scalare, envelope, banda/ramp/values, nodo-expr)."""
    if not rest:
        return "let"
    return _env_context(rest[1:])


def _expand_dotted(rest: KeyPath, axis_names=frozenset()) -> KeyPath:
    """Espande i segmenti puntati di un path di override nella forma annidata.

    ``("axes.density.ramp", "step")`` -> ``("axes", "density", "ramp",
    "step")``: la notazione a chiave puntata che il runtime espande negli
    override di stream (granstudies ``study_spec._expand_dotted_keys``),
    cosi' il contesto e' quello della forma annidata equivalente.

    Sotto ``axes.``/``stack.`` il primo identificatore e' un nome d'asse
    (eventualmente dotted, es. ``grain.duration``): il suo confine e' risolto
    da ``EI.split_axis_key`` (assi dichiarati > registro engine > primo
    segmento) e il nome resta un unico elemento del path espanso.
    """
    if not any(isinstance(s, str) and "." in s for s in rest):
        return rest
    out: List[object] = []
    for seg in rest:
        if not isinstance(seg, str):
            out.append(seg)
            continue
        parts = seg.split(".")
        if parts[0] in ("axes", "stack") and len(parts) > 1:
            axis, tail, _ = EI.split_axis_key(".".join(parts[1:]), axis_names)
            out.extend([parts[0], axis, *tail])
        elif out and out[-1] in ("axes", "stack") and "." in seg:
            axis, tail, _ = EI.split_axis_key(seg, axis_names)
            out.extend([axis, *tail])
        else:
            out.extend(parts)
    return tuple(out)


def _spread_context(rest: KeyPath) -> str:
    """Contesto dentro un blocco ``spread`` (globale o di entry-stream):
    ``rest`` e' il path dopo la chiave ``spread`` stessa."""
    if not rest:
        return "spread"
    head = rest[0]
    if head == "over":
        if len(rest) == 1:
            return "over"
        if len(rest) == 2:
            return "spread_strategy"
        return _env_context(rest[2:])
    if isinstance(head, str) and head.startswith("over."):
        # dotted ``over.<path>`` al primo livello: la chiave collassa ``over``
        # + path, i figli sono la strategy
        if len(rest) == 1:
            return "spread_strategy"
        return _env_context(rest[1:])
    if head == "sweep":
        return "sweep" if len(rest) == 1 else "value"
    if head == "let":
        # manopole di voce: nomi liberi al primo livello, valore Env ricorsivo
        return _let_context(rest[1:])
    if head == "n":
        return "value"
    return "value"


def context_for_path(path: KeyPath, axis_names=frozenset()) -> str:
    """Contesto schema di un key-path concreto del documento.

    ``axis_names``: nomi degli assi dichiarati nel documento base, usati per
    il boundary-match dei nomi d'asse dotted nelle chiavi puntate di override.
    """
    path = tuple(path)
    if not path:
        return "root"
    head = path[0]
    if is_private_key(head):
        # magazzino privato: fuori dal linguaggio, nessun vocabolario. Senza
        # questo ramo ``("_assi",)`` ricadeva sul contesto ``root`` e i suoi
        # figli venivano confrontati con le chiavi del documento.
        return "private"
    if head == "for_each":
        # assi, poi stati, poi i path di uno stato: li valida
        # ``_check_for_each`` sul documento, qui nessun vocabolario. Il terzo
        # livello di una manopola singola e' una chiave del suo generatore.
        if len(path) == 1:
            return "for_each"
        return ("for_each_state" if len(path) == 3 and path[2] not in GEN_VOCAB
                else "value")
    if head == "streams":
        if len(path) == 1:
            return "streams"
        if len(path) == 2:
            return "stream_override"
        sub = path[2:]
        # la notazione puntata degli override equivale alla forma annidata;
        # il sottoalbero ``spread`` resta com'e' (viene consumato prima
        # dell'espansione runtime e le chiavi di ``over`` sono path interi)
        if sub[0] != "spread":
            sub = _expand_dotted(sub, axis_names)
        if sub[0] == "spread":
            return _spread_context(sub[1:])
        return context_for_path(sub, axis_names)
    if head == "base":
        return _engine_context(path[1:])
    if head == "let":
        # blocco ``let:`` di documento (o di gruppo, raggiunto per ricorsione
        # dagli override di stream): manopole a nomi liberi, valori Env
        return _let_context(path[1:])
    if head == "spread":
        return _spread_context(path[1:])
    if head == "axes":
        if len(path) == 1:
            return "axes"
        if len(path) == 2:
            return "value" if path[1] in ("interpolation", "seed") else "axis"
        return _env_context(path[2:])
    if head == "sweep":
        return "sweep" if len(path) == 1 else "value"
    if head == "stack":
        if len(path) == 1:
            return "stack"
        if len(path) == 2:
            return "value" if path[1] in ("seed", "unit") else "walk"
        return _env_context(path[2:])
    if head == "versions":
        if len(path) == 1:
            return "versions"
        if len(path) == 2:
            # chiavi riservate = scalari; ogni altra chiave e' una
            # variabile-generatore Y (Env: values | ramp | banda)
            return "value" if path[1] in ("onset", "duration", "chunk") else "env"
        return _env_context(path[2:])
    if head == "gain_compensation":
        # contesto chiuso: solo alpha/max_shift; i valori sono scalari
        return "gain_compensation" if len(path) == 1 else "value"
    if head == "percorso":
        # blocco top-level riconosciuto ma con schema interno non modellato:
        # contesto aperto, cosi' non fioccano falsi 'unknown-key' sui figli
        return "percorso"
    return "value" if len(path) > 1 else "root"
