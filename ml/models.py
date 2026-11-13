"""Seasonal norm -> zero-truncated NB regression -> LightGBM quantiles, per ml/PREREG.md (frozen).

  python -X utf8 ml/models.py [ml/cellweek.sqlite] [ml/out]

Fits every model on training years only (holdout = 0), then scores all of them once on 2025 positive cell-weeks
that have enough history (≥ 2 previous years and ≥ 20 positive weeks of the series in the cell). Writes
ml/out/report.json (metrics, bootstrap CIs, kept model per series, above-the-norm and source_sensitive weeks).

Implementation notes (not protocol changes): every model is turned into a discrete predictive distribution on
counts ≥ 1, so log score, CRPS and interval coverage are computed the same way for all of them. Stage 0 uses the
empirical distribution of the history window (with add-one smoothing for the log score); stage 1 uses the fitted
zero-truncated NB; stage 2 uses a monotone piecewise-linear CDF through its 5/50/95 % quantiles.
"""
import hashlib
import json
from datetime import date, timedelta
import math
import sqlite3
import sys
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.discrete.truncated_model import TruncatedLFNegativeBinomialP

HERE = Path(__file__).resolve().parent
MIN_YEARS, MIN_WEEKS, MIN_DET = 2, 20, 3
QS = (0.05, 0.5, 0.95)
SUPPORT = 600                     # counts are evaluated on 1..SUPPORT (largest observed cell-week is far below)
SERIES = [("snpp", "v2"), ("noaa20", "v2"), ("aqua", "61.03")]
SEED = 20261114
HOLDOUT_YEAR = 2025


def prev_iso_week(y, w):
    d = date.fromisocalendar(int(y), int(w), 1) - timedelta(days=7)
    return d.isocalendar()[0], d.isocalendar()[1]


def load(db_path):
    con = sqlite3.connect(db_path)
    df = pd.read_sql_query("SELECT * FROM cell_week", con)
    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    con.close()
    return df, meta


def features(df, enc, glob):
    w = df["iso_week"].to_numpy()
    out = pd.DataFrame({
        "s1": np.sin(2 * np.pi * w / 52.18), "c1": np.cos(2 * np.pi * w / 52.18),
        "s2": np.sin(4 * np.pi * w / 52.18), "c2": np.cos(4 * np.pi * w / 52.18),
        "year": (df["iso_year"] - 2018).to_numpy(dtype=float),
        "cell_enc": [enc.get(k, glob) for k in zip(df["cell_i"], df["cell_j"])],
    }, index=df.index)
    return out


def cell_encoding(train):
    """log of a shrunk mean positive count per cell (training years only)."""
    g = train.groupby(["cell_i", "cell_j"])["n"].agg(["sum", "count"])
    glob = train["n"].mean()
    k = 5.0
    shrunk = (g["sum"] + k * glob) / (g["count"] + k)
    return {idx: math.log(v) for idx, v in shrunk.items()}, math.log(glob)


def eligible(hist, row):
    h = hist.get((row.cell_i, row.cell_j))
    if h is None:
        return False
    prev = h[h["iso_year"] < row.iso_year]
    return prev["iso_year"].nunique() >= MIN_YEARS and len(prev) >= MIN_WEEKS


# ---- predictive distributions on 1..SUPPORT -----------------------------------
K = np.arange(1, SUPPORT + 1)


def scores_from_pmf(pmf, y, pmf_log=None):
    """(log score, CRPS, [q05, q50, q95]). Quantiles and CRPS use `pmf`; the log score uses `pmf_log` if given."""
    pmf = np.clip(pmf, 0, None)
    pmf = pmf / pmf.sum()
    cdf = np.cumsum(pmf)
    q = [int(K[min(np.searchsorted(cdf, p - 1e-12), SUPPORT - 1)]) for p in QS]
    pl = pmf if pmf_log is None else pmf_log / pmf_log.sum()
    logs = -math.log(max(pl[min(y, SUPPORT) - 1], 1e-9))
    ind = (K >= y).astype(float)
    crps = float(np.sum((cdf - ind) ** 2))
    return logs, crps, q


