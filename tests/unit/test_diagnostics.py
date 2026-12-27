"""Unit test della diagnostica: ogni regola del runtime vista dall'editor."""
from glls import diagnostics, model, yamlpos

BASE = """study_id: t
base:
  onset: 0
  duration: 6
  sample: corpus.wav
axes:
  density:
    baseline: 20
    values: [10, 30]
"""


def diags_of(text):
    doc = yamlpos.parse(text)
    m = model.build(doc)
    return diagnostics.collect(doc, m)


def codes(text):
    return {d.code for d in diags_of(text)}


def test_valid_study_no_diagnostics():
    assert diags_of(BASE) == []


def test_stack_requires_duration():
    # nessuna fonte risolve una durata: ne' base.duration ne' una entry
    text = BASE.replace("  duration: 6\n", "") + "stack: {}\n"
    assert "stack-duration" in codes(text)


def test_onset_e_duration_sono_opzionali():
    """Le condizioni di esistenza di uno stream sono due, ``stream_id`` e
    ``sample`` (PGE #205 e #220): ``duration`` assente vale la durata del
    sample, ``onset`` assente vale l'origine della timeline. Marcarle
    obbligatorie sarebbe un errore su uno YAML che l'engine renderizza."""
    text = BASE.replace("  onset: 0\n", "").replace("  duration: 6\n", "")
    assert diags_of(text) == []


def test_lo_stack_pretende_comunque_una_duration():
    """Regola dello studio, non dell'engine: le fasi dello sweep si misurano
    sul tempo dello stream, non su quello del file audio."""
    text = BASE.replace("  duration: 6\n", "") + "stack: {}\n"
    assert "stack-duration" in codes(text)


def test_stack_duration_from_base_not_flagged():
    # base.duration e' il default di documento: gli stream la ereditano
    assert "stack-duration" not in codes(BASE + "stack: {}\n")


def test_stack_duration_from_stream_entry_not_flagged():
    text = BASE.replace("  duration: 6\n", "") + """stack: {}
streams:
  a:
    duration: 12
"""
    assert "stack-duration" not in codes(text)


def test_stack_duration_flagged_only_on_the_orphan_stream():
    text = BASE.replace("  duration: 6\n", "") + """stack: {}
streams:
  a:
    duration: 12
  b:
    base:
      volume: -6
"""
    ds = [d for d in diags_of(text) if d.code == "stack-duration"]
    assert len(ds) == 1 and "'b'" in ds[0].message


def test_stack_duration_from_stream_base_not_flagged():
    text = BASE.replace("  duration: 6\n", "") + """stack: {}
streams:
  a:
    base:
      duration: 12
"""
    assert "stack-duration" not in codes(text)


def test_stack_duration_from_versions_duration_not_flagged():
    # il passo delle versioni viene iniettato come base.duration della combo
    text = BASE.replace("  duration: 6\n", "") + """stack: {}
versions:
  duration: 50
  d0: {values: [1, 2]}
"""
    assert "stack-duration" not in codes(text)


def test_stack_duration_still_missing_with_versions_without_step():
    text = BASE.replace("  duration: 6\n", "") + """stack: {}
versions:
  onset: {values: [0, 50]}
  d0: {values: [1, 2]}
"""
    assert "stack-duration" in codes(text)


# --- il divieto di 'duration:' top-level (granstudies #42) -------------------


def test_top_level_duration_forbidden():
    text = "duration: 20\n" + BASE
    d = next(d for d in diags_of(text) if d.code == "top-level-duration")
    assert "base.duration" in d.message and "versions.duration" in d.message


def test_top_level_duration_forbidden_also_with_versions():
    text = "duration: 20\n" + BASE + "versions:\n  d0: {values: [1, 2]}\n"
    d = next(d for d in diags_of(text) if d.code == "top-level-duration")
    assert d.data["fix"]["to_versions"] is True


def test_top_level_duration_fix_targets_base_when_versions_has_step():
    text = ("duration: 20\n" + BASE
            + "versions:\n  duration: 50\n  d0: {values: [1, 2]}\n")
    d = next(d for d in diags_of(text) if d.code == "top-level-duration")
    assert d.data["fix"]["to_versions"] is False


def test_top_level_duration_replaces_the_stack_duration_error():
    # un solo errore, quello vero: il rimedio (spostala in base.duration) copre
    # anche il bisogno dello stack, quindi non si urla due volte
    text = ("duration: 20\n" + BASE.replace("  duration: 6\n", "")
            + "stack: {}\n")
    cs = codes(text)
    assert "top-level-duration" in cs and "stack-duration" not in cs


def test_axis_without_generator():
    text = BASE.replace("    values: [10, 30]\n", "")
    assert "no-generator" in codes(text)


def test_axis_generator_from_group():
    # documento base scarno (solo baseline), forma dichiarata nel gruppo: il
    # runtime valida il merged per stream, non il documento base
    text = BASE.replace("    values: [10, 30]\n", "") + """streams:
  a:
    axes:
      density:
        base: 20
        range: 5
        n: 4
"""
    assert "no-generator" not in codes(text)


def test_axis_generator_from_spread_over():
    # il generatore puo' arrivare da spread.over (un valore per cugino)
    text = BASE.replace("    values: [10, 30]\n", "") + """streams:
  fan:
    axes:
      density:
        range: 5
        n: 4
    spread:
      over:
        axes.density.base:
          values: [10, 20, 30]
"""
    assert "no-generator" not in codes(text)


def test_axis_generator_missing_in_one_group():
    # basta un gruppo scoperto: quello stream fallisce davvero
    text = BASE.replace("    values: [10, 30]\n", "") + """streams:
  a:
    axes:
      density: {base: 20, range: 5, n: 4}
  b:
    base:
      volume: -6
"""
    assert "no-generator" in codes(text)


def test_multiple_generators():
    text = BASE + "    ramp: {start: 1, stop: 5, step: 1}\n"
    assert "multi-generator" in codes(text)


def test_axis_key_dotted_is_engine_path():
    # chiave dotted senza 'path': il path e' la chiave stessa, nessun errore
    text = BASE.replace(
        "  density:\n    baseline: 20\n    values: [10, 30]\n",
        "  grain.duration:\n    values: [0.01, 0.05]\n")
    assert diags_of(text) == []


def test_axis_alias_without_path_warns_unknown():
    # nome non-engine senza 'path': il path derivato non e' un parametro noto
    text = BASE.replace("  density:", "  densty:")
    assert "unknown-path" in codes(text)


def test_axis_redundant_path_hint():
    text = BASE.replace("    baseline: 20\n",
                        "    path: density\n    baseline: 20\n")
    assert "redundant-path" in codes(text)


def test_axis_alias_with_explicit_path_no_hint():
    text = BASE.replace("  density:", "  densita:").replace(
        "    baseline: 20\n", "    path: density\n    baseline: 20\n")
    cs = codes(text)
    assert "redundant-path" not in cs and "unknown-path" not in cs


def test_out_of_bounds_values():
    text = BASE.replace("values: [10, 30]", "values: [10, 0.001]")
    assert "out-of-bounds" in codes(text)


def test_baseline_required_for_density():
    text = BASE.replace("    baseline: 20\n", "")
    assert "baseline-required" in codes(text)


def test_n_ownership_band_without_n_needs_walk():
    text = BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
    assert "n-ownership" in codes(text)
    # con la camminata in stack l'errore sparisce
    ok = text + "stack:\n  density:\n    base: 5\n"
    assert "n-ownership" not in codes(ok)


