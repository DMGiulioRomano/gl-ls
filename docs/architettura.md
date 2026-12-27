# Architettura di gl-ls

## Problema

Il linguaggio degli `study.yml` e' denso di invarianti non locali
(*n-ownership* tra Y e camminata-X, conteggi di spread, bounds engine, unita'
della banda) che oggi emergono solo lanciando `make sweep`/`make stack`. E i
numeri del file vivono in spazi diversi (rate vs periodo, tempi assoluti vs
normalizzati): cambiare `unit` o `duration` significa ricalcolare a mano.

## Modello

Tre strati, tutti puri e testabili senza LSP:

1. **Parsing posizionale** (`yamlpos`): `yaml.safe_load` per i dati +
   `yaml.compose` per gli span di chiavi e valori, indicizzati per key-path
   (`("stack", "density", "base") -> Span`). Tollerante: su errore di
   sintassi il documento porta la diagnostica e le feature testuali
   (completion) restano vive.
2. **Modello semantico** (`model`, `schema`, `engine_info`): la vista del
   linguaggio (assi con generatore e n, camminate con unit risolta per
   precedenza, spread con conteggio) e lo schema dichiarativo dei contesti
   (chiavi ammesse, doc, enum). Gli override di stream si mappano sugli
   stessi contesti del top-level (simmetria del deep-merge).
3. **Feature LSP** (diagnostics, completion, hover, actions, ...): funzioni
   `Document x StudyModel -> tipi lsprotocol`, senza stato proprio. Lo stato
   di sessione (memoria delle duration per la code action di riscala) vive
   nel `GllsServer`.

## Decisioni

- **Standalone**: gl-ls non importa granstudies/PGE. Replica la superficie
  osservabile (bounds, enum, regole di parse, grammatica expr) come snapshot
  dichiarativo. Costo: va tenuto allineato; beneficio: il server si installa
  ovunque senza l'engine, e non esegue codice del progetto aperto.