def pmf_empirical(sample):
    """Raw empirical distribution of the season window (PREREG §3: median and 5/95 % quantiles of the counts)."""
    return np.bincount(np.clip(sample, 1, SUPPORT), minlength=SUPPORT + 1)[1:].astype(float)


def pmf_empirical_smoothed(sample):
    """Only for the log score: a finite score when the observed count never occurred in the window."""
    return pmf_empirical(sample) + 1.0 / SUPPORT


def pmf_ztnb(mu, alpha):
    n, p = 1.0 / alpha, 1.0 / (1.0 + alpha * mu)
    pm = stats.nbinom.pmf(K, n, p)
    return pm / max(1 - stats.nbinom.pmf(0, n, p), 1e-12)


COVERAGE_RULE = "closer_to_nominal_0.90"   # owner decision pending: see report coverage_rule_readings
TAIL = 3.0                         # LightGBM tail: CDF reaches 1 at TAIL x q95 (sensitivity: TAIL_VARIANTS)
TAIL_VARIANTS = (2.0, 5.0)


def pmf_quantiles(q05, q50, q95, tail=TAIL):
    xs = np.array([0.5, max(q05, 1.0), max(q50, q05 + 1e-6, 1.0), max(q95, q50 + 1e-6, 1.0), max(q95 * tail, 10.0)])
    ys = np.array([0.0, 0.05, 0.5, 0.95, 1.0])
    xs = np.maximum.accumulate(xs + np.arange(5) * 1e-6)
    cdf = np.interp(K + 0.5, xs, ys)
    return np.diff(np.concatenate([[0.0], cdf])) + 1e-6


# ---- one series x day/night ------------------------------------------------------
def run_series(df, series, branch, dn):
    data = df[(df.series == series) & (df.branch == branch) & (df.dn == dn)].copy()
    train = data[data.holdout == 0]
    test = data[(data.holdout == 1) & (data.iso_year == HOLDOUT_YEAR)]   # ISO-2026 W01 rows are not 2025
    if len(train) < 1000 or len(test) == 0:
        return {"series": series, "branch": branch, "dn": dn, "skipped": f"train {len(train)}, test {len(test)}"}
    hist = {k: g for k, g in train.groupby(["cell_i", "cell_j"])}
    ok = np.array([eligible(hist, r) for r in test.itertuples()])
    ev = test[ok].copy()
    if len(ev) == 0:
        return {"series": series, "branch": branch, "dn": dn, "skipped": f"no eligible 2025 rows (test {len(test)})"}
    enc, glob = cell_encoding(train)
    Xtr, Xev = features(train, enc, glob), features(ev, enc, glob)

    # stage 1: zero-truncated NB
    t0 = time.time()
    exog_tr = np.column_stack([np.ones(len(Xtr)), Xtr.to_numpy()])
    exog_ev = np.column_stack([np.ones(len(Xev)), Xev.to_numpy()])
    nb = TruncatedLFNegativeBinomialP(train["n"].to_numpy(), exog_tr, truncation=0).fit(disp=0, maxiter=200)
    alpha = float(nb.params[-1])
    nb_ok = bool(nb.mle_retvals.get("converged", True) and alpha > 0 and np.all(np.isfinite(nb.params)))
    mu_ev = np.exp(exog_ev @ nb.params[:-1])
    nb_seconds = time.time() - t0

    # stage 2: LightGBM quantiles (+ previous week count of the same series in the cell, NaN if unknown)
    def prev_week(frame):
        key = {(c, j, y, w): n for c, j, y, w, n in zip(data.cell_i, data.cell_j, data.iso_year, data.iso_week, data.n)}
        out = []
        for c, j, y, w in zip(frame.cell_i, frame.cell_j, frame.iso_year, frame.iso_week):
            out.append(key.get((c, j) + prev_iso_week(y, w), np.nan))
        return np.array(out, dtype=float)
    Ltr, Lev = Xtr.copy(), Xev.copy()
    Ltr["prev"], Lev["prev"] = prev_week(train), prev_week(ev)
    gbm = {}
    for q in QS:
        m = lgb.LGBMRegressor(objective="quantile", alpha=q, n_estimators=300, learning_rate=0.05,
                              num_leaves=31, min_child_samples=50, random_state=SEED, verbose=-1)
        gbm[q] = m.fit(Ltr, train["n"]).predict(Lev)

    rows = []
    for i, r in enumerate(ev.itertuples()):
        h = hist[(r.cell_i, r.cell_j)]
        dw = (h.iso_week - r.iso_week).abs()
        win = h[(h.iso_year < r.iso_year) & (np.minimum(dw, 52 - dw) <= 1)]["n"].to_numpy()   # ±1 week, cyclic
        res = {"cell_i": r.cell_i, "cell_j": r.cell_j, "iso_week": r.iso_week, "tile": r.tile, "y": int(r.n)}
        if len(win) == 0:                               # no history in this season window: stage 0 undefined
            res["s0"] = None
        else:
            res["s0"] = scores_from_pmf(pmf_empirical(win), r.n, pmf_empirical_smoothed(win))
        res["s1"] = scores_from_pmf(pmf_ztnb(mu_ev[i], alpha), r.n) if nb_ok else None
        q05, q50, q95 = (gbm[q][i] for q in QS)
        res["s2"] = scores_from_pmf(pmf_quantiles(q05, q50, q95), r.n)
        res["s2_tails"] = [scores_from_pmf(pmf_quantiles(q05, q50, q95, t), r.n)[0] for t in TAIL_VARIANTS]
        rows.append(res)
    common = [r for r in rows if r["s0"] is not None]   # metrics: all models on the same rows
    return {"series": series, "branch": branch, "dn": dn, "nb_converged": nb_ok,
            "train_rows": len(train), "test_rows": len(test),
            "eligible_rows": len(ev), "scored_rows": len(common), "all_rows": rows,
            "insufficient_history_share": round(1 - len(ev) / max(1, len(test)), 4),
            "no_season_window_rows": len(rows) - len(common), "nb_alpha": alpha,
            "nb_params": dict(zip(["const"] + list(Xtr.columns), map(float, nb.params[:-1]))),
            "nb_seconds": round(nb_seconds, 1), "rows": common}