def test_n_ownership_walk_with_enumerating_y():
    text = BASE + "stack:\n  density:\n    base: 5\n"
    assert "n-ownership" in codes(text)


def test_stack_unknown_axis():
    text = BASE + "stack:\n  densty:\n    base: 5\n"
    assert "unknown-axis" in codes(text)


def test_stack_rand_wrapper_migration():
    text = (BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
            + "stack:\n  density:\n    rand: {cps: {base: 5, range: 2}}\n")
    assert "rand-wrapper" in codes(text)


def test_stack_bad_unit():
    text = (BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
            + "stack:\n  unit: ms\n  density:\n    base: 5\n")
    assert "bad-unit" in codes(text)


def test_walk_extra_keys():
    text = (BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
            + "stack:\n  density:\n    base: 5\n    curve: 2\n")
    assert "walk-keys" in codes(text)


def test_walk_nonpositive_band():
    text = (BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
            + "stack:\n  density:\n    base: [[0, 5], [1, 0]]\n")
    assert "walk-nonpositive" in codes(text)


def test_walk_runaway_estimate():
    text = (BASE.replace("values: [10, 30]", "base: 5\n    range: 10")
            + "stack:\n  density:\n    base: 2000\n")
    assert "walk-runaway" in codes(text)


def test_sweep_combine_removed():
    text = BASE + "sweep:\n  combine: parallel\n"
    assert "sweep-combine" in codes(text)


def test_sweep_orderings_unknown_axis():
    text = BASE + "sweep:\n  orderings:\n    - [density, grain]\n"
    assert "unknown-axis" in codes(text)


TWO_AXES = BASE + """  grain_duration:
    path: grain.duration
    baseline: 5
    values: [2, 8]
"""


def test_ordering_min_two_axes():
    text = TWO_AXES + "sweep:\n  orderings:\n    - [density]\n"
    assert "ordering-min-axes" in codes(text)


def test_ordering_two_axes_ok():
    text = TWO_AXES + "sweep:\n  orderings:\n    - [density, grain_duration]\n"
    assert "ordering-min-axes" not in codes(text)


def test_orders_empty_with_orderings_redundant():
    text = (TWO_AXES
            + "sweep:\n  orders: []\n  orderings:\n"
            + "    - [density, grain_duration]\n")
    assert "orders-redundant" in codes(text)


def test_orders_fully_deduped_by_orderings():
    # orders: [2] genera solo (density, grain_duration), gia' negli orderings
    # per sequenza esatta -> ridondante.
    text = (TWO_AXES
            + "sweep:\n  orders: [2]\n  orderings:\n"
            + "    - [density, grain_duration]\n")
    assert "orders-redundant" in codes(text)


def test_orders_not_redundant_if_adds_combos():
    # orders: [1] aggiunge (density,) e (grain_duration,): non ridondante.
    text = (TWO_AXES
            + "sweep:\n  orders: [1]\n  orderings:\n"
            + "    - [density, grain_duration]\n")
    assert "orders-redundant" not in codes(text)


def test_orders_dedup_is_by_exact_sequence():
    # L'ordering e' la permutazione inversa della combinazione automatica:
    # per sequenza esatta NON e' un duplicato, quindi orders: [2] resta valido.
    text = (TWO_AXES
            + "sweep:\n  orders: [2]\n  orderings:\n"
            + "    - [grain_duration, density]\n")
    assert "orders-redundant" not in codes(text)


def test_orders_empty_without_orderings_valid():
    text = TWO_AXES + "sweep:\n  orders: []\n"
    assert "orders-redundant" not in codes(text)


def test_sweep_counts_default_conditioned_by_orderings():
    doc = yamlpos.parse(
        TWO_AXES + "sweep:\n  orderings:\n    - [density, grain_duration]\n")
    m = model.build(doc)
    assert m.sweep_counts() is None
    doc = yamlpos.parse(TWO_AXES + "sweep:\n  plateau: 5\n")
    m = model.build(doc)
    assert m.sweep_counts() == {1: 2, 2: 1}


def test_ramp_step_positive():
    text = BASE.replace("values: [10, 30]",
                        "ramp: {start: 1, stop: 5, step: 0}")
    assert "ramp-step" in codes(text)


def test_unknown_key_suggestion():
    text = BASE.replace("    values: [10, 30]\n",
                        "    valuse: [10, 30]\n")
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "unknown-key")
    assert "values" in d.message


def test_pitch_multiple_units():
    text = BASE + "  pitch2:\n    path: pitch.semitones\n    baseline: 0\n    values: [0]\n"
    text = text.replace("base:\n", "base:\n  pitch:\n    semitones: 0\n    ratio: 1\n")
    assert "pitch-units" in codes(text)


def test_unknown_window():
    text = BASE.replace("base:\n", "base:\n  grain:\n    envelope: hannning\n")
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "unknown-window")
    assert "hanning" in d.message


def test_grain_reverse_boolean_rejected():
    text = BASE.replace("base:\n", "base:\n  grain:\n    reverse: true\n")
    assert "grain-reverse" in codes(text)


def test_engine_envelope_bounds():
    text = BASE.replace("base:\n", "base:\n  volume: [[0, -6], [20, 40]]\n")
    assert "out-of-bounds" in codes(text)


def test_volume_positive_range_up_to_24_is_legal():
    # granstudies alza il tetto di volume a VOLUME_MAX_DB (24 dB): +18 e' legale
    text = BASE.replace("base:\n", "base:\n  volume: 18\n")
    assert "out-of-bounds" not in codes(text)


def test_volume_above_max_still_flagged():
    text = BASE.replace("base:\n", "base:\n  volume: 30\n")
    assert "out-of-bounds" in codes(text)


def test_grain_duration_samples_scalar_not_flagged():
    # 512 campioni ~ 10.7 ms: letti come secondi sarebbero > 10 (falso positivo)
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_unit: samples\n")
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_seconds_still_flagged():
    text = BASE.replace("base:\n", "base:\n  grain:\n    duration: 512\n")
    assert "out-of-bounds" in codes(text)


def test_grain_duration_samples_real_violation_flagged():
    # 500000 campioni a 48 kHz ~ 10.4 s: fuori bounds anche dopo la conversione
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 500000\n    duration_unit: samples\n")
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "out-of-bounds")
    assert "campioni" in d.message


def test_grain_duration_samples_below_the_floor_flagged():
    # il floor in spazio-campioni e' 1 campione, quello dell'engine (gl-ls
    # #47): mezzo campione ci sta sotto
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 0.5\n    duration_unit: samples\n")
    assert "out-of-bounds" in codes(text)


def test_grain_duration_samples_envelope_not_flagged():
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: [[0, 64], [6, 4096]]\n"
        "    duration_unit: samples\n")
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_range_samples_not_flagged():
    # l'engine scala anche duration_range con duration_unit: samples
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_range: 128\n"
        "    duration_unit: samples\n")
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_samples_without_duration_flagged():
    text = BASE.replace("base:\n",
                        "base:\n  grain:\n    duration_unit: samples\n")
    assert "grain-unit-duration" in codes(text)


def test_grain_duration_samples_governed_by_axis_not_flagged():
    # 'duration' non e' letterale in base.grain, ma un asse punta a
    # grain.duration (issue): il runtime la inietta ad ogni breakpoint,
    # 'duration' esplicita in base non serve.
    text = (BASE.replace("base:\n", "base:\n  grain:\n    duration_unit: samples\n")
            + "  grain.duration:\n    baseline: 512\n    values: [256, 1024]\n")
    assert "grain-unit-duration" not in codes(text)


