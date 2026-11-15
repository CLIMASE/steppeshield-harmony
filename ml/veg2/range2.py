"""Recovery range of similar past burns, exactly as fixed in ml/veg2/PREREG_RANGE.md.

  python -X utf8 ml/veg2/range2.py [rows.csv] [out_dir]

Defaults: ml/veg2/results/rows.csv -> ml/veg2/results/range_report.json.
"""
import csv
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "veg"))
import train as t  # noqa: E402

HERE = Path(__file__).resolve().parent
TRAIN, VAL, TEST = range(2015, 2021), (2021,), (2022, 2023)
TAUS = (0.1, 0.5, 0.9)
MIN_BIN = 20


def tercile_cuts(train):
    """P33.3 / P66.7 of drop_q over train cells (one value per cell)."""
    per_cell = {r["point_id"]: r["drop_q"] for r in train}
    return statistics.quantiles(per_cell.values(), n=3, method="inclusive")


def lc_group(lc):
    return "grass" if int(lc) == 130 else "other"


def bin_of(r, cuts):
    return (sum(r["drop_q"] >= c for c in cuts), lc_group(r["lc"]), r["k"])


def q3(ys):
    """P10, P50, P90 (linear interpolation, numpy default)."""
    c = statistics.quantiles(ys, n=10, method="inclusive")
    return c[0], c[4], c[8]


def fit(train):
    """Quantile table: full bins with >= MIN_BIN train rows, fallback tercile x k pooled over land cover."""
    cuts = tercile_cuts(train)
    groups = {}
    for r in train:
        b = bin_of(r, cuts)
        groups.setdefault(b, []).append(r["y"])
        groups.setdefault((b[0], "all", b[2]), []).append(r["y"])
    table = {b: {"n": len(ys), "q": q3(ys)} for b, ys in groups.items() if len(ys) >= MIN_BIN}
    uncond = {k: q3([r["y"] for r in train if r["k"] == k]) for k in sorted({r["k"] for r in train})}
    return cuts, table, uncond


def lookup(r, cuts, table):
    b = bin_of(r, cuts)
    hit = table.get(b) or table.get((b[0], "all", b[2]))
    return hit["q"] if hit else None


def pinball(y, qs):
    return statistics.fmean(max(tau * (y - q), (tau - 1) * (y - q)) for tau, q in zip(TAUS, qs))


def covered(y, qs):
    return qs[0] <= y <= qs[2]


def score(rows, cuts, table, uncond):
    cond = [lookup(r, cuts, table) for r in rows]
    unc = [uncond[r["k"]] for r in rows]
    cov = [covered(r["y"], q) for r, q in zip(rows, cond)]
    out = {"rows": len(rows), "coverage": round(statistics.fmean(cov), 4),
           "coverage_unconditional": round(statistics.fmean(covered(r["y"], q) for r, q in zip(rows, unc)), 4),
           "coverage_by_k": {f"k{k}": round(statistics.fmean(c for r, c in zip(rows, cov) if r["k"] == k), 4)
                             for k in (1, 2, 3) if any(r["k"] == k for r in rows)},
           "width": round(statistics.fmean(q[2] - q[0] for q in cond), 4),
           "width_unconditional": round(statistics.fmean(q[2] - q[0] for q in unc), 4)}
    lc, lu = [pinball(r["y"], q) for r, q in zip(rows, cond)], [pinball(r["y"], q) for r, q in zip(rows, unc)]
    out.update(pinball=round(statistics.fmean(lc), 5), pinball_unconditional=round(statistics.fmean(lu), 5),
               pinball_diff=round(statistics.fmean(lc) - statistics.fmean(lu), 5))
    return out, cov, lc, lu


def main(rows_csv=HERE / "results/rows.csv", out=HERE / "results"):
    with open(rows_csv, newline="", encoding="utf-8") as f:
        rows = [dict(r, fire_year=int(r["fire_year"]), k=int(r["k"]), y=float(r["y"]), drop_q=float(r["drop_q"]))
                for r in csv.DictReader(f)]
    train, val, test = ([r for r in rows if r["fire_year"] in s] for s in (TRAIN, VAL, TEST))
    cuts, table, uncond = fit(train)
    val_counts = {}
    for r in val:
        val_counts[bin_of(r, cuts)] = val_counts.get(bin_of(r, cuts), 0) + 1
    v, *_ = score(val, cuts, table, uncond)
    s, cov, lc, lu = score(test, cuts, table, uncond)
    ci = [t.bootstrap_diff(test, lc, lu, key=key) for key in ("cluster", "cluster_1deg")]
    # reported only: cluster interval of the coverage (diff against a constant 0)
    cov_ci = t.bootstrap_diff(test, [float(c) for c in cov], [0.0] * len(cov))
    ok = bool(0.70 <= s["coverage"] <= 0.90 and s["pinball_diff"] < 0 and ci[0][1] < 0 and ci[1][1] < 0)
    fmt = lambda q: [round(x, 4) for x in q]
    report = {
        "prereg": "ml/veg2/PREREG_RANGE.md", "seed": t.SEED, "source": "ml/veg2/results/rows.csv",
        "rows": {"train": len(train), "val": len(val), "test": len(test)},
        "drop_q_tercile_cuts": [round(c, 4) for c in cuts],
        "bins": [{"drop_q_tercile": b[0], "lc": b[1], "k": b[2], "train_n": e["n"], "val_n": val_counts.get(b, 0),
                  "p10_p50_p90": fmt(e["q"])} for b, e in sorted(table.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1]))],
        "full_bins_below_min": sorted("%d/%s/k%d" % b for b in {bin_of(r, cuts) for r in train} if b not in table),
        "unconditional_p10_p50_p90": {f"k{k}": fmt(q) for k, q in uncond.items()},
        "validation_reported_only": v,
        "test": s,
        "pinball_diff_ci90": [round(x, 5) for x in ci[0]], "pinball_diff_ci90_1deg_clusters": [round(x, 5) for x in ci[1]],
        "coverage_ci90": [round(x, 4) for x in cov_ci],
        "test_clusters": len({r["cluster"] for r in test}), "test_clusters_1deg": len({r["cluster_1deg"] for r in test}),
        "success_rule_met": ok,
    }
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "range_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return report


if __name__ == "__main__":
    main(*sys.argv[1:3])