- **Lo snapshot si verifica, non si importa** (gl-ls #43). granstudies ha
  smesso di tenere una tabella di bounds propria proprio perche' divergeva, e
  la domanda "regge quella di `engine_info`?" e' tornata da li'. La risposta e'
  no per conto suo, ma un import non e' il rimedio: dei tre disallineamenti
  trovati in quel giro, due erano *nomi* (`num_voices` per
  `voices.num_voices`) e il terzo — il minimo di `grain.duration` — era una
  costante di **studio**, `MIN_GRAIN_SAMPLES = 4`, che nell'engine non esiste
  (granulation-studies l'ha poi tolta: oggi il floor e' il campione
  dell'engine, `1/output_sr`, gl-ls #47).
  `pge.api.parameter_bounds()` non avrebbe detto niente su nessuno dei due, e
  il termine di paragone giusto non e' l'engine ma granstudies, che di questi
  `study.yml` e' il runtime. Vale quindi la stessa forma del contratto sui
  codici: nessuna dipendenza, una **verifica opportunista**
  (`test_snapshot_granstudies.py`) che confronta path e bounds col runtime
  quando e' importabile e in CI si salta.
- **La verifica dev'essere totale, o guarda dove il drift non c'e'**. Il primo
  giro chiedeva a granstudies, che pero' non indicizza tutti i path dello
  snapshot (l'elenco di quelli fuori lo tiene il test, `FUORI_DAL_RUNTIME`):
  quelli non erano confrontati con niente, e li' sono
  rimasti per un giro quattro bounds sbagliati. Erano le chiavi `_range` — la
  banda della randomizzazione per grano — prese dai bounds del *valore* invece
  che da quelli della banda: `min_range`/`max_range` sono altri numeri e molto
  piu' stretti (`volume_range` 24 dB contro i 132 di escursione del valore,
  `pan_range` un giro contro dieci, `grain.duration_range` 1 s contro 10). Tutti
  e quattro nella direzione peggiore: piu' larghi del vero, quindi l'editor
  taceva su cio' che il parser dell'engine rifiuta con `ParameterBoundError`.
  Il rimedio non e' un altro confronto ma una **provenienza dichiarata**:
  `engine_info.ORIGINS` dice per ogni path da dove vengono i suoi numeri
  (registry engine con lo slot `value`/`range`, unita' di pitch, o `studio`
  quando l'engine non ha niente da dire), il test la percorre tutta e ne
  pretende la totalita' su `PARAMS`. Un path aggiunto domani non puo' entrare
  senza dire contro cosa si verifica. L'engine lo si raggiunge **attraverso**
  granstudies — e' il suo submodule, con la patch di `VOLUME_MAX_DB` gia'
  applicata: sempre il runtime, guardato un livello piu' sotto.
- **I path sono chiavi YAML, non nomi di registry**. Tre parametri hanno due
  grafie, e la seconda non e' un sinonimo: `num_voices`/`scatter` vivono
  dentro il blocco `voices:`, e `pointer_deviation` si dichiara come
  `pointer.offset_range`. Scritta la grafia di registry, l'override atterra
  dove l'engine non guarda: il render gira, il parametro resta al default e
  nessun runtime protesta. E' l'unico errore di questa famiglia che sia
  *muto*, quindi ha un codice suo (`registry-spelling`) invece di nascondersi
  dietro `unknown-path`, che invita a cercare un refuso. La mappa vive in
  `engine_info.REGISTRY_NAMES`.
  Le divergenze dal runtime sono un'altra cosa, e stanno in due tabelle che la
  verifica incrociata tiene oneste: `engine_info.REGISTRY_SPELLINGS` (path che
  granstudies indicizza col nome di registry) e
  `engine_info.RUNTIME_VALUE_FOR_RANGE` (path di cui legge i bounds del valore
  dove la chiave YAML e' una banda). Oggi sono vuote: granstudies indicizza
  `voices.num_voices` e `voices.scatter`, e non conosce piu'
  `pointer.deviation`. La diagnostica resta, perche' un asse su `num_voices`
  passa ancora il suo parse senza un errore.
- **Una modifica segue lo stile del blocco che tocca** (gl-ls #71). Un blocco a
  righe finisce dove finisce il suo testo, non dove cade il mark di YAML, che sta
  sul token dopo (`Document.written_span`). In uno in riga (`pan: {baseline: 0}`)
  la riga e' anche delle altre chiavi: una chiave si toglie con la sua virgola
  (`_flow_item`) e si aggiunge fra le graffe (`_first_key`). Dove non si puo'
  scrivere bene l'azione non si offre: sotto un alias il testo e' dell'ancora,
  che serve anche altrove.
- **Ricalcoli come code action con TextEdit**, non come comandi custom: cosi'
  funzionano in ogni client senza supporto speciale (`workspace/applyEdit`
  non serve, l'edit viaggia nella risposta).
- **Memoria delle duration**: al parse il server confronta ogni durata
  dichiarata — `base.duration` e quella propria di ogni entry di `streams:` —
  con l'ultimo valore visto; una differenza arma la code action "riscala
  vecchio -> nuovo" finche' non si torna al valore di partenza. Nessun
  protocollo extra, funziona con qualsiasi client. La chiave della memoria e'
  un **key-path**, non una stringa: le durate per-stream vivono sotto un nome
  libero che puo' contenere punti, e una stringa andrebbe riparsata. La
  `duration:` top-level non si segue: e' vietata, e ha gia' due quick fix che
  la spostano.
- **La riscala ha uno scope**, non solo un fattore: `_roots_inheriting` e' la
  catena di `duration_for` letta al contrario — non "da dove viene la durata di
  questo stream" ma "di chi e' la durata che ho in mano". `base.duration` e' un
  *default*, quindi vale per il documento e per gli stream che non ne
  dichiarano una propria; la `duration:` di una entry vale per lei sola.
  Riscalare tutti i blocchi `base:` era corretto finche' la durata era una
  sola, e con la durata per-stream sposta breakpoint di stream la cui timeline
  non e' cambiata.
- **Lo stato del processo si legge per stream, non per documento**: il runtime
  valida il documento *merged* di ogni entry di `streams:`, dove il blocco
  `stack:` (o `duration:`) dell'override e' diventato top-level. Le domande
  "c'e' lo stack?" e "questo asse ha una camminata?" hanno quindi una risposta
  per stream — `StreamInfo.declares_stack`/`stack_paths`/`stack_nulled` e
  `StudyModel.walk_in_stream` — e le tre risposte possibili (dichiarata,
  ereditata, annullata con `asse: null`) sono tutte e tre diverse. Leggerle sul
  documento base costava un falso positivo e due falsi negativi.
- **La durata e' per-stream** (granstudies #42): non esiste una durata di
  documento dichiarata — quella e' dedotta, `max(onset + duration)`. Il
  modello espone una catena (`StudyModel.duration_for(stream)`: `duration:` di
  entry > `base.duration` > durata di replica di `versions:`/`percorso:`)
  invece di un campo, e ogni stima che dipende da una durata (anti-runaway
  della camminata, code lens dei breakpoint, inlay dei tempi normalizzati)
  passa da li'. Un campo unico li aveva fatti morire in silenzio quando il
  top-level e' stato vietato.
- **Conversione unit**: preserva la *banda* punto per punto (bordi invertiti
  nel passaggio rate<->periodo, unione dei tempi per envelope disallineati) e
  rifiuta esplicitamente le forme non statiche (nodi generatore, expr,
  `type: step`, `curve`): meglio nessuna azione che un ricalcolo sbagliato.
- **expr valutate davvero** in diagnostica, con la stessa grammatica
  whitelist del runtime (`exprlang` e' un port di `granstudies.expr`): il
  messaggio d'errore nell'editor coincide con quello di `make stack`.
- **Contratto sui codici, non dipendenza dal runtime** (`codes.py`).
  `granulation-studies` espone i propri controlli non fatali come funzioni pure
  con codici stabili, e importarli toglierebbe la duplicazione — ma il server
  e' solo stdlib + pygls di proposito, perche' gira dentro l'editor, e
  dipenderne legherebbe le versioni dei due repo. Si condivide invece la cosa
  su cui un consumatore **agisce**: il nome della regola. I codici condivisi
  stanno in `codes.SHARED`, fissati alla lettera da `test_codici.py`, che
  quando `granstudies` e' importabile verifica anche l'accordo con il runtime e
  segnala i codici nuovi non ancora dichiarati. In CI quella verifica si salta:
  e' precisamente il punto: la dipendenza non c'e'.

- **La superficie engine e' un versionato, non una foto** (PGE v7-v9). Fra la
  v7.0.0 e la v9.0.2 quattro cose che gl-ls valida hanno cambiato significato,
  e ognuna ha lasciato una regola con una forma diversa:
  - `pointer.loop_unit` **non eredita piu'** da `time_mode` (engine #222). Il
    cambiamento e' silenzioso — nessun errore, suono diverso — quindi la
    regola e' un **warning col codice condiviso** `loop-unit-implicito`: lo
    stesso che `granstudies.diagnostics.check_loop_unit` emette al load e che
    l'engine stampa a render time. Dei tre, questo e' l'unico che arriva prima
    dell'ascolto. Si guarda il `pointer` **efficace** (base merged con
    l'override) e si attribuisce sull'override, cosi' il difetto di un base non
    si moltiplica per gli stream che lo ereditano e uno stream che azzera una
    posizione non eredita un rilievo che non gli appartiene;
  - `grain.read_direction` ha un **dominio**, l'insieme `{-1, +1}`, non un
    intervallo. I bounds `[-1, 1]` restano nel registro di `engine_info` —
    li' li legge `spread.over` — ma il blocco engine e gli assi (gl-ls #58) li
    saltano: il generico tacerebbe su `0` e su `0.3`, che i bounds ammettono, e
    parlerebbe una seconda volta su `5`, dove la regola del dominio ha gia'
    detto la cosa piu' precisa;
  - `deviation_probability` accetta corpi che il runtime costruisce e corpi che
    rifiuta. La sua regola segnala i corpi che non sono un envelope in nessuna
    lettura (lista vuota, lista di scalari, stringa); quelli che lo sembrano e
    non si costruiscono li dice la forma degli envelope (sotto). Un generatore
    dello studio (`{expr: ...}`, banda, `values`) non si giudica affatto:
    diventa un envelope prima che l'engine lo veda;
  - `onset` e `duration` sono **opzionali** per l'engine (PGE #220 e #205): le
    condizioni di esistenza di uno stream restano due, `stream_id` e `sample`.
    Lo `stack:` degli studi pretende comunque una durata, ed e' una regola
    dello studio, non dell'engine — le fasi si misurano sul tempo dello stream,
    non su quello del file audio.

- **La forma di un envelope ha una funzione sola** (`envelope_form.py`, gl-ls
  #53 e #59). Il motore ha portato i guard di forma in `EnvelopeBuilder` (PGE
  #211) e nel costruttore di `Envelope` (#288), per ogni chiave; il runtime di
  studio espande le manopole con quello stesso builder. Due specchi sarebbero
  andati ciascuno per conto suo, percio' `builder_problems` e' il builder ed
  `envelope_problems` il costruttore che lo chiama: `base:` passa dal secondo,
  le manopole dal primo, piu' i due vincoli dello studio. L'accordo e' sul
  **verdetto**: nessun problema se e solo se il motore costruisce, e
  `test_forma_envelope_motore.py` lo prova su un corpus generato quando il
  motore c'e'. Sul messaggio invece gl-ls e' libero: dove il motore dice
  «elemento non riconosciuto» (`n_reps: 2.5`), qui si nomina lo slot. Dove una
  regola piu' vecchia ha gia' parlato della stessa riga (l'interp di un gruppo,
  il verso di `read_direction`) la forma tace.

- **Un contesto che lo schema non conosce non e' il `root`** (gl-ls #48). Il
  ripiego di `context_for_path` per una chiave top-level ignota e' il contesto
  `root`, e i figli di quella chiave venivano quindi confrontati col
  vocabolario del documento: sullo studio 001-41 undici warning, tutti falsi —
  i figli di `_assi:` fino a suggerire `speed` -> `seed`, e i path di
  `for_each:` letti come chiavi del documento. I due blocchi hanno ora un
  contesto proprio, e nessuno dei due e' chiuso:
  - una chiave **privata** (prefisso `_`, solo al root) apre il contesto
    `private`, senza vocabolario, e resta fuori anche dalle regole che
    percorrono il documento intero (nodi-expr, posizioni puntate del rilievo
    su `loop_unit`). Il magazzino e' fatto per essere riusato via alias: cio'
    che l'alias porta in `axes:` si valida li', dove e' letto;
  - **`for_each:`** ha chiavi che lo schema non puo' giudicare da solo, e una
    regola propria: la decisione qui sotto.
- **La forma di un asse di `for_each:` la dice il valore, e un path si segue sul
  documento** (gl-ls #57). Il primo giro aveva modellato il blocco dal testo di
  una issue, con `coppia` come nome riservato: nel runtime nessun nome lo e', e
  ogni asse a stati chiamato in un altro modo era un falso rosso. Ora
  `for_each.py` replica le due cose che contano. La prima e' il discriminatore:
  lista o generatore = manopola singola, la chiave e' un path; dict = stati
  nominati, la chiave e' libera e i path sono dentro gli stati. La seconda e'
  `assign`, cioe' `_set_path`: a ogni livello vale la chiave che il documento ha
  davvero, creare una foglia e' lecito, creare una sezione no. Lo schema da solo
  sbaglierebbe in tutti e due i versi: conosce `stack.seed` anche dove manca lo
  `stack:`, e non conosce i nomi liberi. Parla quindi dopo, e solo della foglia
  che la patch crea: li' il runtime lascia passare qualunque nome, e un refuso
  non muove niente. E' un **warning**; cio' che il runtime rifiuta e' un errore.
  Le chiavi che il documento non accetta piu' (`duration` top-level, `dephase`)
  lo schema le conosce per poterle spiegare, e si fermano a parte. Ogni stato si
  prova da solo su una copia del documento: due assi che si toccano sono gia' un
  errore, quindi nessuno puo' preparare la sezione che serve a un altro.
- **Un dominio enumerato e' del path, e si legge sul documento fuso** (gl-ls
  #56, #50, #58). Un asse su `grain.envelope` elenca nomi: gli slot strutturali e
  i bounds, scritti per i numeri, li' erano falsi rossi. Uno su
  `grain.read_direction` elenca numeri di un insieme, e i bounds tacevano su `0`.
  E' lo stesso concetto — i valori si enumerano e si salta dall'uno all'altro — e
  cambia solo il tipo degli elementi e se l'asse si puo' muovere (`kind`). `engine_info` tiene il
  dominio (`enumerated_domain`), con le ragioni che entrano nei messaggi; il
  catalogo e' quello di `WindowRegistry` — verificato nome per nome da
  `test_snapshot_granstudies.py`, non importato — e non ha `all`, che in
  `base.grain.envelope` e' una parola dell'engine e non una finestra. Le regole
  incrociano blocchi diversi (`axes`, `sweep`, `stack`) e un override puo'
  risolverle o violarle, percio' `_check_merged_axes` non guarda il
  documento base ma quello **fuso** per stream, come il runtime. Lo ricostruisce
  `merged.py`, che di ogni chiave ricorda chi l'ha scritta: il rilievo cade su
  una riga vera, e un difetto del documento si dice una volta sola. Le due
  guardie sul movimento (`axis-not-moved`, `axis-one-per-stream`) nel runtime
  sono errori della generazione, non del parse: qui sono errori anche loro,
  perche' il comando fallisce comunque.
- **Sotto `loop_unit: normalized` cambiano i bounds, non solo l'unita'** (gl-ls
  #54). I 0.005 secondi di `loop_dur` confrontati con una frazione rifiutavano
  `0.003`, che su un file di 10 s sono 30 ms. La prima lettura era che senza la
  durata del file non si potesse confrontare niente; il runtime ha trovato due
  cose che dalla durata non dipendono, e qui si rispecchiano: il tetto e' la fine
  del file, cioe' **1**, e il segno non cambia, cioe' il minimo e' **0** — anche
  per `loop_dur`, dove e' piu' largo del vero. Li' pero' lo zero e' escluso,
  `(0, 1]`: 0.005 secondi sono piu' di zero su qualunque file, e il motore
  rifiuta lo stream (granulation-studies #106). Il dominio si sostituisce in
  `info_for`, come per le bande `relative`, quindi hover e diagnostica dicono la
  stessa cosa. `pointer.start` ha solo il minimo: oltre la fine l'engine rientra
  col modulo. Una `loop_unit` fuori vocabolario non confronta nulla.
- **Una posizione normalizzata si legge sulla durata del sample** (gl-ls #48).
  Sotto `loop_unit: normalized` `start`/`loop_*` sono frazioni della durata del
  *sample* — non della `duration` dello stream, che e' il riferimento
  dell'asse X degli envelope: `granstudies.gainmap` fa la stessa distinzione
  (`start * n_frames` contro `start * sr`), e confonderle darebbe un numero
  plausibile e falso. L'unita' in `engine_info` e' quindi una funzione di
  `loop_unit` (`info_for`), e l'inlay/l'hover dicono i secondi reali leggendo
  la durata dall'header del file (`audioinfo`: RIFF/RF64, AIFF/AIFC, FLAC, solo
  stdlib — `wave` rifiuta i WAV float, `aifc` non c'e' piu' da Python 3.13, e
  `soundfile` costerebbe la scelta standalone). Sample e `loop_unit` si
  risolvono per stream come la durata (override > `base:`), e uno stato di
  `for_each:` vale per i valori scritti accanto; se il documento riscrive
  `base.sample` anche altrove (for_each, spread, versions) il sample di una
  lettura e' uno dei possibili, e l'etichetta lo nomina invece di tacerlo.
  Senza file (buffer non salvato, sample assente) nessun numero: meglio
  nessuna risposta che una durata indovinata.
- **Una banda relativa non ha unita'** (gl-ls #49, PGE #267).
  `grain.duration_range_unit: relative` fa di `grain.duration_range` una
  frazione della durata base, letta istante per istante. Tre conseguenze, una
  per lato del mirror. La chiave entra nel vocabolario chiuso di `grain`, a
  valori `absolute` | `relative` (assente vale `absolute`; vuota o fuori
  vocabolario e' errore, perche' l'engine distingue assente da nullo), e
  `relative` senza una banda dichiarata — nel blocco efficace, in un asse o in
  una chiave puntata — e' l'errore che l'engine alza al parse. La conversione
  d'unita' (`diagnostics._UNIT_SCALED`, mirror di
  `Stream._pre_normalize_grain_params`) si ferma alla base: una frazione non
  si converte, e convertirla portava `2.0` sotto `samples` a `4.2e-05`, dentro
  i bounds dove l'engine si ferma. E i bounds della banda diventano il dominio
  relativo (`RELATIVE_RANGE_BOUNDS`), che **sostituisce** quello assoluto: i
  due `1` coincidono per caso, e `engine_info` li tiene come due numeri.
  L'unita' si legge per blocco con l'eredita' di `duration_unit` (override,
  altrimenti `base:`), e `info_for` la porta all'hover. La banda governata da
  una chiave d'unita' e' `RANGE_UNIT_PATHS`, mirror di
  `ParameterSpec.range_unit_path`: `test_snapshot_engine_range_unit.py` la
  confronta col motore quando c'e', cosi' cablare la banda relativa su un
  secondo parametro, lato engine, fa diventare rosso qui.

## Limiti noti

- La conversione unit non tratta i nodi generatore annidati dentro
  `base`/`range` (rifiutata con `ConversionError`, l'azione non compare).
- Il riscala della duration tocca gli envelope in forma lista e dict
  (`points`, con `time_mode` locale rispettato) e l'`end_time` dei compatti;
  non i `values` di spread (semantica ambigua).
- I bounds dinamici dell'engine (`loop_* <= sample_dur`) non sono verificati
  **in secondi**. Sotto `loop_unit: normalized` si': vedi la decisione sopra.
  Una frazione positiva piccola di `loop_dur` passa, e su un file corto la
  rifiuta il motore.
  La durata del sample gl-ls ora la sa leggere (la usa l'inlay delle posizioni
  normalizzate), ma la diagnostica guarda il documento e basta: una regola che
  dipende da un file che cambia senza che il documento cambi darebbe errori
  che nessuna modifica al testo spiega. Da PGE v5.1.0 `pge.api.parameter_bounds()`
  li espone gia' risolti, ma dipenderne costerebbe la scelta standalone e non
  chiuderebbe il drift che conta: i bounds che questi `study.yml` devono
  rispettare sono quelli di granstudies, che sull'engine ne cambia uno
  (`VOLUME_MAX_DB`). Vedi la decisione sopra.
- `pitch.range` non ha bounds nello snapshot: il suo `max_range` dipende
  dall'unita' attiva (36 in semitoni, 3600 in cents, 2.0 in `ratio`), quindi
  non e' una riga di `PARAMS` ma una funzione del blocco. La chiave e' nota a
  `schema.py` — completion e hover ci sono — e il valore passa senza confronto.
- Tre path hanno bounds **nostri** e non dell'engine, dichiarati
  `studio` in `ORIGINS`: `pointer.start` (che l'engine tratta come valore raw,
  `is_smart=False`, senza bounds) e `onset`/`duration` (campi di
  `StreamContext`, non parametri del registry). Il minimo a 0 e' strutturale —
  una posizione in un file non e' negativa, la timeline comincia a zero — ed e'
  l'unico posto dove gl-ls e' piu' stretto del runtime.
- La `loop_unit` che si legge per i valori di un asse e' quella di ogni stream;
  `grain.duration_unit` e `grain.duration_range_unit` restano invece quelle del
  documento.
- Un `loop_unit` scritto per **path puntato** (`base.pointer.loop_unit` in
  `spread.over`/`versions:`) non viene visto dal rilievo sulla migrazione, che
  quindi darebbe un falso positivo. E' il limite del gemello runtime, accettato
  per la stessa ragione: la forma non esiste nel corpus, `loop_unit` e' un
  meta-parametro e non un asse. Sulle **posizioni** scritte per path puntato la
  copertura e' invece un soprainsieme di quella del runtime — vale anche la
  grafia `base.pointer.start.values`, col marcatore del generatore in coda al
  path — e in direzione sicura: quei valori l'engine li legge davvero in
  secondi.
- Il controllo dei **bounds** non entra nel pattern di una forma compatta, ne'
  nei breakpoint in forma `{t, v}`: guarda i breakpoint nudi e i BP group.
- La forma di un envelope si giudica dove il motore la costruisce sempre. Tace
  sui valori che un'altra chiave copre (`density` sotto `fill_factor`,
  `loop_dur` sotto `loop_end`, le probabilita' di un verso non dichiarato). Due
  blocchi compatti che si toccano sotto `time_mode: normalized` si decidono
  sull'ultima cifra dopo la scala del motore, che qui non si rifa'.
- Il tetto di `n_reps` (100 000, PGE #324, gl-ls #82) conta le ripetizioni, non
  i punti prodotti: un pattern lunghissimo passa, qui come nel motore. Finche'
  il submodule di granulation-studies resta ad `ace4ce8`, che il tetto non ce
  l'ha, gl-ls e' piu' severo di quel motore. Nella suite intera i confronti
  usano quel submodule e il test del tetto si salta: si lancia
  `test_forma_envelope_motore.py` da solo, con `PGE_SRC` su un motore da
  `9be719d` in poi.

- Il documento **patchato** da una combinazione di `for_each:` non si valida per
  intero. Una patch assegna la chiave che nomina, e un documento sano puo'
  diventare rotto: il caso piu' probabile, `axes.x.values` su un asse che ha gia'
  un altro generatore, ha la sua regola (`for-each-generator`) quando lo produce
  uno stato da solo; se lo producono due assi insieme passa muto. Passano muti
  anche i **valori** dentro gli stati (di uno stato si seguono i path), i valori
  di `ramp` e banda, e un errore che nasce solo dalla patch, come una
  `duration` negativa. Dei valori di una manopola si confrontano coi bounds solo
  i numeri nudi di una lista o di `values:`.

- Le altre regole degli assi guardano il documento base: due generatori scritti
  nello stesso override, o un `orders` che diventa ridondante solo dopo il merge,
  passano muti. `merged.py` ha quello che serve per portarcele. Di un valore che
  viene da `spread.over` si sa che c'e', non quanto vale: li' un asse enumerato
  tace.

- Le espressioni di uno spread si valutano per le prime 256 voci
  (`diagnostics.MAX_VOCI`) e un corredo generato oltre 10.000 elementi non si
  calcola (`generatori.MAX_ELEMENTI`): sono conti da rifare a ogni tasto. Oltre
  si tace.
- Di una manopola mossa da `versions:`, `percorso:` o `for_each:` non si provano
  i valori che prende: gli errori che dipendono da lei non si riportano, nemmeno
  quando romperebbero ogni combinazione.
- Il completamento dentro una `expr:` lavora su una riga sola, e vuole che il
  resto del documento si legga: la riga che si scrive la chiude lui
  (`espressioni.cursore`), le altre no. Uno scalare a blocco (`expr: >`) resta
  fuori.

## Estendere

- **Nuova unita' X**: una entry in `engine_info.X_UNITS` + le lambda in
  `convert._TO_HZ`/`_FROM_HZ` + test in `test_convert.py`.
- **Nuova regola di diagnostica**: una funzione in `diagnostics.py` che
  aggiunge al `Bag`, con `code` stabile; se ha un fix, `data={"fix": ...}` e
  il ramo corrispondente in `actions.quickfixes`. Se il runtime emette la
  stessa regola, il codice va in `codes.SHARED` con la stessa stringa; se la
  anticipa e basta, in `codes.STATIC_ONLY`, dove il nome e' libero.
- **Nuova chiave del DSL**: una `Key` nel contesto giusto di `schema.py`
  (doc markdown inclusa): completion e hover la vedono da sole.