# --- grain.duration_unit: milliseconds (PGE v5.2.0, gl-ls #35) --------------


def test_grain_duration_milliseconds_scalar_not_flagged():
    # 650 ms = 0.65 s: letti come secondi sarebbero > 10 (falso positivo)
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 650\n    duration_unit: milliseconds\n")
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_milliseconds_real_violation_flagged():
    # 20000 ms = 20 s: fuori bounds anche dopo la conversione
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 20000\n    duration_unit: milliseconds\n")
    d = next(d for d in diags_of(text) if d.code == "out-of-bounds")
    assert "ms" in d.message and "48000 Hz" not in d.message


def test_grain_duration_range_milliseconds_not_flagged():
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 175\n    duration_range: 125\n"
        "    duration_unit: milliseconds\n")
    assert "out-of-bounds" not in codes(text)


def test_axis_baseline_milliseconds_not_flagged():
    # la scala 50-300 ms: il baseline al centro e' valido, non 175 s
    text = (BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 175\n    duration_unit: milliseconds\n")
        + "  grain.duration: {baseline: 175}\n")
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_milliseconds_without_duration_flagged():
    text = BASE.replace(
        "base:\n", "base:\n  grain:\n    duration_unit: milliseconds\n")
    d = next(d for d in diags_of(text) if d.code == "grain-unit-duration")
    assert "milliseconds" in d.message


def test_grain_duration_unit_seconds_explicit_not_flagged():
    # 'seconds' e' il default: non chiede una duration esplicita
    text = BASE.replace(
        "base:\n", "base:\n  grain:\n    duration_unit: seconds\n")
    assert "grain-unit-duration" not in codes(text)


def test_axis_grain_duration_baseline_required_with_unit():
    # senza baseline il default engine (0.05 s) finirebbe a valle come 0.05 ms
    text = (BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 175\n    duration_unit: milliseconds\n")
        + "  grain.duration: {values: [100, 300]}\n")
    d = next(d for d in diags_of(text) if d.code == "baseline-required")
    assert "milliseconds" in d.message and "grain.duration" in d.message


def test_axis_grain_duration_baseline_not_required_in_seconds():
    # senza duration_unit il default engine c'e' e vale: nessun obbligo
    text = BASE + "  grain.duration: {values: [0.01, 0.03]}\n"
    assert "baseline-required" not in codes(text)


def test_bad_duration_unit_flagged_with_suggestion():
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 175\n    duration_unit: millisecond\n")
    d = next(d for d in diags_of(text) if d.code == "bad-duration-unit")
    assert "milliseconds" in d.message


def test_bad_duration_unit_values_read_as_seconds():
    # unita' ignota = fattore ignoto: 175 resta 175 s, fuori bounds
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 175\n    duration_unit: ms\n")
    assert "out-of-bounds" in codes(text)


def test_axis_grain_duration_baseline_required_with_samples():
    text = (BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_unit: samples\n")
        + "  grain.duration: {values: [256, 1024]}\n")
    assert "baseline-required" in codes(text)


def test_grain_duration_samples_axis_values_not_flagged():
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_unit: samples\n")
    text += """  grain_duration:
    path: grain.duration
    baseline: 512
    values: [128, 2048]
"""
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_axis_values_seconds_still_flagged():
    text = BASE + """  grain_duration:
    path: grain.duration
    baseline: 0.05
    values: [11, 50]
"""
    assert "out-of-bounds" in codes(text)


def test_grain_duration_samples_stream_override_not_flagged():
    text = BASE + """streams:
  a:
    base:
      grain:
        duration: 512
        duration_unit: samples
"""
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_samples_inherited_by_stream():
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_unit: samples\n")
    text += """streams:
  a:
    base:
      grain:
        duration: 1024
"""
    assert "out-of-bounds" not in codes(text)


def test_grain_duration_stream_seconds_override_still_flagged():
    # lo stream torna esplicitamente ai secondi: 512 e' di nuovo fuori bounds
    text = BASE.replace(
        "base:\n",
        "base:\n  grain:\n    duration: 512\n    duration_unit: samples\n")
    text += """streams:
  a:
    base:
      grain:
        duration: 512
        duration_unit: seconds
"""
    assert "out-of-bounds" in codes(text)


def test_density_fill_factor_exclusive():
    text = BASE.replace("base:\n", "base:\n  density: 20\n  fill_factor: 2\n")
    assert "density-fill" in codes(text)


def test_spread_count_mismatch():
    text = BASE + """streams:
  fan:
    spread:
      n: 4
      over:
        base.onset:
          values: [0, 1, 2]
"""
    assert "spread-count" in codes(text)


def test_spread_no_n_source():
    text = BASE + """streams:
  fan:
    spread:
      over:
        base.onset:
          ramp: {start: 0, step: 2}
"""
    assert "spread-no-n" in codes(text)


def test_spread_unknown_axis_in_over():
    text = BASE + """streams:
  fan:
    spread:
      n: 2
      over:
        axes.densty.baseline:
          values: [1, 2]
"""
    assert "unknown-axis" in codes(text)


def test_expr_unknown_name():
    text = BASE.replace(
        "values: [10, 30]",
        'n: 4\n    base:\n      expr: "env * 50"\n      let:\n        env2: [[0, 1], [1, 2]]',
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "env" in d.message for d in ds)


def test_expr_env_times_env():
    text = BASE.replace(
        "values: [10, 30]",
        'n: 4\n    base:\n      expr: "a * b"\n      let:\n        a: [[0, 1], [1, 2]]\n        b: [[0, 1], [1, 2]]',
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "due Env" in d.message for d in ds)


def test_expr_valid_is_clean():
    text = BASE.replace(
        "values: [10, 30]",
        'n: 4\n    base:\n      expr: "env * 50"\n      let:\n        env: [[0, 1], [1, 2]]',
    )
    assert not any(d.code == "expr" for d in diags_of(text))


def test_duplicate_key_error_with_first_line_reference():
    from lsprotocol import types
    text = BASE + "seed: 1\nseed: 2\n"
    dups = [d for d in diags_of(text) if d.code == "duplicate-key"]
    assert len(dups) == 1
    d = dups[0]
    # e' un errore (non piu' un warning): YAML scarta silenziosamente le
    # occorrenze precedenti, quindi il file mente
    assert d.severity == types.DiagnosticSeverity.Error
    # rimanda alla riga della prima occorrenza (1-based); 'seed: 1' e' la
    # penultima riga di un testo che finisce con newline
    first_line_1based = text.rstrip("\n").count("\n")  # riga di 'seed: 1' (1-based)
    assert f"riga {first_line_1based}" in d.message
    # la diagnostica e' ancorata alla seconda occorrenza
    assert d.range.start.line == first_line_1based


# --- gain_compensation: nuovo blocco top-level (issue #19) ----------------

GC_BASE = BASE + "stack: {}\n"


def test_gain_compensation_valid_no_diag():
    text = GC_BASE + "gain_compensation:\n  alpha: 0.7\n  max_shift: 12\n"
    assert not any(str(c).startswith("gain-compensation") for c in codes(text))


def test_gain_compensation_alpha_out_of_range():
    text = GC_BASE + "gain_compensation:\n  alpha: 1.5\n"
    assert "gain-compensation-alpha" in codes(text)


def test_gain_compensation_alpha_negative():
    text = GC_BASE + "gain_compensation:\n  alpha: -0.1\n"
    assert "gain-compensation-alpha" in codes(text)


