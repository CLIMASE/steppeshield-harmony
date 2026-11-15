"""Significance tests for the paper's hypotheses, added after the results were known (stated in the paper).

  .venv\\Scripts\\python -X utf8 scripts\\hypothesis_tests.py [semey_work_dir]

- G2: exact McNemar test (two-sided binomial on the discordant pairs) for the S-NPP vs NOAA-20 above-the-norm
  labels in ml/results/report_2025.json, day and night separately.
- G3: one-sided permutation test (direction fixed in advance: H3 of Semey, "higher dNBR, larger 2026 NDVI deficit")
  for the Spearman correlation, on the same pairs scripts/analyze_recovery.py uses. The DB copy is opened read-only.

Writes ml/results/hypothesis_tests.json. Nothing is tuned: alpha = 0.05, permutations and seed fixed below.
"""
import json
import os
import random
import sqlite3
import sys
from datetime import date
from pathlib import Path

from scipy.stats import binomtest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
ALPHA, N_PERM, SEED = 0.05, 100_000, 20261115


def mcnemar_exact(only_a, only_b):
    """Two-sided exact McNemar p: binomial test of only_a out of the discordant pairs at 0.5."""
    n = only_a + only_b
    return 1.0 if n == 0 else float(binomtest(only_a, n, 0.5).pvalue)


def perm_spearman(xs, ys, spearman, n_perm=N_PERM, seed=SEED):
    """One-sided p of rho >= observed under random pairing; +1 smoothing so p is never 0."""
    rho = spearman(xs, ys)
    rng, ys = random.Random(seed), list(ys)
    hits = 0
    for _ in range(n_perm):
        rng.shuffle(ys)
        hits += spearman(xs, ys) >= rho - 1e-12
    return rho, (hits + 1) / (n_perm + 1)


def main(work=None):
    import analyze_recovery as ar
    out = {"alpha": ALPHA, "note": "tests chosen after the results were known; see the paper, section 8"}
    rep = json.loads((ROOT / "ml/results/report_2025.json").read_text(encoding="utf-8"))
    out["G2_mcnemar"] = {}
    for dn, s in rep["source_sensitive_above_norm"].items():
        p = mcnemar_exact(s["snpp_only"], s["noaa20_only"])
        out["G2_mcnemar"][dn] = {"snpp_only": s["snpp_only"], "noaa20_only": s["noaa20_only"],
                                 "cell_weeks": s["cell_weeks_scored_for_both"], "p_two_sided": p,
                                 "reject_h0": p < ALPHA}

    work = Path(work or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SteppeShield/recovery" / (ar.BURN_ID + "_pc"))  # the Planetary Computer run the paper reports
    conn = sqlite3.connect((work / "harmony_copy.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    fire = date.fromisoformat(conn.execute("SELECT fire_date FROM burn_area WHERE burn_id=?",
                                           (ar.BURN_ID,)).fetchone()[0])
    dnbr = ar.nbr_by_point(sorted((work / "vegetation_index").glob("*.csv")), fire.year)
    d26 = ar.ndvi_deficit_2026(conn, burn_id=ar.BURN_ID)
    conn.close()
    pairs = sorted((dnbr[p], d26[p]) for p in d26 if p in dnbr)
    rho, p = perm_spearman([x for x, _ in pairs], [y for _, y in pairs], ar.spearman)
    out["G3_permutation"] = {"pairs": len(pairs), "spearman": round(rho, 3), "p_one_sided": p,
                             "permutations": N_PERM, "seed": SEED, "reject_h0": p < ALPHA,
                             "ties_in_dnbr": len(pairs) - len({x for x, _ in pairs})}
    dest = ROOT / "ml/results/hypothesis_tests.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


def _selfcheck():
    assert mcnemar_exact(10, 10) == 1.0 and mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 20) < 1e-5
    from analyze_recovery import spearman
    _, p_up = perm_spearman(list(range(10)), list(range(10)), spearman, n_perm=2000)
    _, p_down = perm_spearman(list(range(10)), list(range(10))[::-1], spearman, n_perm=2000)
    assert p_up < 0.01 and p_down > 0.99


if __name__ == "__main__":
    _selfcheck()
    main(sys.argv[1] if len(sys.argv) > 1 else None)