def summarize(res, rng):
    rows = res.pop("rows", [])
    all_rows = res.pop("all_rows", [])
    if "skipped" in res:
        return res, []
    if not rows:
        res["skipped"] = "no scored rows"
        return res, []
    out = {}
    models = ("s0", "s1", "s2") if res["nb_converged"] else ("s0", "s2")
    for m in models:
        ls = np.array([r[m][0] for r in rows])
        cr = np.array([r[m][1] for r in rows])
        cov = np.mean([r[m][2][0] <= r["y"] <= r[m][2][2] for r in rows])
        out[m] = {"log_score": float(ls.mean()), "crps": float(cr.mean()), "coverage_5_95": float(cov)}
    # block bootstrap of log-score differences: blocks = 1° tile x 4-week block
    blocks = {}
    for idx, r in enumerate(rows):
        blocks.setdefault((r["tile"], (r["iso_week"] - 1) // 4), []).append(idx)
    keys = list(blocks)
    pairs = (("s1", "s0"), ("s2", "s1")) if res["nb_converged"] else (("s2", "s0"),)
    diff = {pair: np.array([rows[i][pair[0]][0] - rows[i][pair[1]][0] for i in range(len(rows))])
            for pair in pairs}
    ci = {}
    for pair, d in diff.items():
        boot = []
        for _ in range(500):
            pick = rng.choice(len(keys), len(keys), replace=True)
            idx = np.concatenate([blocks[keys[k]] for k in pick])
            boot.append(d[idx].mean())
        ci[f"{pair[0]}_minus_{pair[1]}_log_score"] = [float(np.percentile(boot, 2.5)), float(d.mean()),
                                                      float(np.percentile(boot, 97.5))]
    # model selection per PREREG §3/§5 (lower log score is better)
    kept, gain, readings, tails = "s0", None, {}, {}
    if res["nb_converged"]:
        if out["s1"]["log_score"] < out["s0"]["log_score"]:
            kept = "s1"
        gain = (out["s1"]["log_score"] - out["s2"]["log_score"]) / abs(out["s1"]["log_score"])
        c1, c2 = out["s1"]["coverage_5_95"], out["s2"]["coverage_5_95"]
        # PREREG §5 says "interval coverage is not worse" (T9: "не хуже по калибровке"); two readings:
        readings = {"closer_to_nominal_0.90": abs(c2 - 0.90) <= abs(c1 - 0.90), "coverage_at_least_nb": c2 >= c1}
        for t, i in zip(TAIL_VARIANTS, range(len(TAIL_VARIANTS))):
            ls = float(np.mean([r["s2_tails"][i] for r in rows]))
            tails[f"tail_x{t:g}"] = {"log_score": ls, "gain_vs_nb": (out["s1"]["log_score"] - ls) / abs(out["s1"]["log_score"])}
        if kept == "s1" and gain >= 0.02 and readings[COVERAGE_RULE]:
            kept = "s2"
    # PREREG §3: LightGBM is only compared with NB; if NB did not converge the series stays on the norm (s0).
    label_rows = [r for r in all_rows if r[kept] is not None]     # every eligible row the kept model can score
    above = [{"cell_i": r["cell_i"], "cell_j": r["cell_j"], "iso_week": r["iso_week"], "y": r["y"],
              "q95": r[kept][2][2]} for r in label_rows if r["y"] > r[kept][2][2] and r["y"] >= MIN_DET]
    res.update(metrics=out, bootstrap_ci=ci, lgbm_gain_vs_nb=None if gain is None else float(gain), kept=kept,
               coverage_rule=COVERAGE_RULE, coverage_rule_readings=readings, lgbm_tail_sensitivity=tails,
               labelled_rows=len(label_rows),
               above_norm=len(above), above_norm_share=len(above) / max(1, len(label_rows)),
               coverage_unknown_note="labels are 'above the norm, coverage unknown'; is_anomaly stays false")
    res["_scored"] = {(r["cell_i"], r["cell_j"], r["iso_week"]) for r in label_rows}
    return res, above


def main(db_path=HERE / "cellweek.sqlite", out_dir=HERE / "out"):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    df, meta = load(db_path)
    prereg = hashlib.sha256((HERE / "PREREG.md").read_bytes()).hexdigest()
    assert prereg == meta["prereg_sha256"], "PREREG changed after aggregation"
    rng = np.random.default_rng(SEED)
    results, above_by, scored_by = [], {}, {}
    for series, branch in SERIES:
        for dn in ("D", "N"):
            t0 = time.time()
            res, above = summarize(run_series(df, series, branch, dn), rng)
            above_by[(series, dn)] = {(a["cell_i"], a["cell_j"], a["iso_week"]) for a in above}
            scored_by[(series, dn)] = res.pop("_scored", set())
            res["seconds"] = round(time.time() - t0, 1)
            results.append(res)
            print(json.dumps({k: v for k, v in res.items() if k not in ("nb_params",)}, ensure_ascii=False), flush=True)
    # source_sensitive: cell-weeks scored for both S-NPP and NOAA-20 in 2025 where the label differs
    sens = {}
    for dn in ("D", "N"):
        common = scored_by.get(("snpp", dn), set()) & scored_by.get(("noaa20", dn), set())
        a, b = above_by.get(("snpp", dn), set()) & common, above_by.get(("noaa20", dn), set()) & common
        sens[dn] = {"cell_weeks_scored_for_both": len(common), "above_both": len(a & b),
                    "source_sensitive": len(a ^ b), "snpp_only": len(a - b), "noaa20_only": len(b - a),
                    "source_sensitive_share": round(len(a ^ b) / max(1, len(common)), 4),
                    "weeks": sorted(f"{i},{j}|W{w:02d}" for i, j, w in (a ^ b))}
    report = {"prereg_sha256": prereg, "holdout_year": int(meta["holdout_year"]), "results": results,
              "source_sensitive_above_norm": sens,
              "note": "source_sensitive here compares above-the-norm labels of S-NPP and NOAA-20 on their own "
                      "frozen norms; only cell-weeks scored for a series can carry its label."}
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(out_dir / "report.json")


if __name__ == "__main__":
    main(*sys.argv[1:])