def test_gain_compensation_max_shift_non_positive():
    text = GC_BASE + "gain_compensation:\n  max_shift: 0\n"
    assert "gain-compensation-max-shift" in codes(text)


def test_gain_compensation_not_a_dict():
    text = GC_BASE + "gain_compensation: 0.7\n"
    assert "gain-compensation-type" in codes(text)


def test_gain_compensation_typo_key_flagged():
    # contesto chiuso: un refuso 'alfa' e' unknown-key con suggerimento
    text = GC_BASE + "gain_compensation:\n  alfa: 0.7\n"
    ds = diags_of(text)
    typo = [d for d in ds if d.code == "unknown-key" and "alfa" in d.message]
    assert typo
    assert "alpha" in typo[0].message
    assert typo[0].data == {"fix": {"kind": "rename", "new": "alpha"}}


def test_gain_compensation_inert_without_multistream():
    from lsprotocol import types
    # senza stack:, versions: ne' percorso: il blocco e' inerte -> hint
    text = BASE + "gain_compensation:\n  alpha: 0.7\n"
    ds = diags_of(text)
    inert = [d for d in ds if d.code == "gain-compensation-inert"]
    assert inert
    assert inert[0].severity == types.DiagnosticSeverity.Hint


def test_gain_compensation_not_inert_with_versions():
    text = (BASE + "versions:\n  d: {values: [1, 2]}\n"
            "gain_compensation:\n  alpha: 0.7\n")
    assert "gain-compensation-inert" not in codes(text)


def test_gain_compensation_not_inert_with_stack():
    text = GC_BASE + "gain_compensation:\n  alpha: 0.7\n"
    assert "gain-compensation-inert" not in codes(text)


def test_gain_compensation_not_inert_with_percorso():
    # granstudies#36: la compensazione e' attiva anche sul quarto processo, ed
    # e' li' che serve di piu' (il percorso mette molti stack nel tempo)
    text = (BASE + "percorso:\n  k: 3\n"
            "gain_compensation:\n  alpha: 0.7\n")
    assert "gain-compensation-inert" not in codes(text)


def test_gain_compensation_inert_message_names_percorso():
    text = BASE + "gain_compensation:\n  alpha: 0.7\n"
    inert = [d for d in diags_of(text) if d.code == "gain-compensation-inert"]
    assert inert and "percorso" in inert[0].message


# --- percorso: blocco top-level riconosciuto (issue #19, nota a margine) --

def test_percorso_not_flagged_unknown_key():
    text = BASE + "percorso:\n  foo: 1\n  bar:\n    baz: 2\n"
    ds = diags_of(text)
    # ne' 'percorso' ne' i suoi figli producono unknown-key
    assert not any(d.code == "unknown-key" for d in ds)


# --- slot strutturali: baseline / values[i] vogliono numeri (issue #23) ---
#
# Specchio di study_spec.py in granstudies (issue #37): un nodo-expr, una
# stringa o una lista in questi due slot e' SpecError al parse. Prima gl-ls
# li lasciava passare muti, perche' _check_bounds_value esce sul non-numero.

def _axes(baseline="20", values="[10, 30]"):
    return (BASE.replace("    baseline: 20\n", f"    baseline: {baseline}\n")
                .replace("    values: [10, 30]\n", f"    values: {values}\n"))


def test_baseline_expr_node_flagged():
    ds = [d for d in diags_of(_axes(baseline='{expr: "10"}'))
          if d.code == "structural-slot"]
    assert len(ds) == 1
    assert "nodo-expr" in ds[0].message and "baseline" in ds[0].message


def test_values_expr_node_flagged_on_the_element():
    ds = [d for d in diags_of(_axes(values='[1, {expr: "2"}, 3]'))
          if d.code == "structural-slot"]
    assert len(ds) == 1
    assert "values[1]" in ds[0].message
    # ancorata all'elemento, non all'intera lista
    assert ds[0].range.start.character > 0


def test_baseline_string_flagged():
    ds = [d for d in diags_of(_axes(baseline="dieci"))
          if d.code == "structural-slot"]
    assert len(ds) == 1
    assert "non-numero" in ds[0].message


def test_values_nested_list_flagged():
    ds = [d for d in diags_of(_axes(values="[1, [2], 3]"))
          if d.code == "structural-slot"]
    assert len(ds) == 1
    assert "non-numero" in ds[0].message


def test_baseline_bool_flagged():
    # come nel runtime, un bool non e' un numero
    ds = [d for d in diags_of(_axes(baseline="true"))
          if d.code == "structural-slot"]
    assert len(ds) == 1


def test_numeric_baseline_and_values_clean():
    assert "structural-slot" not in codes(_axes(baseline="-2.5", values="[1, 2.5]"))


def test_band_env_expr_still_allowed():
    # la distinzione che conta: base/range di una banda SONO Env, un expr li'
    # e' legittimo e non deve finire nella nuova diagnostica
    text = BASE.replace("    values: [10, 30]\n",
                        '    base: {expr: "5 * 2"}\n    range: 4\n    n: 3\n')
    assert "structural-slot" not in codes(text)


def test_structural_slot_suppresses_duplicate_expr_diag():
    # una expr rotta in baseline da' un solo messaggio: quello che conta e'
    # che un nodo-expr li' non e' ammesso, non che il nome sia ignoto
    ds = diags_of(_axes(baseline='{expr: "nome_ignoto * 2"}'))
    assert [d.code for d in ds] == ["structural-slot"]


def test_syntax_error_single_diag():
    ds = diags_of("axes:\n  density\n    path: x\n")
    assert len(ds) == 1
    assert ds[0].code == "yaml-syntax"


def test_band_time_out_of_range():
    text = BASE.replace("values: [10, 30]",
                        "n: 4\n    base: [[0, 5], [2, 10]]")
    assert "band-time" in codes(text)


def test_curve_with_step_rejected():
    text = BASE.replace(
        "values: [10, 30]",
        "n: 4\n    base: {type: step, points: [[0, 5], [1, 10]], curve: 2}",
    )
    assert "curve-step" in codes(text)


def test_loop_end_before_start():
    text = BASE.replace(
        "base:\n",
        "base:\n  pointer:\n    loop_start: 3\n    loop_end: 1\n",
    )
    assert "loop-order" in codes(text)


def test_expr_node_in_static_base_param_is_clean():
    # expr/let valgono anche nei parametri statici dello stream (base.*)
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "v - 1"\n    let: {v: -19}\n',
    )
    assert not any(d.code == "unknown-key" for d in diags_of(text))


def test_stream_level_seed_in_base_is_known():
    text = BASE.replace("base:\n", "base:\n  seed: 256\n")
    assert "unknown-key" not in codes(text)


def test_stream_level_rng_group_in_base_is_known():
    # rng_group (PGE #169): identita' RNG condivisa fra stream; passa
    # all'engine verbatim via base, ereditata dai cugini dello spread.
    text = BASE.replace("base:\n", "base:\n  rng_group: cugini\n")
    assert "unknown-key" not in codes(text)


def test_rng_group_scalar_is_clean():
    # un numero e' un'identita' legittima (gruppi numerati)
    text = BASE.replace("base:\n", "base:\n  rng_group: 3\n")
    assert "rng-group-type" not in codes(text)


def test_rng_group_list_is_flagged():
    # rng_group non e' un parametro sintetizzabile: una lista finirebbe
    # all'engine come identita' "['a', 'b']", silenziosamente.
    text = BASE.replace("base:\n", "base:\n  rng_group: [a, b]\n")
    assert "rng-group-type" in codes(text)


