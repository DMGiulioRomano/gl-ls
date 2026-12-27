# gl-ls — Granulation Language Server

Language server (LSP) per il **linguaggio di granulazione** degli
`study.yml` di [granulation-studies], che incapsulano la superficie YAML del
[PythonGranularEngine]. Parla LSP standard su stdio: funziona identico in
**VS Code, Neovim, Pulsar**, Helix, Emacs, Sublime, Kate (vedi
[`clients/`](clients/README.md)).

[granulation-studies]: https://github.com/DMGiulioRomano/granulation-studies
[PythonGranularEngine]: https://github.com/DMGiulioRomano/PythonGranularEngine

## Cosa fa

**Diagnostica in tempo reale** — le stesse regole del runtime, mentre scrivi:

- errori di sintassi YAML con posizione; chiavi duplicate;
- una **sezione che non e' un blocco di chiavi** (`base: 0`, `let: []`), alla
  radice o dentro uno stream, e `base.grain`: il runtime ferma lo studio. Una
  sezione lasciata vuota (`base:`) resta valida;
- chiavi sconosciute con suggerimento ("Forse intendevi `values`?") e quick fix;
- generatori Y mutuamente esclusivi (`values` | `ramp` | banda);
- **n-ownership** nelle due direzioni (banda senza `n` senza camminata-X;
  camminata-X con una Y che conta i suoi valori: `values`, `ramp` o banda con
  `n`), sul documento fuso di ogni stream;
