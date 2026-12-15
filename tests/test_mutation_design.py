# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Hand-checked values for doe.design, written to kill the mutants that
survived the DOE-032 mutation run (docs/validation.md).

Each expected number is worked out by hand in the test's comment: the
design efficiencies from X'X, the definitive screening design from its
conference matrix, the Taguchi arrays from pyDOE3's tables, the mixture
points from the lattice definition. The D-optimal tests check what the
coordinate exchange promises: no single swap of one row improves det(X'X).
"""

import itertools
from collections import Counter

import numpy as np
import pytest

from doe import design as d
from doe.conference import conference_matrix, smallest_order
from doe.design import (
    _add_center_point_replicates,
    _allowed_minimum,
    _can_sweep,
    _d_optimal,
    _d_optimal_augment,
    _decode_lhs_value,
    _definitive_screening,
    _fold_level,
    _latin_hypercube,
    _linear_sweep,
    _log_sweep,
    _mixture_simplex_centroid,
    _mixture_simplex_lattice,
    _plackett_burman,
    _star_factors,
    _taguchi,
    _taguchi_columns,
    augment_design,
    evaluate_design,
    generate_design,
    star_alpha,
)
from doe.models import DesignMatrix, DOEConfig, ExperimentRun, Factor
from doe.rsm import _build_design_matrix


def _cfg(factors, operation="full_factorial", **kw):
    return DOEConfig(factors=factors, fixed_factors={}, responses=[], block_count=1,
                     test_script="t.sh", operation=operation, processed_directory="",
                     out_directory="", **kw)


def _matrix(points, names):
    runs = [ExperimentRun(i, 1, dict(zip(names, (str(v) for v in p))))
            for i, p in enumerate(points, start=1)]
    return DesignMatrix(runs=runs, factor_names=list(names), operation="x")


def _cont(name, low="0", high="10", **kw):
    return Factor(name, [low, high], type="continuous", **kw)


def _values(runs, names):
    return [tuple(r.factor_values[n] for n in names) for r in runs]


def _det(runs, factors):
    X, _ = _build_design_matrix(runs, [f.name for f in factors], factors, model_type="linear")
    return float(np.linalg.det(X.T @ X))


# ---------------------------------------------------------------------------
# evaluate_design
# ---------------------------------------------------------------------------

class TestEvaluateDesign:
    def test_two_squared_factorial_is_100_percent_on_all_three(self):
        # X'X = 4 I (p = 3, n = 4): D = 64^(1/3) / 4 = 1, A = 3 / (4 * 3/4)
        # = 1, max leverage 3/4 so G = 3 / (4 * 3/4) = 1; all 100%.
        f = [_cont("A", "-1", "1"), _cont("B", "-1", "1")]
        m = _matrix([(-1, -1), (1, -1), (-1, 1), (1, 1)], "AB")
        assert evaluate_design(m, _cfg(f)) == pytest.approx(
            {"d_efficiency": 100.0, "a_efficiency": 100.0, "g_efficiency": 100.0})

    def test_a_replicated_corner_lowers_all_three(self):
        # The 2^2 plus a second (+, +): n = 5, p = 3, X'X = 4 I + J with J
        # all ones, det = 4^2 * (4 + 3) = 112; D = 112^(1/3) / 5 = 96.41%.
        # (4I + J)^-1 = (I - J/7) / 4 has trace (3 - 3/7) / 4 = 9/14, so
        # A = 3 / (5 * 9/14) = 93.33%. The leverage of (-, -) is
        # x'(4I+J)^-1 x with x = (1, -1, -1): (3 - 1/7) / 4 = 5/7, the
        # largest, so G = 3 / (5 * 5/7) = 84%.
        f = [_cont("A", "-1", "1"), _cont("B", "-1", "1")]
        m = _matrix([(-1, -1), (1, -1), (-1, 1), (1, 1), (1, 1)], "AB")
        assert evaluate_design(m, _cfg(f)) == pytest.approx({
            "d_efficiency": 112 ** (1 / 3) / 5 * 100,
            "a_efficiency": 3 / (5 * 9 / 14) * 100,
            "g_efficiency": 84.0,
        })

    def test_a_efficiency_does_not_grow_with_the_run_count(self):
        # The full 2^3 (n = 8, p = 4, X'X = 8 I) and its double (n = 16)
        # are both orthogonal: A = 4 / (8 * 4/8) = 100% for each. Before
        # DOE-032 A was p / trace, 8 and then 16.
        f = [_cont(n, "-1", "1") for n in "ABC"]
        corners = list(itertools.product((-1, 1), repeat=3))
        once = evaluate_design(_matrix(corners, "ABC"), _cfg(f))
        twice = evaluate_design(_matrix(corners * 2, "ABC"), _cfg(f))
        assert once["a_efficiency"] == pytest.approx(100.0)
        assert twice["a_efficiency"] == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# Definitive screening (conference matrices)
# ---------------------------------------------------------------------------

class TestDefinitiveScreening:
    # doe.conference's own tests check the conference matrices; these check
    # that the generator lays them out as C, -C and one centre run.
    def test_four_factors_by_hand(self):
        # The rows of C (order 4), then -C, then the centre; -1 / 0 / +1
        # decode to 0 / 5 / 10.
        f = [_cont(n) for n in "ABCD"]
        runs = _definitive_screening(_cfg(f, "definitive_screening"))
        dec = {-1: "0", 0: "5", 1: "10"}
        C = conference_matrix(4)
        expected = [tuple(dec[int(v)] for v in row) for row in np.vstack([C, -C, [[0] * 4]])]
        assert _values(runs, "ABCD") == expected

    def test_odd_k_drops_the_last_column(self):
        f = [_cont(n) for n in "ABC"]
        runs = _definitive_screening(_cfg(f, "definitive_screening"))
        dec = {-1: "0", 0: "5", 1: "10"}
        C = conference_matrix(4)[:, :3]
        expected = [tuple(dec[int(v)] for v in row) for row in np.vstack([C, -C, [[0] * 3]])]
        assert _values(runs, "ABC") == expected

    @pytest.mark.parametrize("k", range(2, 13))
    def test_main_effects_orthogonal_and_three_centres_each(self, k):
        f = [_cont(f"F{i}", "-1", "1") for i in range(k)]
        runs = _definitive_screening(_cfg(f, "definitive_screening"))
        M = np.array([[float(r.factor_values[x.name]) for x in f] for r in runs])
        assert len(runs) == 2 * smallest_order(k) + 1
        # Main effects orthogonal to each other, to every two-factor
        # interaction and to every square (the fold-over).
        assert np.array_equal(M.T @ M, np.diag(np.diag(M.T @ M)))
        for a, b in itertools.combinations_with_replacement(range(k), 2):
            assert np.all(M.T @ (M[:, a] * M[:, b]) == 0)
        # Each factor sits at its centre in its own two runs and the centre run.
        assert (M == 0).sum(axis=0).tolist() == [3] * k
        n = smallest_order(k)
        assert np.array_equal(M[n:2 * n], -M[:n])


# ---------------------------------------------------------------------------
# Taguchi
# ---------------------------------------------------------------------------

class TestTaguchi:
    def test_three_two_level_factors_take_l4(self):
        # L4(2^3) is [[0,0,0],[0,1,1],[1,0,1],[1,1,0]].
        f = [Factor(n, ["lo", "hi"]) for n in "ABC"]
        runs = _taguchi(_cfg(f, "taguchi"))
        assert _values(runs, "ABC") == [
            ("lo", "lo", "lo"), ("lo", "hi", "hi"), ("hi", "lo", "hi"), ("hi", "hi", "lo")]

    @pytest.mark.parametrize("spec,n_runs", [
        ([2] * 4, 8),        # L4 has 3 columns: L8
        ([3] * 3, 9),        # L9; an array of 2-level columns cannot hold them
        ([2] * 11, 12),
        ([4] * 6, 25),       # L16(4^5) has 5 columns; L18 has one column of 6,
                             # the rest 3: L25(5^6) with a dummy level
        ([2, 6], 18),        # L18: the 6-level factor in the 6-level column
        ([3] * 5, 16),       # L16(4^5) beats L18
    ])
    def test_smallest_array_with_a_column_per_factor(self, spec, n_runs):
        f = [Factor(f"F{i}", [str(v) for v in range(n)]) for i, n in enumerate(spec)]
        runs = _taguchi(_cfg(f, "taguchi"))
        assert len(runs) == n_runs
        # Every factor reaches every one of its levels.
        for x in f:
            assert {r.factor_values[x.name] for r in runs} == set(x.levels)

    def test_dummy_level_is_balanced_on_two_of_four(self):
        # A 2-level factor in a 4-level column: 0,1,2,3 -> a,b,a,b.
        f = [Factor("A", ["a", "b"])] + [Factor(n, list("wxyz")) for n in "BCDE"]
        runs = _taguchi(_cfg(f, "taguchi"))
        assert len(runs) == 16
        assert Counter(r.factor_values["A"] for r in runs) == {"a": 8, "b": 8}

    def test_columns_fewest_levels_first_and_leftmost_on_ties(self):
        assert _taguchi_columns([2, 2, 2], [2, 2]) == [0, 1]
        assert _taguchi_columns([6, 3, 3], [2, 6]) == [1, 0]
        assert _taguchi_columns([6, 3, 3], [4]) == [0]
        assert _taguchi_columns([3, 3], [2, 2, 2]) is None
        assert _taguchi_columns([3, 3], [4]) is None


# ---------------------------------------------------------------------------
# Plackett-Burman, Latin hypercube, Box-Behnken
# ---------------------------------------------------------------------------

class TestScreeningAndSpaceFilling:
    def test_plackett_burman_maps_minus_to_low_and_plus_to_high(self):
        # pyDOE3.pbdesign(3) = [[-,-,+],[+,-,-],[-,+,-],[+,+,+]].
        f = [Factor(n, ["lo", "hi"]) for n in "ABC"]
        runs = _plackett_burman(_cfg(f, "plackett_burman"))
        assert _values(runs, "ABC") == [
            ("lo", "lo", "hi"), ("hi", "lo", "lo"), ("lo", "hi", "lo"), ("hi", "hi", "hi")]

    def test_lhs_one_sample_is_one_run(self):
        # One sample has no distances to maximise: plain LHS, not a numpy
        # error from the maximin criterion (DOE-032).
        runs = _latin_hypercube(_cfg([_cont("A"), _cont("B")], "latin_hypercube",
                                     lhs_samples=1), seed=3)
        assert len(runs) == 1

    def test_lhs_asks_pydoe3_for_a_maximin_design(self, monkeypatch):
        import pyDOE3
        calls = []

        def fake_lhs(n, samples, **kw):
            calls.append((n, samples, kw))
            return np.full((samples, n), 0.5)

        monkeypatch.setattr(pyDOE3, "lhs", fake_lhs)
        runs = _latin_hypercube(_cfg([_cont("A"), _cont("B")], "latin_hypercube"), seed=3)
        # Default samples: max(10, 2 * 2) = 10.
        assert calls == [(2, 10, {"criterion": "maximin", "seed": 3})]
        assert _values(runs, "AB") == [("5", "5")] * 10

    def test_decode_lhs_value(self):
        # A continuous range: low + x (high - low); 2 + 0.25 * 8 = 4.
        assert _decode_lhs_value(0.25, _cont("A", "2", "10")) == "4"
        # A categorical pair of numbers is binned, not interpolated.
        cat = Factor("C", ["1", "3"], type="categorical")
        assert _decode_lhs_value(0.75, cat) == "3"
        assert _decode_lhs_value(0.25, cat) == "1"
        # x = 1 is the top bin (min(n, n - 1)), not an index past the end.
        assert _decode_lhs_value(1.0, Factor("O", ["a", "b", "c"], type="ordinal")) == "c"

    def test_can_sweep(self):
        assert _can_sweep(_cont("A")) is True
        assert _can_sweep(Factor("C", ["0", "10"], type="categorical")) is False
        assert _can_sweep(_cont("A", "a", "1")) is False
        assert _can_sweep(_cont("A", "1", "a")) is False

    def test_box_behnken_five_factors_has_three_centres(self):
        # 10 pairs x 4 edge points + 3 centre runs.
        f = [_cont(n, "-1", "1") for n in "ABCDE"]
        runs = d._box_behnken(_cfg(f, "box_behnken"))
        assert len(runs) == 43
        assert sum(all(v == "0" for v in r.factor_values.values()) for r in runs) == 3


# ---------------------------------------------------------------------------
# Centre-point replicates
# ---------------------------------------------------------------------------

class TestCentreReplicates:
    def test_centre_values_and_ids(self):
        f = [_cont("A", "0", "10"), Factor("C", ["a", "b"], type="categorical"),
             Factor("T", ["1", "2", "3"], type="ordinal")]
        runs = [ExperimentRun(i, 1 + (i > 2), {"A": "0", "C": "a", "T": "1"})
                for i in range(1, 5)]
        out = _add_center_point_replicates(runs, f, 2, 2)
        new = out[4:]
        assert [(r.run_id, r.block_id) for r in new] == [(5, 1), (6, 1), (7, 2), (8, 2)]
        # The middle of each numeric factor's whole range (T's 1..3 gives
        # 2, DOE-034 F13); a categorical factor keeps its first level.
        assert all(r.factor_values == {"A": "5", "C": "a", "T": "2"} for r in new)

    def test_ids_start_at_one_on_an_empty_design(self):
        out = _add_center_point_replicates([], [_cont("A")], 2, 1)
        assert [r.run_id for r in out] == [1, 2]

    def test_lhs_keeps_the_centre_run_ids(self):
        # A Latin hypercube is not re-randomised, so these ids are final.
        f = [_cont("A"), Factor("C", ["a", "b"], type="categorical")]
        cfg = _cfg(f, "latin_hypercube", lhs_samples=4, replicate_center=2)
        m = generate_design(cfg, seed=1)
        assert [r.run_id for r in m.runs] == [1, 2, 3, 4, 5, 6]
        assert [r.factor_values for r in m.runs[4:]] == [{"A": "5", "C": "a"}] * 2


# ---------------------------------------------------------------------------
# augment_design
# ---------------------------------------------------------------------------

class TestAugment:
    def _base(self):
        f = [_cont("A", "-1", "1"), _cont("B", "-1", "1"),
             Factor("T", ["x", "y", "z"], type="categorical")]
        m = _matrix([(-1, -1, "x"), (1, -1, "y"), (-1, 1, "z"), (1, 1, "x"), (0, 0, "y")], "ABT")
        m.metadata["seed"] = 5
        return m, _cfg(f)

    def test_default_is_a_fold_over(self):
        m, cfg = self._base()
        out = augment_design(m, cfg)
        assert out.operation == "x+fold_over"
        added = sorted(_values(out.runs[5:], "ABT"))
        # Corners swap, the centre stays, the 3-level factor is kept.
        assert added == sorted([("1", "1", "x"), ("-1", "1", "y"), ("1", "-1", "z"),
                                ("-1", "-1", "x"), ("0", "0", "y")])
        assert [r.block_id for r in out.runs[5:]] == [2] * 5

    def test_fold_level(self):
        f = _cont("A", "0", "10", dtype="float")
        assert _fold_level(f, "0") == "10"
        assert _fold_level(f, "10") == "0"
        assert _fold_level(f, "5") == "5"
        assert _fold_level(f, "2.5") == "7.5"
        assert _fold_level(f, "-3") == "13"       # a star point crosses over
        # A whole-number factor's rounded centre stays put: 1..32 -> 16, not 17.
        w = Factor("W", ["1", "32"], type="continuous")
        assert _fold_level(w, "16") == "16"
        assert _fold_level(w, "4") == "29"
        assert _fold_level(Factor("C", ["a", "b"], type="categorical"), "c") == "c"

    def test_default_alpha_is_rotatable(self):
        # Two starred factors: alpha = (2^2)^(1/4) = sqrt(2); -1..1 coded as is.
        f = [_cont("A", "-1", "1", dtype="float"), _cont("B", "-1", "1", dtype="float")]
        m = _matrix(list(itertools.product((-1, 1), repeat=2)), "AB")
        out = augment_design(m, _cfg(f), "star_points", n_center=0, seed=1)
        a = f"{2 ** 0.5:.6g}"
        assert sorted(_values(out.runs[4:], "AB")) == sorted(
            [(f"-{a}", "0"), (a, "0"), ("0", f"-{a}"), ("0", a)])

    def test_a_boolean_saved_seed_is_not_a_seed(self):
        m, cfg = self._base()
        m.metadata["seed"] = True
        assert augment_design(m, cfg, "center_points").metadata["seed"] is None
        m.metadata["seed"] = 7
        assert augment_design(m, cfg, "center_points").metadata["seed"] == 7

    def test_star_alpha_takes_a_number_below_one(self):
        assert star_alpha(0.5, 3) == 0.5
        assert star_alpha("0.5", 3) == 0.5

    def test_star_factors_skip_categorical_and_keep_ordinal(self):
        f = [Factor("C", ["1", "2"], type="categorical"), _cont("A"),
             Factor("O", ["1", "2", "3"], type="ordinal"),
             Factor("N", ["a", "b"], type="ordinal")]
        assert [x.name for x in _star_factors(_cfg(f))] == ["A", "O"]

    def test_allowed_minimum_of_positive_decimals_is_above_zero(self):
        assert _allowed_minimum(_cont("A", "0.5", "2.5"))[:2] == (0.0, False)
        assert _allowed_minimum(_cont("A", "0", "2.5"))[:2] == (0.0, True)


# ---------------------------------------------------------------------------
# Sweeps
# ---------------------------------------------------------------------------

class TestSweeps:
    @pytest.mark.parametrize("sweep", [_linear_sweep, _log_sweep])
    def test_point_counts(self, sweep):
        f = [Factor("A", ["1", "100"], type="continuous", dtype="float")]
        assert len(sweep(_cfg(f, sweep_points=1))) == 1
        assert len(sweep(_cfg(f, lhs_samples=1))) == 1
        assert len(sweep(_cfg(f, lhs_samples=3))) == 3
        assert len(sweep(_cfg(f))) == 8

    @pytest.mark.parametrize("sweep", [_linear_sweep, _log_sweep])
    def test_a_kept_factor_before_a_swept_one(self, sweep):
        f = [Factor("C", ["a", "b"], type="categorical"),
             Factor("A", ["1", "100"], type="continuous", dtype="float")]
        runs = sweep(_cfg(f, sweep_points=3))
        assert len(runs) == 6
        assert {r.factor_values["A"] for r in runs} == (
            {"1", "50.5", "100"} if sweep is _linear_sweep else {"1", "10", "100"})

    def test_int_dtype_takes_every_whole_number_any_case(self):
        f = [Factor("A", ["1", "10"], type="continuous", dtype=" Int ")]
        runs = _linear_sweep(_cfg(f, sweep_points=3))
        assert [r.factor_values["A"] for r in runs] == [str(v) for v in range(1, 11)]


# ---------------------------------------------------------------------------
# Mixture designs
# ---------------------------------------------------------------------------

class TestMixture:
    def test_simplex_lattice_degree_two(self):
        # Proportions in combinations_with_replacement order: (1,0,0),
        # (1/2,1/2,0), (1/2,0,1/2), (0,1,0), (0,1/2,1/2), (0,0,1). A maps
        # onto 2..10 (2 + 8 p), B is not numeric and C has one level, so
        # both are written as proportions.
        f = [_cont("A", "2", "10"), Factor("B", ["a", "b"]), Factor("C", ["x"])]
        runs = _mixture_simplex_lattice(_cfg(f, "mixture_simplex_lattice"))
        assert _values(runs, "ABC") == [
            ("10", "0.0000", "0.0000"),
            ("6", "0.5000", "0.0000"),
            ("6", "0.0000", "0.5000"),
            ("2", "1.0000", "0.0000"),
            ("2", "0.5000", "0.5000"),
            ("2", "0.0000", "1.0000"),
        ]

    def test_simplex_centroid_four_components(self):
        # 4 vertices, 6 edge midpoints, 4 face centroids (1/3) and the
        # overall centroid (1/4): 15 points. On 2..10: 1 -> 10, 1/2 -> 6,
        # 1/3 -> 4.66667, 1/4 -> 4, 0 -> 2.
        f = [_cont(n, "2", "10") for n in "ABCD"]
        runs = _mixture_simplex_centroid(_cfg(f, "mixture_simplex_centroid"))
        vals = _values(runs, "ABCD")
        assert len(vals) == 15
        assert vals[0] == ("10", "2", "2", "2")
        assert vals[4] == ("6", "6", "2", "2")
        assert vals[10] == ("4.66667", "4.66667", "4.66667", "2")
        assert vals[14] == ("4", "4", "4", "4")

    def test_simplex_centroid_writes_proportions_when_not_numeric(self):
        f = [Factor("A", ["a", "b"]), Factor("B", ["x"]), _cont("C", "0", "1")]
        vals = _values(_mixture_simplex_centroid(_cfg(f, "mixture_simplex_centroid")), "ABC")
        assert vals[-1] == ("0.3333", "0.3333", "0.333333")
        assert vals[3] == ("0.5000", "0.5000", "0")


# ---------------------------------------------------------------------------
# D-optimal
# ---------------------------------------------------------------------------

def _locally_optimal(design, candidates, factors, allow_repeats):
    """No swap of one row for a candidate raises det(X'X) (relative 1e-9)."""
    names = [f.name for f in factors]
    best = _det(design, factors)
    rows = [tuple(r.factor_values[n] for n in names) for r in design]
    for i in range(len(rows)):
        for c in candidates:
            if not allow_repeats and c in rows:
                continue
            trial = rows[:i] + [c] + rows[i + 1:]
            runs = [ExperimentRun(j, 1, dict(zip(names, t))) for j, t in enumerate(trial)]
            if _det(runs, factors) > best * (1 + 1e-9):
                return False
    return True


class TestDOptimal:
    def test_one_factor_uses_low_mid_high(self):
        runs = _d_optimal(_cfg([_cont("A")], "d_optimal"))
        assert sorted(r.factor_values["A"] for r in runs) == ["0", "10", "5"]

    def test_ordinal_pair_gets_a_midpoint_categorical_does_not(self):
        o = _d_optimal(_cfg([Factor("O", ["0", "10"], type="ordinal")], "d_optimal"))
        assert sorted(r.factor_values["O"] for r in o) == ["0", "10", "5"]
        c = _d_optimal(_cfg([Factor("C", ["0", "10"], type="categorical"),
                             _cont("A")], "d_optimal"))
        assert {r.factor_values["C"] for r in c} == {"0", "10"}

    def test_default_run_count(self):
        # max(k + 2, 2k): 4 runs for two factors, 6 for three.
        assert len(_d_optimal(_cfg([_cont("A"), _cont("B")], "d_optimal"))) == 4
        assert len(_d_optimal(_cfg([_cont(n) for n in "ABC"], "d_optimal"))) == 6
        assert len(_d_optimal(_cfg([_cont("A"), _cont("B")], "d_optimal", lhs_samples=1))) == 1

    def test_three_factors_is_locally_optimal_on_the_corners(self):
        f = [_cont(n) for n in "ABC"]
        runs = _d_optimal(_cfg(f, "d_optimal"))
        rows = _values(runs, "ABC")
        assert len(set(rows)) == 6
        assert all(v in ("0", "10") for row in rows for v in row)
        candidates = list(itertools.product(("0", "5", "10"), repeat=3))
        assert _locally_optimal(runs, candidates, f, allow_repeats=False)
        # Six corners are the full 2^3 (X'X = 8 I, coded) less two, x1 and
        # x2 with x = (1, a, b, c): det(8 I - x1 x1' - x2 x2') =
        # 8^4 ((1 - 4/8)^2 - (x1.x2 / 8)^2), largest when x1.x2 = 0 (the two
        # dropped corners differ in exactly two factors): 4096 / 4 = 1024.
        assert _det(runs, f) == pytest.approx(1024.0)


class TestDOptimalAugment:
    def _existing(self):
        f = [_cont("A"), _cont("B")]
        runs = [ExperimentRun(i, 1, {"A": a, "B": b})
                for i, (a, b) in enumerate([("0", "0"), ("10", "0"), ("0", "10")], start=1)]
        return f, runs

    def test_added_runs_are_locally_optimal(self):
        f, existing = self._existing()
        out = _d_optimal_augment(existing, _cfg(f), 3, 3, 1)
        assert len(out) == 6
        new = out[3:]
        assert [(r.run_id, r.block_id) for r in new] == [(4, 2), (5, 2), (6, 2)]
        candidates = list(itertools.product(("0", "5", "10"), repeat=2))
        names = ["A", "B"]
        pooled_det = _det(out, f)
        for i in range(3):
            for c in candidates:
                trial = list(new)
                trial[i] = ExperimentRun(0, 2, dict(zip(names, c)))
                assert _det(existing + trial, f) <= pooled_det * (1 + 1e-9)
        # The missing (10, 10) corner is among the new runs.
        assert ("10", "10") in _values(new, "AB")

    def test_no_seed_is_seed_42(self):
        f = [_cont(n) for n in "ABC"]
        existing = [ExperimentRun(1, 1, {"A": "0", "B": "0", "C": "0"})]
        a = _values(_d_optimal_augment(existing, _cfg(f), 4, 1, 1), "ABC")
        b = _values(_d_optimal_augment(existing, _cfg(f), 4, 1, 1, seed=42), "ABC")
        assert a == b

    def test_as_many_candidates_as_runs_takes_them_all(self):
        existing = [ExperimentRun(1, 1, {"A": "0"}), ExperimentRun(2, 1, {"A": "10"})]
        out = _d_optimal_augment(existing, _cfg([_cont("A")]), 3, 2, 1)
        assert [r.factor_values["A"] for r in out[2:]] == ["0", "5", "10"]

    def test_categorical_pair_gets_no_midpoint(self):
        f = [Factor("C", ["0", "10"], type="categorical"), Factor("O", ["0", "10"], type="ordinal")]
        existing = [ExperimentRun(1, 1, {"C": "0", "O": "0"})]
        out = _d_optimal_augment(existing, _cfg(f), 6, 1, 1)
        # 2 x 3 = 6 candidates, all taken.
        assert sorted(_values(out[1:], "CO")) == sorted(
            itertools.product(("0", "10"), ("0", "5", "10")))