def test_rng_group_generator_dict_is_flagged():
    # tentativo di trattarlo come un Env/generatore di studio
    text = BASE.replace("base:\n", "base:\n  rng_group: {values: [a, b]}\n")
    assert "rng-group-type" in codes(text)


def test_rng_group_expr_node_is_clean():
    # un nodo-expr E' un dict, ma _resolve_expr_nodes lo risolve prima che
    # l'engine veda il valore: e' l'idioma naturale dello studio.
    text = BASE.replace("base:\n", 'base:\n  rng_group: {expr: "7"}\n')
    assert "rng-group-type" not in codes(text)


def test_rng_group_expr_node_with_let_is_clean():
    text = BASE.replace(
        "base:\n", 'base:\n  rng_group: {let: {g: 4}, expr: "g*2"}\n')
    assert "rng-group-type" not in codes(text)


def test_expr_in_spread_uses_containing_stream_n():
    # due entry-spread: l'expr vive nella seconda (n=5); 1/(n-5) deve dare
    # divisione per zero con n=5, non passare pulito con la n=3 della prima.
    text = BASE + """streams:
  primo:
    spread:
      n: 3
      over:
        base.onset:
          ramp: {start: 0, step: 2}
  secondo:
    spread:
      n: 5
      over:
        base.onset:
          expr: "1/(n-5)"
"""
    assert "expr" in codes(text)


def test_expr_outside_spread_not_marked_as_spread():
    # uno stream chiamato 'spread' non deve attivare lo scope i/n riservato
    text = BASE + """streams:
  spread:
    base:
      volume:
        expr: "i * 2"
"""
    # fuori da un vero blocco spread, 'i' e' un nome ignoto -> errore expr
    assert "expr" in codes(text)


def test_unknown_pitch_like_path_warns():
    text = BASE.replace("    baseline: 20\n",
                        "    path: pitchfoo\n    baseline: 20\n")
    assert "unknown-path" in codes(text)


# ---------------------------------------------------------------------------
# spread.over: chiavi puntate (issue #3)


def _spread(over_block, n_line=""):
    body = n_line + "      over:\n" + over_block
    return BASE + "streams:\n  fan:\n    spread:\n" + body


def test_spread_dotted_values_clean():
    text = _spread("        base.pointer.start.values: [0.1, 0.25, 0.4]\n")
    assert diags_of(text) == []


def test_spread_dotted_values_owns_count():
    text = _spread("        base.onset.values: [0, 1, 2]\n", "      n: 4\n")
    assert "spread-count" in codes(text)


def test_spread_dotted_values_no_false_no_n():
    # prima del supporto: 'spread-no-n' anche se la forma puntata possiede n
    text = _spread("        base.onset.values: [0, 1, 2]\n")
    assert "spread-no-n" not in codes(text)


def test_spread_dotted_band_three_lines_clean():
    text = _spread(
        "        base.onset.base: 2\n"
        "        base.onset.range: 3\n"
        "        base.onset.seed: 42\n",
        "      n: 5\n",
    )
    assert diags_of(text) == []


def test_spread_dotted_band_n_owns_count():
    text = _spread(
        "        base.onset.base: 2\n"
        "        base.onset.n: 5\n",
    )
    assert "spread-no-n" not in codes(text)
    conflict = _spread(
        "        base.onset.base: 2\n"
        "        base.onset.n: 5\n",
        "      n: 4\n",
    )
    assert "spread-count" in codes(conflict)


def test_spread_dotted_conflict_two_generators():
    text = _spread(
        "        base.onset.values: [1, 2]\n"
        '        base.onset.expr: "i"\n',
    )
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "spread-strategy")
    assert "base.onset.values" in d.message
    assert "base.onset.expr" in d.message


def test_spread_bare_scalar_needs_strategy():
    text = _spread("        base.onset: 5\n", "      n: 2\n")
    assert "spread-strategy" in codes(text)


def test_spread_bare_list_needs_strategy():
    # prima passava in silenzio (e il conteggio veniva dalla lista nuda)
    text = _spread("        base.onset: [0, 1, 2]\n")
    assert "spread-strategy" in codes(text)


def test_spread_dotted_unknown_axis():
    text = _spread("        axes.densty.baseline.values: [1, 2]\n")
    assert "unknown-axis" in codes(text)


def test_spread_dotted_bad_head_warns_on_effective_path():
    text = _spread("        pointer.start.values: [1, 2]\n")
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "over-path")
    assert "'pointer.start'" in d.message


def test_spread_dotted_bad_head_suggests_close_match():
    text = _spread("        exes.grain.duration.base.values: [1, 2]\n")
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "over-path")
    assert "axes.grain.duration.base" in d.message


def test_spread_dotted_ramp_non_dict_is_error():
    text = _spread("        base.onset.ramp: [1, 2]\n", "      n: 2\n")
    assert "ramp-type" in codes(text)


def test_spread_dotted_negative_range_span_on_range_line():
    text = _spread(
        "        base.onset.base: 2\n"
        "        base.onset.range: -3\n",
        "      n: 2\n",
    )
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "negative-range")
    lines = text.splitlines()
    row = next(i for i, l in enumerate(lines) if "base.onset.range" in l)
    assert d.range.start.line == row


def test_spread_dotted_expr_evaluated():
    text = _spread('        base.onset.expr: "1/(n-5)"\n', "      n: 5\n")
    assert "expr" in codes(text)


def test_spread_dotted_expr_valid_clean():
    text = _spread('        base.onset.expr: "i * 2"\n', "      n: 3\n")
    assert diags_of(text) == []


def test_spread_dotted_expr_functions_clean():
    text = _spread('        base.onset.expr: "floor(i / 2)"\n', "      n: 4\n")
    assert diags_of(text) == []


def test_spread_mixed_dotted_expr_nested_let_clean():
    text = _spread(
        '        base.onset.expr: "v * i"\n'
        "        base.onset:\n"
        "          let: {v: 2}\n",
        "      n: 3\n",
    )
    assert diags_of(text) == []


def test_spread_dotted_expr_reserved_names():
    text = _spread(
        '        base.onset.expr: "i"\n'
        "        base.onset:\n"
        "          let: {i: 1}\n",
        "      n: 3\n",
    )
    assert "expr-reserved" in codes(text)


def test_spread_nested_expr_band_let_clean():
    # parita' col runtime: la banda-let (variabile random per-stream) e'
    # ammessa nella strategy expr dello spread
    text = _spread(
        "        base.onset:\n"
        '          expr: "v * i"\n'
        "          let:\n"
        "            v: {base: 1, range: 2}\n",
        "      n: 3\n",
    )
    assert diags_of(text) == []


def test_spread_band_let_wrong_marker():
    text = _spread(
        "        base.onset:\n"
        '          expr: "v * i"\n'
        "          let:\n"
        "            v: {values: [1, 2]}\n",
        "      n: 2\n",
    )
    assert "expr-let-band" in codes(text)


def test_spread_band_let_with_n_rejected():
    text = _spread(
        "        base.onset:\n"
        '          expr: "v * i"\n'
        "          let:\n"
        "            v: {base: 1, n: 4}\n",
        "      n: 4\n",
    )
    assert "expr-let-band" in codes(text)


def test_spread_n_expr_node_not_bad_n():
    # percorso-v1: spread.n puo' essere un nodo-expr
    text = _spread(
        "        base.onset:\n"
        "          ramp: {start: 0, step: 2}\n",
        '      n: {expr: "k * 2", let: {k: 2}}\n',
    )
    assert "bad-n" not in codes(text)
    assert diags_of(text) == []


