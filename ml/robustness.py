"""PREREG §7 robustness: repeat the frozen pipeline on grid / quality variants. Reported, never used for selection.

  python -X utf8 ml/robustness.py <firms_country_dir>

Variants: grid shifted by half a cell (both axes), 5 km and 20 km grids, type = 0 only, VIIRS n,h / MODIS >= 30,
VIIRS h / MODIS >= 80. Each variant gets its own cell-week DB and report under ml/robust/<name>/; the summary
table goes to ml/results/robustness_2025.json. The model selection inside each run follows the same rule as the
main run, so a different kept model is itself a robustness finding.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aggregate  # noqa: E402
import models  # noqa: E402

VARIANTS = {
    "base": {},
    "shift_half_cell": {"shift": 0.5},
    "grid_5km": {"cell_km": 5},
    "grid_20km": {"cell_km": 20},
    "type0_only": {"type0": True},
    "confidence_nominal_high": {"confidence": "nominal_high"},
    "confidence_high_only": {"confidence": "high"},
}


def summary_row(report):
    out = {}
    for r in report["results"]:
        if "metrics" not in r:
            continue
        key = f"{r['series']}_{r['dn']}"
        kept = r["kept"]
        out[key] = {"kept": kept, "coverage": round(r["metrics"][kept]["coverage_5_95"], 3),
                    "above_norm_share": round(r["above_norm_share"], 3), "labelled_rows": r["labelled_rows"],
                    "insufficient_history_share": r["insufficient_history_share"],
                    "lgbm_gain_vs_nb": None if r["lgbm_gain_vs_nb"] is None else round(r["lgbm_gain_vs_nb"], 3)}
    sens = report["source_sensitive_above_norm"]
    out["source_sensitive_share"] = {dn: sens[dn]["source_sensitive_share"] for dn in sens}
    out["cell_weeks_scored_for_both"] = {dn: sens[dn]["cell_weeks_scored_for_both"] for dn in sens}
    return out


def main(src):
    root = HERE / "robust"
    root.mkdir(exist_ok=True)
    table = {}
    for name, variant in VARIANTS.items():
        db = root / f"{name}.sqlite"
        report = root / name / "report.json"
        print(f"== {name} {variant}", flush=True)
        if not report.exists():                      # resume: finished variants are not recomputed
            aggregate.main(src, db, variant)
            models.main(db, root / name)
        table[name] = {"variant": variant,
                       **summary_row(json.loads((root / name / "report.json").read_text(encoding="utf-8")))}
    dst = HERE / "results" / "robustness_2025.json"
    dst.write_text(json.dumps(table, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(dst)


if __name__ == "__main__":
    main(sys.argv[1])
