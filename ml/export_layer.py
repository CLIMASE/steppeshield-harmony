"""Experimental ML layer for the window: expected count, 5–95 % interval, above-the-norm and source_sensitive per
positive cell-week of the pilot windows (strategy: "Эксперимент: ожидаемое число по другому спутнику").

  python -X utf8 ml/export_layer.py [ml/cellweek.sqlite] [data/ml/layer_v1.json]

Uses the frozen protocol unchanged: the model kept per series in ml/results/report_2025.json (s1 = zero-truncated
NB, s0 = seasonal norm), fitted on training years only, eligibility >= 2 previous years and >= 20 positive weeks.
The model is conditional on a positive count, so rows exist only for cell-weeks with detections: an absent row is
unknown, never zero. June 2023 lies inside the training years, so every row carries in_training = true (a
description of the fit, not a test). There is no archive for November 2026 and NRT is not mixed with the standard
archive, so that window has no rows.
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import models  # noqa: E402
from statsmodels.discrete.truncated_model import TruncatedLFNegativeBinomialP  # noqa: E402

WEEKS = {(2023, 23), (2023, 24)}            # pilot window 2023-06-08..14 (UTC) touches ISO weeks 23 and 24
PLATFORM = {"snpp": "S-NPP", "noaa20": "NOAA-20", "aqua": "Aqua"}


def layer_rows(df, series, branch, dn, res, prereg):
    data = df[(df.series == series) & (df.branch == branch) & (df.dn == dn)]
    train = data[data.holdout == 0]
    target = data[[(y, w) in WEEKS for y, w in zip(data.iso_year, data.iso_week)]]
    # Labels only from the kept NB model (s1): Aqua 61.03 stays on the seasonal norm and is not used for labels.
    if res.get("kept") != "s1" or target.empty:
        return []
    hist = {k: g for k, g in train.groupby(["cell_i", "cell_j"])}
    ev = target[[models.eligible(hist, r) for r in target.itertuples()]]
    if ev.empty:
        return []
    enc, glob = models.cell_encoding(train)
    exog = lambda f: np.column_stack([np.ones(len(f)), models.features(f, enc, glob).to_numpy()])  # noqa: E731
    nb = TruncatedLFNegativeBinomialP(train["n"].to_numpy(), exog(train), truncation=0).fit(disp=0, maxiter=200)
    alpha, mu = float(nb.params[-1]), np.exp(exog(ev) @ nb.params[:-1])
    # the refit must be the model of report_2025.json, otherwise model_version would lie
    names = ["const"] + list(models.features(train.head(1), enc, glob).columns)
    ref = [res["nb_params"][k] for k in names]
    same = np.allclose(nb.params[:-1], ref, rtol=1e-4, atol=1e-6) and abs(alpha - res["nb_alpha"]) < 1e-4 * res["nb_alpha"]
    assert same, f"refit {series} {dn} differs from report_2025.json"
    kept = "s1"
    rows = []
    for i, r in enumerate(ev.itertuples()):
        pmf = models.pmf_ztnb(mu[i], alpha)
        q05, q50, q95 = models.scores_from_pmf(pmf, int(r.n))[2]
        rows.append({"cell_i": int(r.cell_i), "cell_j": int(r.cell_j), "iso_week": f"{r.iso_year}-W{r.iso_week:02d}",
                     "platform": PLATFORM[series], "daynight": dn, "model_version": f"{kept}_{series}_{branch}_{prereg[:8]}",
                     "expected": q50, "p_lower": q05, "p_upper": q95, "observed": int(r.n),
                     "above_norm": bool(r.n > q95 and r.n >= models.MIN_DET), "in_training": True})
    return rows


def main(db_path=HERE / "cellweek.sqlite", out=HERE.parent / "data/ml/layer_v1.json"):
    df, meta = models.load(db_path)
    prereg = hashlib.sha256((HERE / "PREREG.md").read_bytes()).hexdigest()
    assert prereg == meta["prereg_sha256"], "PREREG changed after aggregation"
    report = json.loads((HERE / "results/report_2025.json").read_text(encoding="utf-8"))
    res_of = {(r["series"], r["dn"]): r for r in report["results"]}
    rows = []
    for series, branch in models.SERIES:
        for dn in ("D", "N"):
            res = res_of.get((series, dn), {})
            part = layer_rows(df, series, branch, dn, res, prereg)
            print(series, dn, res.get("kept"), len(part), flush=True)
            rows += part
    # source_sensitive: both VIIRS series scored for the cell-week and their above-the-norm labels differ;
    # null when only one of them is scored (PREREG source switch check).
    lab = {(r["cell_i"], r["cell_j"], r["iso_week"], r["daynight"], r["platform"]): r["above_norm"] for r in rows}
    for r in rows:
        k = (r["cell_i"], r["cell_j"], r["iso_week"], r["daynight"])
        a, b = lab.get(k + ("S-NPP",)), lab.get(k + ("NOAA-20",))
        r["source_sensitive"] = None if a is None or b is None or r["platform"] == "Aqua" else a != b
    doc = {"layer": "harmony_ml_layer_v1", "prereg_sha256": prereg, "weeks": sorted(f"{y}-W{w:02d}" for y, w in WEEKS),
           "is_anomaly": False, "note": "above_norm means above the 95th percentile of the frozen norm, coverage "
           "unknown; never an anomaly, never fills empty days, in_training = fitted on these years.", "rows": rows}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(out, len(rows))


if __name__ == "__main__":
    main(*sys.argv[1:])