def test_spread_n_expr_counts_against_owned():
    text = _spread(
        "        base.onset.values: [0, 1, 2]\n",
        '      n: {expr: "k * 2", let: {k: 2}}\n',
    )
    assert "spread-count" in codes(text)


def test_spread_n_expr_non_integer_result():
    text = _spread(
        "        base.onset:\n"
        "          ramp: {start: 0, step: 2}\n",
        '      n: {expr: "0.5"}\n',
    )
    assert "bad-n" in codes(text)


def test_spread_n_expr_in_n_scope_is_unknown():
    # in spread.n il runtime non fornisce i/n: un nome fuori dal let e' ignoto
    text = _spread(
        "        base.onset:\n"
        "          ramp: {start: 0, step: 2}\n",
        '      n: {expr: "i + 1"}\n',
    )
    assert "expr" in codes(text)


def test_pitch_dotted_path_is_known():
    text = BASE.replace("    baseline: 20\n",
                        "    path: pitch.semitones\n    baseline: 20\n")
    assert "unknown-path" not in codes(text)

# ---------------------------------------------------------------------------
# expr annidati dentro let (granulation-studies #28 / gl-ls #7)


def test_nested_expr_in_let_is_clean():
    # l'esempio della issue: 'shape' riferisce il fratello 'env'
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "shape - 21.2"\n    let:\n'
        "      env: [[0, 1], [0.1583, 1.5]]\n"
        '      shape: {expr: "min(env, 1.2)"}\n',
    )
    assert not any(d.code == "expr" for d in diags_of(text))


def test_nested_expr_not_rechecked_standalone():
    # il nodo annidato non va validato da solo: fuori dallo scope del
    # contenitore 'env' sarebbe un nome ignoto (falso positivo)
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "shape - 21.2"\n    let:\n'
        "      env: [[0, 1], [0.1583, 1.5]]\n"
        '      shape: {expr: "min(env, 1.2)"}\n',
    )
    assert diags_of(text) == []


def test_nested_expr_cycle_flagged():
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "a - 20"\n    let:\n'
        '      a: {expr: "b"}\n'
        '      b: {expr: "a"}\n',
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "ciclo" in d.message for d in ds)


def test_nested_expr_self_reference_from_shadowing_flagged():
    # un nome ridefinito nel let interno non vede il nome che ombreggia
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "v - 20"\n    let:\n'
        "      a: 1\n"
        '      v: {expr: "a", let: {a: {expr: "a + 1"}}}\n',
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "ciclo" in d.message for d in ds)


def test_nested_expr_syntactic_depth_flagged():
    inner = '{expr: "1"}'
    for _ in range(9):
        inner = '{expr: "v", let: {v: %s}}' % inner
    text = BASE.replace(
        "base:\n",
        "base:\n  volume:\n    expr: \"v - 20\"\n    let:\n      v: %s\n" % inner,
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "profondit" in d.message for d in ds)


def test_nested_expr_error_carries_let_context():
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "v - 20"\n    let:\n'
        '      v: {expr: "boh"}\n',
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "let.v" in d.message for d in ds)


def test_generator_in_let_still_flagged():
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "v - 20"\n    let:\n'
        "      v: {ramp: {start: 0, step: 1}}\n",
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "statiche" in d.message for d in ds)


def test_variable_named_let_is_container_not_skip_marker():
    # una variabile del let chiamata 'let': lo skip dei nodi annidati deve
    # riconoscere 'let' come chiave-contenitore (genitore = nodo-expr), non
    # come nome di variabile — il nodo annidato resta validato dal contenitore
    text = BASE.replace(
        "base:\n",
        'base:\n  volume:\n    expr: "let - 20"\n    let:\n'
        "      env: [[0, 1], [0.1583, 1.5]]\n"
        '      let: {expr: "min(env, 1.2)"}\n',
    )
    assert not any(d.code == "expr" for d in diags_of(text))


def test_spread_static_let_nested_expr_clean():
    # nella strategy expr dello spread il nodo annidato convive con la
    # banda-let e vede i nomi iniettati (i, n, pescaggi)
    text = _spread(
        "        base.onset:\n"
        '          expr: "v * i + k"\n'
        "          let:\n"
        "            v: {base: 1, range: 2}\n"
        '            k: {expr: "n * 2"}\n',
        "      n: 3\n",
    )
    assert diags_of(text) == []


def test_spread_static_let_nested_expr_error_on_expr():
    text = _spread(
        "        base.onset:\n"
        '          expr: "k * i"\n'
        "          let:\n"
        '            k: {expr: "boh"}\n',
        "      n: 3\n",
    )
    ds = diags_of(text)
    assert any(d.code == "expr" and "let.k" in d.message for d in ds)


# --- issue #9: chiavi puntate negli override di stream ----------------------


def test_dotted_override_key_valid_no_unknown_key():
    # la forma della issue: chiave puntata top-level accanto a un'entry-spread
    text = BASE + """streams:
  zona:
    axes.density.ramp.step: 1
    sweep: {}
    spread:
      over:
        base.pointer.start.values: [0.1, 0.25, 0.4]
"""
    assert diags_of(text) == []


def test_dotted_override_key_into_base_valid():
    text = BASE + """streams:
  v1:
    base.grain.duration: 0.02
"""
    assert "unknown-key" not in codes(text)


def test_dotted_override_key_bad_first_segment():
    text = BASE + """streams:
  v1:
    axs.density.values: [1, 2]
"""
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "unknown-key")
    assert "'axs'" in d.message and "stream_override" in d.message
    assert d.data["fix"]["new"] == "axes.density.values"


def test_dotted_override_key_bad_inner_segment():
    text = BASE + """streams:
  v1:
    axes.density.rampp.step: 1
"""
    ds = diags_of(text)
    d = next(d for d in ds if d.code == "unknown-key")
    assert "'rampp'" in d.message and "'axis'" in d.message
    assert d.data["fix"]["new"] == "axes.density.ramp.step"


def test_dotted_override_mixed_nested_form_clean():
    # chiave puntata che apre una mapping: i figli vivono nel contesto della
    # forma annidata (ramp), non in root
    text = BASE + """streams:
  v1:
    axes.density.ramp:
      step: 1
"""
    assert "unknown-key" not in codes(text)


def test_dotted_key_nested_inside_override_block_valid():
    # l'espansione runtime e' ricorsiva: vale anche dentro i blocchi annidati
    text = BASE + """streams:
  v1:
    base:
      grain.duration: 0.02
"""
    assert "unknown-key" not in codes(text)


def test_dotted_key_at_document_root_still_flagged():
    # fuori dagli override il runtime non espande: la chiave resta letterale
    text = BASE + "base.grain.duration: 0.02\n"
    assert "unknown-key" in codes(text)


def test_dotted_over_key_inside_spread_block_valid():
    # granstudies ``_expand_spread_dotted`` (issue #15): la dotted ``over.<path>``
    # al primo livello di spread equivale alla forma annidata ``over: {...}``
    text = BASE + """streams:
  v1:
    spread:
      n: 2
      over.axes.density: {values: [1, 2]}
"""
    assert "unknown-key" not in codes(text)


def test_other_dotted_key_inside_spread_block_still_flagged():
    # l'espansione dotted dentro spread vale solo per ``over.``: il resto del
    # blocco e' consumato prima dell'espansione runtime e resta letterale
    text = BASE + """streams:
  v1:
    spread:
      n: 2
      sweep.orders: [1]
      over.axes.density: {values: [1, 2]}
"""
    assert "unknown-key" in codes(text)