- bounds engine su `baseline`, `values` e sugli envelope di `base.*`
  (density da 0.01 in su, volume [-120, 24], ...), compreso il floor di
  `grain.duration` a **1 campione** (`1/output_sr`), quello dell'engine —
  granulation-studies non ne impone piu' uno suo (gl-ls #47). Le posizioni nel
  sample si confrontano nell'unita' in vigore: sotto `loop_unit: normalized`
  `loop_*` stanno in [0, 1], frazioni del file, e non nei minimi in secondi
  (`loop_dur: 0` e' un errore su qualunque file);
- **grafie di registry** scambiate per chiavi YAML (`num_voices` invece di
  `voices.num_voices`, `pointer.deviation` invece di `pointer.offset_range`):
  l'unico errore di questa famiglia che a runtime resta muto — l'override
  atterra dove l'engine non guarda e il parametro resta al default;
- **slot strutturali**: `baseline` e gli elementi di `values` vogliono numeri —
  un nodo-expr, una stringa o una lista li' e' errore (a differenza di
  `base`/`range` di una banda, che sono Env e un `expr:` lo accettano);
- **assi categoriali** (`grain.envelope`, anche sotto un alias): i valori sono
  nomi di finestra del catalogo (`all` no: li' si nominano una per una, con
  quick fix sul refuso), si elencano con `values` e vogliono
  `interpolation: step`, scritta o ereditata. Un nome non si muove nel tempo:
  e' errore l'asse mosso sotto `sweep.mode: envelope`/`both`, e piu' di un nome
  per stream in `stack`. Tutto letto sul documento fuso di ogni stream;
- **assi a dominio discreto** (`grain.read_direction`): i valori sono `-1` e `1`
  e nient'altro — `0` e `0.3` stanno nei bounds ma non nell'insieme — con le
  stesse due regole dei categoriali, `values` e `step`. Un verso pero' si muove,
  sia in `sweep.mode: envelope` sia in `stack`;
- unit della camminata (`hz | s | bpm`), chiavi non ammesse nel walk,
  migrazione dei wrapper deprecati `rand:`/`cps:` (con quick fix);
- coerenza dei conteggi in `spread` (n dichiarato vs posseduti); con **`n` come
  envelope** il conteggio e' il picco di `n(t)`, e i conflitti col gate che il
  runtime genera su `base.volume` (`over.base.volume` dichiarato, volume gia'
  envelope o scritto come espressione) sono errore;
- **nodi-expr valutati davvero** (stessa grammatica del runtime): nomi ignoti,
  Env⊙Env, divisione per zero, `i`/`n` riservati in spread. Le manopole entrano
  coi loro valori, corredi pescati compresi;
- **ogni voce di uno spread**: le expr di `spread.let` e di `over` si valutano
  per `i` da 0 a `n - 1` (fino a 256 voci), e l'errore nomina la prima che rompe:
  `ratio[i]` con piu' voci che elementi e' «voce 3 di 4: indice 2 fuori dal
  corredo». Il `let` di queste expr puo' avere bande (un pescaggio per voce). Se
  `n` o l'indice li muove `versions:`, `percorso:` o `for_each:`,
  si tace. Le manopole di `spread.let` qui sono nomi ignoti: le vedono solo le
  espressioni dello stream generato. E un'espressione ereditata dallo `spread:`
  globale non vede le manopole di gruppo, che il runtime inietta prima della
  fusione: se ha un omonimo nel suo `let`, usa quello. Uno `spread:` globale
  senza `over` non genera niente da solo: lo si giudica fuso con ogni stream, e
  quel che non va sta sullo stream che lo eredita;
- **corredi** (`{list: [...]}`): dichiarazione malformata o nel blocco sbagliato,
  `spread.over` compreso, `len` di cio' che non e' un corredo, elementi che lo
  spread non legge (warning), tipo o `cycle` cambiati da `versions:`, a un
  corredo di documento o di gruppo. L'errore
  sta sulla dichiarazione: chi usa un corredo gia' segnalato non ne aggiunge;
- **manopole `let:`** a tre livelli (documento / gruppo `streams.*` / voce
  `spread.let`): ombreggiamento fra i livelli vietato, manopola non
  referenziata da nessuna espressione (di quella di gruppo contano solo le
  espressioni del suo stream), `values`/`ramp` in `spread.let`, nomi in
  scope delle expr risolti anche sulle manopole; collisione fra `spread.let` e
  le variabili di `versions:`;
- **forma compatta a cicli** (`[pattern, 1, n_reps, ...]`, il ventaglio
  asimmetrico ripetuto), ovunque il runtime la espanda: valore di `let:`, ma
  anche `base`/`range` di banda e camminata e `drift.step`. Due vincoli sono
  dello studio, e sono errori: `end_time` diverso da 1 e punti del pattern a 3
  elementi (`type` e' globale). Gli altri sono quelli del motore, qui sotto;
- **forma degli envelope** (PGE #211 e #288), con la stessa regola per i valori
  di `base:` — ogni chiave che accetta un envelope, comprese `voices.*`,
  `deviation_probability`, `maps.*` e la `curve` delle finestre — e per le
  manopole qui sopra: `n_reps` intero da 1 a 100 000 (il tetto del motore, PGE
  #324), `end_time` finito e oltre l'istante in cui il blocco comincia, `x%` in
  [0, 100] e mai all'indietro (ripetuta va bene), punti piatti con x e y numeri
  (`true` non e' `1`), distribuzione temporale nel registro e coi parametri
  costruibili, elemento non riconosciuto in una lista, dict senza `points`. Sono
  errori: il motore non parte;
- **BP group** (`[points, interp]`, la macrozona con interpolazione propria,
  PGE #64), in forma diretta e dentro un envelope misto: `interp` fuori da
  linear/cubic/step, gruppo con meno di 2 punti (nessun segmento interno),
  annidamento con la forma compatta — e i bounds sui punti del gruppo, che
  prima non venivano mai guardati. I suoi tempi sono **assoluti**, quindi i
  controlli sui breakpoint nudi e sulle `x%` del pattern non gli si applicano;
  se il primo punto non supera il bordo della zona precedente, l'engine trasla
  di `DISCONTINUITY_OFFSET` in silenzio e gl-ls avvisa;
- **`versions:` ad assi ortogonali**: discriminatore Forma 1 (manopole
  co-varianti) / Forma 2 (stati nominati) e segnalazione degli assi misti. Una
  variabile senza valore a riposo in `let:` e' un **warning**: `versions` genera,
  `stack` si ferma. Dove si ferma anche `versions` (dentro `spread:`, nel `let:`
  di documento, uno stato che non la fornisce) resta un errore. Senza
  `duration` ne' `onset` le versioni non hanno un passo, ed e' un errore; lo e'
  anche una manopola che nessuna espressione legge, o un blocco con le sole
  chiavi riservate;
- **traiettorie di `percorso:`** senza valore a riposo in `let:`: lo stesso
  **warning**, con la stessa regola. Resta un errore se il blocco si ferma da
  solo (nessuna timeline, una traiettoria che il runtime rifiuta o che nessuna
  espressione legge);
- **`for_each:`** (una cartella per combinazione, label `k=v__k=v`): la forma
  di un asse la dice il valore, nessun nome e' riservato. Una lista o un
  generatore e' una **manopola singola**, e la chiave e' un path puntato dentro
  il documento; un dict e' un asse a **stati nominati**, col nome libero e i
  path dentro gli stati. I path si seguono sul documento vero (`base.pich.range`
  -> «forse `base.pitch.range`?», `stack.seed` senza un blocco `stack:`, un
  `distribution` senza `base.`), nelle chiavi e negli stati; valori non scalari,
  stati chiamati `values`/`ramp`/`base`, etichette gemelle e assi che toccano lo
  stesso path sono errore; i valori numerici di una manopola su un parametro
  engine si confrontano coi suoi bounds;
- **chiavi private al root** (`_assi:`, prefisso `_`): i magazzini di valori
  riusati via alias YAML non si validano, ne' loro ne' il sottoalbero — cio'
  che l'alias porta altrove si valida dove e' letto;
- **`sweep.orderings` sotto `mode: discrete`** (il default): gli orderings
  sono traversate temporali e il ramo discrete non li legge; con `orders`
  assente valgono `orders: []`, e lo sweep non genera niente in silenzio.
  Warning con due quick fix: togli gli orderings o passa a `mode: envelope`;
- guardia anti-runaway: stima dei breakpoint della camminata-X (> 10000 = errore
  a runtime);
- **superficie PGE v7-v9**: `pointer.loop_unit` non eredita piu' da
  `time_mode` (engine #222), quindi una posizione nel sample lasciata senza
  unita' sotto `time_mode: normalized` e' un **warning con codice condiviso col
  runtime** (`loop-unit-implicito`) e due quick fix — `normalized` per la
  lettura di prima, `seconds` per confermare i secondi; il vocabolario di
  `loop_unit` e' chiuso (`seconds` | `absolute` | `normalized`) e la chiave
  scritta-e-vuota non e' piu' «eredita», e' un errore;
- **`grain.read_direction`** (PGE #207): dominio `{-1, +1}` — un insieme, non
  l'intervallo fra i due — `step` come unica interpolazione dichiarabile
  (dict, per-punto o BP group), e la coppia con `grain.reverse` che l'engine
  rifiuta invece di risolvere per priorita';
- **`deviation_probability`**: `dephase` e' morta (PGE #204 rinomina senza
  alias, quick fix di rinomina), la chiave **scritta e lasciata vuota** e'
  jitter implicito all'1% e non «assente», e da PGE v8 un corpo che non si
  costruisce come envelope e' errore invece di ricadere su un gate al 100%;
- **la banda dei `_range`** (PGE v9): `distribution_mode` (`uniform` |
  `gaussian`) e `range_anchor` (`center` | `min`) a vocabolario chiuso — e
  `distribution_mode` non e' piu' scambiata per `distribution`;
- **la banda relativa** (PGE #267): `grain.duration_range_unit` (`absolute`
  | `relative`) a vocabolario chiuso; sotto `relative` la `duration_range` e'
  una frazione della base, in [0, 1], che `duration_unit` non converte, e una
  banda va dichiarata;
- **mappe caotiche** (PGE #307): `maps:` dentro `base:` (nomi liberi, ogni
  mappa a vocabolario chiuso, i sei tipi del catalogo piu' `custom` con le sue
  equazioni `x:`/`y:`), con le regole che il motore applica al caricamento —
  `clock` e `iterate` insieme, i tetti di `iterate`/`transient`/`clock`, `y0`
  su una mappa a una variabile, un tipo di catalogo con un'equazione accanto;
  le **espressioni del motore** (`(0.02 + 0.08*m1)`) compilate con la stessa
  grammatica dell'interprete, sui nomi dello stream (mappe, `m1.y`, `t`),
  valide sul valore base dei quindici campi in cui il motore le accetta e un
  errore dove le rifiuta; non sono nodi-expr dello studio, e hanno hover e
  token propri. `grain.iot` come terzo modo della densita' (segue
  `duration_unit`, esclusivo con `density`/`fill_factor`/`distribution`
  anche attraverso il merge e gli assi) e `pointer.position`, che rientra a
  capo invece di uscire dai bounds;
- blocco pitch unit-driven, finestre sconosciute, `reverse: true`,
  `loop_end <= loop_start`, `curve` con `type: step`, tempi di banda fuori [0,1]...

**Completamento contestuale** — chiavi per contesto (root, asse, sweep, stack,
walk, spread, superficie engine dentro `base:`), valori enum (finestre,
interpolation, unit, mode...), nomi d'asse dentro `stack:` e `orderings`,
path engine per `path:`, i valori ammessi in `values`/`baseline` di un asse a
dominio enumerato (finestre, verso), path puntati per `spread.over`, file audio per
`sample:`, snippet (nuovo asse, camminata, entry-spread, manopola a cicli).
Funziona anche a documento sintatticamente rotto (inferenza dall'indentazione).
Dentro una stringa `expr:` si propongono i nomi che quell'espressione vede:
manopole di documento, di gruppo e di voce, `let` del nodo, `i`/`n` dove valgono.
Un corredo arriva col suo indice (`ratio[i]`), e nudo dentro `len(`.

**Hover** — documentazione di ogni chiave del DSL; bounds/default/unita' dei
parametri engine; **zona percettiva della density** (ritmo / flutter / banda
audio, dal continuum di Truax); conversioni hz/s/bpm sui valori della
camminata; riepilogo dell'asse (generatore, n, strategy-X, unit risolta, e il
dominio quando si enumera);
legenda dei posizionali di una manopola in forma compatta a cicli; **corredi**,
nel `let:` e dentro una `expr`: gli elementi risolti, quanti sono, accordo o
pattern, e per quelli pescati il seed (i numeri sono quelli che suonano).

**Ricalcoli (code action)** — il cuore:

- **converti la camminata-X tra `hz`/`s`/`bpm` ricalcolando `base`/`range`**:
  il passaggio rate↔periodo inverte i bordi della banda
  (`[20, 25] hz` → `[0.04, 0.05] s`), gli envelope si convertono breakpoint
  per breakpoint sull'unione dei tempi;
- **cambia una `duration` e riscala i breakpoint assoluti**: il server ricorda
  il valore precedente di ogni durata dichiarata — `base.duration` e quella
  propria di ogni stream; dopo la modifica offre "riscala 20s → 30s (×1.5)"
  sugli envelope a tempi assoluti che vivono **su quella** durata (i
  `normalized` si riscalano da soli), compreso l'`end_time` dei formati
  compatti. `base.duration` e' un default, quindi tocca il documento e gli
  stream che non ne dichiarano una propria; la `duration:` di una entry tocca
  lei sola;
- **converti `time_mode` absolute ↔ normalized** ricalcolando i tempi;
- quick fix: rinomina chiave/valore, rimuovi generatore in piu', aggiungi
  `n`/`baseline`/`base.duration`/`pointer.loop_unit`/`interpolation: step`, **sposta la `duration:`
  top-level** dove ora vive (`base.duration` o `versions.duration`),
  appiattisci `rand:`/`cps:`, `sweep.combine`.

**E ancora**: semantic tokens (sezioni, nomi d'asse, marcatori di banda, enum,
espressioni expr tokenizzate); outline del documento; **inlay hint** con la
banda convertita nell'altra unita', il **duty factor** (`density ×
grain.duration`), il riassunto di una forma compatta (`4 cicli · vertice 25% ·
wrap`) e, sotto `loop_unit: normalized`, i **secondi reali** delle posizioni nel
sample (`loop_end: 0.363636  ≈ 2.00 s`) — sulla durata del *sample*, letta
dall'header del file (wav, aiff, flac), non su `base.duration`; legenda dei posizionali di un BP group (`3 punti · cubic · t 0–1
(assoluti)`) con snippet per scriverlo; **code lens** con le varianti sweep per
ordine, la durata
stimata, i breakpoint stimati d'ogni camminata e gli stream generati da ogni
spread; go-to-definition/references sui nomi d'asse; link ai sample.

## Installazione

```bash
./setup.sh          # crea .venv e installa gl-ls (equivalente: make install)
.venv/bin/glls --version
```

Poi collega l'editor: [`clients/README.md`](clients/README.md). Per Neovim
c'e' anche `make install-nvim`, che installa il server e configura
`~/.config/nvim` in automatico.

## Test

```bash
make tests          # unit + e2e
make e2e-tests      # solo end-to-end: client LSP reale su subprocess
```

Gli e2e parlano il protocollo vero (JSON-RPC, framing Content-Length, stdio)
con il server in subprocess e applicano davvero i TextEdit delle code action,
verificando i numeri ricalcolati.

## Architettura

```
src/glls/
├── yamlpos.py      # parse YAML posizionale tollerante (span, duplicati)
├── model.py        # modello semantico (assi, camminate, spread, unit)
├── schema.py       # schema dichiarativo del DSL (contesti, doc, enum)
├── merged.py       # il documento fuso per stream, con la provenienza
├── for_each.py     # forma degli assi esterni, path sul documento, etichette
├── engine_info.py  # superficie engine PGE (bounds, finestre, unita')
├── envelope_form.py # forma degli envelope, come la giudica il motore
├── exprlang.py     # valutatore del nodo-expr (allineato a granstudies)
├── generatori.py   # rampa, banda, corredo: gli stessi numeri del runtime
├── manopole.py     # le manopole di `let:` coi loro valori, e chi le muove
├── espressioni.py  # il cursore dentro un `expr:`, i nomi che vede, i corredi
├── convert.py      # conversioni hz/s/bpm e riscala tempi (pure, testate)
├── diagnostics.py  # le regole del runtime come diagnostiche LSP
├── completion.py   # inferenza contesto da indentazione + schema
├── hover.py · semtokens.py · symbols.py · inlay.py · lens.py
├── actions.py      # code action di ricalcolo e quick fix
├── navigation.py   # definition/references assi, link ai sample
├── positions.py    # posizioni nel sample: unita' in vigore e secondi reali
├── audioinfo.py    # durata di un file audio dall'header (solo stdlib)
└── server.py       # wiring pygls
```

Dettagli e decisioni: [`docs/architettura.md`](docs/architettura.md).

gl-ls e' **standalone**: non importa granstudies ne' l'engine; replica la loro
superficie osservabile (documentata in `docs/study-yml-reference.md` e
`docs/reference/yaml.md` dei rispettivi repo). Quando quella superficie cambia,
va aggiornato lo snapshot in `engine_info.py`/`schema.py`.

Ogni riga di `engine_info.PARAMS` dichiara in `ORIGINS` da dove vengono i suoi
numeri — parametro del registry engine (coi bounds del *valore* o quelli della
*banda*, che sono altri numeri), unita' di pitch, o costante di studio. Chi ha
anche granulation-studies col suo submodule engine esegue la verifica
incrociata, che percorre quella mappa e pretende sia totale:

```bash
PYTHONPATH=/percorso/a/granulation-studies/src make unit-tests
```

Senza quel checkout i test si saltano (in CI non c'e' l'engine).