# ---------------------------------------------------------------------------
# dot-notation delle chiavi asse (granulation-studies #32 / gl-ls #12)

DOTTED = BASE.replace(
    "    values: [10, 30]\n",
    "    values: [10, 30]\n  grain.duration:\n    values: [0.01, 0.05]\n")


def test_dotted_axis_in_orderings_and_stack():
    text = DOTTED + (
        "sweep:\n  orderings:\n    - [density, grain.duration]\n"
        "stack:\n  grain.duration:\n    base: 5\n")
    # la camminata enumera contro la Y a values: n-ownership atteso, ma
    # niente unknown-axis sui nomi dotted
    assert "unknown-axis" not in codes(text)


def test_dotted_axis_bounds_from_key():
    text = DOTTED.replace("values: [0.01, 0.05]", "values: [0.01, 30]")
    assert "out-of-bounds" in codes(text)


def test_override_full_dotted_crosses_declared_dotted_axis():
    # forma tutta-puntata valida: boundary sul nome d'asse dichiarato
    text = DOTTED + "streams:\n  s:\n    axes.grain.duration.values: [0.02]\n"
    assert "unknown-key" not in codes(text)


def test_override_full_dotted_introduces_engine_axis():
    # asse dotted non dichiarato ma noto al registro engine: boundary valido
    text = BASE + "streams:\n  s:\n    axes.grain.duration.values: [0.02]\n"
    assert "unknown-key" not in codes(text)


def test_override_ambiguous_axis_key():
    both = DOTTED.replace(
        "axes:\n",
        "axes:\n  grain:\n    path: density\n    baseline: 20\n"
        "    values: [10, 30]\n")
    text = both + "streams:\n  s:\n    axes.grain.duration.values: [0.02]\n"
    assert "ambiguous-axis" in codes(text)


def test_override_direct_child_dotted_ambiguity():
    both = DOTTED.replace(
        "axes:\n",
        "axes:\n  grain:\n    path: density\n    baseline: 20\n"
        "    values: [10, 30]\n")
    text = both + ("streams:\n  s:\n    axes:\n"
                   "      grain.duration.values: [0.02]\n")
    assert "ambiguous-axis" in codes(text)


def test_over_path_resolves_dotted_axis():
    text = DOTTED + """streams:
  fan:
    spread:
      over:
        axes.grain.duration.baseline:
          values: [0.01, 0.02]
"""
    assert "unknown-axis" not in codes(text)


def test_over_path_dotted_axis_ambiguous():
    both = DOTTED.replace(
        "axes:\n",
        "axes:\n  grain:\n    path: density\n    baseline: 20\n"
        "    values: [10, 30]\n")
    text = both + """streams:
  fan:
    spread:
      over:
        axes.grain.duration.baseline:
          values: [0.01, 0.02]
"""
    assert "ambiguous-axis" in codes(text)


# --- versions: chunk (raggruppamento diagonale, issue #17) ---------------

VERSIONS = BASE + """versions:
  d: {ramp: {start: 20, stop: 3, step: 3}}
  g: {values: [4, 50]}
"""


def test_versions_chunk_valid_no_diagnostics():
    text = VERSIONS + "  chunk: 10\n"
    cs = codes(text)
    assert "versions-chunk" not in cs and "unknown-key" not in cs


def test_versions_without_chunk_unchanged():
    # senza chunk il blocco resta valido; le variabili non sono segnalate
    cs = codes(VERSIONS)
    assert "versions-chunk" not in cs and "unknown-key" not in cs


def test_versions_chunk_zero_flagged():
    text = VERSIONS + "  chunk: 0\n"
    assert "versions-chunk" in codes(text)


def test_versions_chunk_float_flagged():
    text = VERSIONS + "  chunk: 1.5\n"
    assert "versions-chunk" in codes(text)


def test_versions_chunk_bool_flagged():
    # bool e' sottoclasse di int: non deve passare per intero
    text = VERSIONS + "  chunk: true\n"
    assert "versions-chunk" in codes(text)


def test_versions_chunk_string_flagged():
    text = VERSIONS + "  chunk: dieci\n"
    assert "versions-chunk" in codes(text)


def test_versions_non_mapping_flagged():
    text = BASE + "versions: 5\n"
    assert "versions-type" in codes(text)


def test_versions_generator_variables_not_flagged():
    # onset/duration/chunk sono riservate; ogni altra chiave e' una variabile
    # generatore Y e non va segnalata come chiave sconosciuta
    text = (VERSIONS + "  onset: 0\n  duration: 6\n  chunk: 4\n"
            + "let: {d: 1, g: 2}\n"
            + "streams: {s: {base: {pan: {expr: 'd + g'}}}}\n")
    assert codes(text) == set()


# ---------------------------------------------------------------------------
# spread globale (issue #34): chiave root, non blocco libero


def test_global_spread_block_no_unknown_key():
    text = BASE + """spread:
  over:
    base.pointer.start:
      values: [0.1, 0.2, 0.3]
streams:
  v1:
    spread:
      over:
        base.pan:
          expr: "i * 27"
"""
    cs = codes(text)
    assert "unknown-key" not in cs
    assert "expr" not in cs


def test_global_spread_alone_partial_no_n_required():
    # da solo (senza entry che lo eredita) puo' essere parziale: nessun
    # errore "nessuna fonte per n" sul blocco globale
    text = BASE + """spread:
  over:
    base.volume:
      base: -12
      range: 6
"""
    assert "spread-no-n" not in codes(text)


def test_stream_spread_inherits_n_from_global():
    # cugini non possiede n in proprio: lo eredita dal blocco globale via
    # deep-merge (stessa semantica di sweep:)
    text = BASE + """spread:
  over:
    base.pointer.start:
      values: [0.1, 0.2, 0.3]
streams:
  cugini:
    spread:
      over:
        base.pan:
          expr: "i * 27"
"""
    assert "spread-no-n" not in codes(text)


# ---------------------------------------------------------------------------
# Manopole let: tre livelli, spread.let, versions Forma 1/2 (issue #21)


def _with_doc_let(let_block, extra=""):
    return BASE.replace("base:\n", let_block + "base:\n") + extra


def test_doc_let_referenced_is_clean():
    # una manopola di documento referenziata da una expr non e' segnalata
    text = _with_doc_let(
        "let:\n  gain: -6\n",
        "").replace(
        "base:\n  onset: 0\n",
        'base:\n  onset: 0\n  volume:\n    expr: "gain - 1"\n')
    assert not any(d.code.startswith("let-") for d in diags_of(text))


def test_doc_let_unreferenced_flagged():
    text = BASE + "let:\n  gain: -6\n"
    assert "let-unreferenced" in codes(text)


def test_doc_let_key_not_unknown():
    # prima di issue #21 'let' top-level era una chiave sconosciuta
    text = BASE.replace(
        "base:\n  onset: 0\n",
        'base:\n  onset: 0\n  volume:\n    expr: "gain - 1"\n') + "let:\n  gain: -6\n"
    assert "unknown-key" not in codes(text)


def test_doc_let_derived_knob_references_sibling_clean():
    # nodo-expr derivato che referenzia un'altra manopola dello stesso let:
    text = BASE.replace(
        "base:\n  onset: 0\n",
        'base:\n  onset: 0\n  volume:\n    expr: "shaped - 1"\n') + (
        "let:\n"
        "  env: [[0, 1], [1, 2]]\n"
        '  shaped: {expr: "env * 3"}\n')
    assert not any(d.code in ("expr", "let-unreferenced") for d in diags_of(text))


def test_doc_let_expr_env_times_env_flagged():
    # due manopole-envelope moltiplicate: Env⊙Env resta un errore
    text = BASE.replace(
        "base:\n  onset: 0\n",
        'base:\n  onset: 0\n  volume:\n    expr: "a * b"\n') + (
        "let:\n"
        "  a: [[0, 1], [1, 2]]\n"
        "  b: [[0, 1], [1, 2]]\n")
    assert any(d.code == "expr" and "due Env" in d.message for d in diags_of(text))


def _group_let(group_let, over='        base.onset:\n          expr: "i * k"\n'):
    return BASE + "streams:\n  s:\n" + group_let


def test_group_let_shadows_document_let():
    text = (BASE.replace(
        "base:\n  onset: 0\n",
        'base:\n  onset: 0\n  volume:\n    expr: "gain - 1"\n')
        + "let:\n  gain: -6\n"
        + "streams:\n  s:\n    let:\n      gain: {expr: \"gain + 1\"}\n")
    assert "let-shadow" in codes(text)


def test_group_let_sibling_names_ok():
    # due gruppi diversi con lo stesso nome sono leciti (fratelli)
    text = BASE + (
        "streams:\n"
        "  s1:\n"
        "    let:\n      k: 1\n"
        "    base:\n      volume:\n        expr: \"k - 1\"\n"
        "  s2:\n"
        "    let:\n      k: 2\n"
        "    base:\n      volume:\n        expr: \"k - 2\"\n")
    assert "let-shadow" not in codes(text)


def test_group_let_unreferenced_flagged():
    text = BASE + "streams:\n  s:\n    let:\n      k: 1\n"
    assert "let-unreferenced" in codes(text)


def test_spread_let_values_rejected():
    text = BASE + """streams:
  fan:
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * v"
      let:
        v: {values: [1, 2, 3]}
"""
    assert "spread-let-form" in codes(text)


def test_spread_let_ramp_rejected():
    text = BASE + """streams:
  fan:
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * v"
      let:
        v: {ramp: {start: 0, stop: 2, step: 1}}
"""
    assert "spread-let-form" in codes(text)


def test_spread_let_expr_clean():
    text = BASE + """streams:
  fan:
    base: {pan: {expr: "v * 10"}}
    spread:
      n: 3
      over:
        base.onset:
          expr: "i"
      let:
        v: {expr: "i * 0.1"}
"""
    assert diags_of(text) == []


def test_spread_let_band_clean():
    text = BASE + """streams:
  fan:
    base: {pan: {expr: "v * 10"}}
    spread:
      n: 3
      over:
        base.onset:
          expr: "i"
      let:
        v: {base: 1, range: 2}
"""
    assert diags_of(text) == []


def test_spread_let_key_not_unknown():
    # spread.let e' legittima (prima: 'chiave non ammessa, solo n/over')
    text = BASE + """streams:
  fan:
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * v"
      let:
        v: {expr: "i"}
"""
    assert "unknown-key" not in codes(text)


def test_spread_let_expr_error_propagated():
    text = BASE + """streams:
  fan:
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * v"
      let:
        v: {expr: "boh"}
"""
    assert "expr" in codes(text)


def test_spread_let_read_by_group_axis():
    # una manopola di voce e' iniettata per nome in tutte le expr dello stream:
    # un asse del gruppo che la legge non e' un 'nome ignoto'
    text = BASE + """streams:
  fan:
    let:
      respiro: {linear_env: {base: 20, range: 1}}
    axes:
      density:
        base:
          expr: "respiro + livello"
    spread:
      over:
        base.onset:
          values: [0, 1, 2]
      let:
        livello: {expr: "i * 0.8"}
"""
    assert diags_of(text) == []


def test_spread_let_from_global_block_read_by_group_axis():
    # il blocco spread globale e' il default della entry: anche le sue
    # manopole di voce sono in scope per le expr del gruppo
    text = BASE + """spread:
  let:
    livello: {expr: "i * 0.8"}
  over:
    base.onset:
      values: [0, 1, 2]
streams:
  fan:
    axes:
      density:
        base:
          expr: "livello + 1"
    spread: {}
"""
    assert diags_of(text) == []


def test_spread_let_not_in_scope_for_other_group():
    # le manopole di voce sono locali al gruppo: un fratello non le vede
    text = BASE + """streams:
  fan:
    spread:
      over:
        base.onset:
          values: [0, 1, 2]
      let:
        livello: {expr: "i * 0.8"}
  altro:
    axes:
      density:
        base:
          expr: "livello + 1"
"""
    assert "expr" in codes(text)


def test_spread_let_shadows_group_let():
    text = BASE + """streams:
  s:
    let:
      k: 1
    base:
      volume:
        expr: "k - 1"
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * k"
      let:
        k: {expr: "i"}
"""
    assert "let-shadow" in codes(text)


def test_spread_let_collides_with_versions_variable():
    text = BASE + """versions:
  d: {values: [1, 2]}
streams:
  fan:
    spread:
      n: 3
      over:
        base.onset:
          expr: "i * d"
      let:
        d: {expr: "i"}
"""
    assert "let-versions-collision" in codes(text)


# --- versions: assi ortogonali Forma 1 / Forma 2 -------------------------


def test_versions_form1_covariant_clean():
    text = BASE + """versions:
  grana:
    size: {values: [1, 2, 3]}
    dens: {ramp: {start: 1, stop: 10, step: 1}}
"""
    cs = codes(text)
    assert "versions-mixed-axis" not in cs and "unknown-key" not in cs


def test_versions_form2_states_clean():
    text = BASE + """versions:
  densita:
    d0: {onset: 0, respiro: 1}
    respiroso: {onset: 2, respiro: [[0, 1], [1, 2]]}
"""
    cs = codes(text)
    assert "versions-mixed-axis" not in cs and "unknown-key" not in cs


def test_versions_mixed_axis_flagged():
    text = BASE + """versions:
  misto:
    size: {values: [1, 2]}
    stato: {onset: 0}
"""
    assert "versions-mixed-axis" in codes(text)


def test_versions_single_knob_historical_unchanged():
    text = BASE + "versions:\n  d: {values: [1, 2]}\n"
    assert "versions-mixed-axis" not in codes(text)


def test_versions_reserved_keys_not_axes():
    # onset/duration/chunk non sono assi: non passano dal discriminatore
    text = BASE + "versions:\n  d: {values: [1, 2]}\n  onset: 0\n  duration: 6\n"
    assert "versions-mixed-axis" not in codes(text)


def test_seed_per_stream_is_reported_as_ignored():
    # PGE sovrascrive sempre il seed per-stream col top-level
    # (StreamConfig.from_yaml: kwargs['seed'] = seed): scriverlo in base
    # non ha effetto, ed e' il malinteso da cui nasce PGE #169.
    text = BASE.replace("base:\n", "base:\n  seed: 256\n")
    assert "seed-per-stream-ignored" in codes(text)


def test_seed_per_stream_is_a_warning_not_an_error():
    from lsprotocol import types
    text = BASE.replace("base:\n", "base:\n  seed: 256\n")
    d = next(d for d in diags_of(text) if d.code == "seed-per-stream-ignored")
    assert d.severity == types.DiagnosticSeverity.Warning


def test_top_level_seed_is_clean():
    # il seed globale dello studio e' quello vero: nessuna segnalazione
    text = "seed: 256\n" + BASE
    assert "seed-per-stream-ignored" not in codes(text)
