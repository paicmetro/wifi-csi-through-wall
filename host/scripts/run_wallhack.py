"""Stage E0: run the feature + evaluation pipeline on the public Wallhack1.8k dataset.

From the raw CSVs to a results table and figures, in one command:

    python host/scripts/run_wallhack.py

Protocols (all but the last keep every recording entirely on one side of the split):
  * leave-one-setup-out  - 4 folds (LOS/NLOS x BQ/PIFA antenna); test setup never seen
  * nlos-cross-antenna   - NLOS only, train on one antenna system, test on the other
  * random-window        - LEAKY reference: windows of the same recording on both sides

Tasks: presence (empty vs person) and activity (empty / walk / walk+wave).
Models: threshold on amplitude variance (baseline) and gradient boosting on all features.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import asdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import roc_curve  # noqa: E402

from csiwall.datasets import wallhack  # noqa: E402
from csiwall.evaluate import (  # noqa: E402
    cross_validate,
    leave_one_group_out,
    multiclass_metrics,
    random_window_split,
    summarize_binary,
)
from csiwall.features import FeatureConfig, extract_features, feature_columns  # noqa: E402
from csiwall.models import ThresholdDetector, make_gbm  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BASELINE_FEATURE = "csi__var_mean"
# Absolute RSSI differs between antennas/setups (and between our days); it would let a model
# recognise the recording instead of the activity, so it is not a model input.
EXCLUDE = {"csi__rssi_mean"}


def build_features(data: Path, cache: Path, cfg: FeatureConfig) -> pd.DataFrame:
    key = hashlib.sha1(json.dumps(asdict(cfg), sort_keys=True).encode()).hexdigest()[:10]
    path = cache / f"features_{key}.parquet"
    if path.exists():
        return pd.read_parquet(path)
    t0 = time.time()
    recs = wallhack.load_all(data, cache_dir=cache / "recordings")
    df = pd.concat([extract_features(r, cfg) for r in recs], ignore_index=True)
    cache.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    print(f"features: {len(df)} windows from {len(recs)} recordings in {time.time() - t0:.0f} s")
    return df


def protocols(df: pd.DataFrame) -> dict[str, tuple[pd.DataFrame, list]]:
    nlos = df[df["scenario"] == "NLOS"].reset_index(drop=True)
    return {
        "leave-one-setup-out": (df, list(leave_one_group_out(df["setup"]))),
        "nlos-cross-antenna": (nlos, list(leave_one_group_out(nlos["antenna"]))),
        "random-window (leaky)": (df, [random_window_split(len(df), 0.2, seed=0)]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=ROOT / "data/external/wallhack1.8k/wallhack1.8k")
    ap.add_argument("--cache", type=Path, default=ROOT / "data/interim/wallhack")
    ap.add_argument("--out", type=Path, default=ROOT / "results/wallhack")
    ap.add_argument("--window", type=float, default=4.0)
    ap.add_argument("--hop", type=float, default=1.0)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    cfg = FeatureConfig(window_s=args.window, hop_s=args.hop)
    df = build_features(args.data, args.cache, cfg)
    feats = [c for c in feature_columns(df) if c not in EXCLUDE]
    print(f"{len(df)} windows, {df['rec_id'].nunique()} recordings, {len(feats)} features")

    rows, oofs = [], {}
    for pname, (d, folds) in protocols(df).items():
        leaky = pname.startswith("random")
        y_pres = (d["label"].to_numpy() > 0).astype(int)
        y_act = d["label"].to_numpy().astype(int)
        for mname, make in (
            ("threshold(var_mean)", lambda: ThresholdDetector(BASELINE_FEATURE)),
            ("gradient boosting", lambda: make_gbm(0)),
        ):
            oof = cross_validate(d, feats, y_pres, folds, make, check_disjoint=not leaky)
            oofs[(pname, mname)] = oof
            m = summarize_binary(oof, hop_s=args.hop)
            if leaky:  # test windows are scattered, so alarm onsets/hour are meaningless
                m.update(fa_per_hour=np.nan, fa_count=np.nan, empty_hours=np.nan)
            rows.append({"protocol": pname, "task": "presence", "model": mname, **m})
        oof = cross_validate(d, feats, y_act, folds, lambda: make_gbm(0), check_disjoint=not leaky)
        mm = multiclass_metrics(oof["y_true"], oof["y_pred"], labels=[0, 1, 2])
        rows.append(
            {
                "protocol": pname,
                "task": "activity (3 classes)",
                "model": "gradient boosting",
                "macro_f1": mm["macro_f1"],
                "accuracy": mm["accuracy"],
                "n": mm["n"],
            }
        )
        oofs[(pname, "activity")] = oof
        np.savetxt(args.out / f"confusion_{pname.split()[0]}.txt", mm["confusion"], fmt="%d")

    res = pd.DataFrame(rows)
    res.to_csv(args.out / "results.csv", index=False)

    # recall per NLOS room (= number of brick walls between the link and the person)
    oof = oofs[("leave-one-setup-out", "gradient boosting")]
    meta = df[["rec_id", "scenario", "room"]].drop_duplicates("rec_id")
    o = oof.merge(meta, on="rec_id")
    by_room = (
        o[(o["scenario"] == "NLOS") & (o["y_true"] == 1)]
        .groupby("room")["y_pred"].mean().rename("recall").reset_index()
    )  # fmt: skip
    by_room.to_csv(args.out / "nlos_recall_by_room.csv", index=False)

    _figures(df, res, oofs, by_room, args.out)
    _markdown(res, by_room, args, len(df), df["rec_id"].nunique(), len(feats))
    print(res.to_string(index=False, float_format=lambda v: f"{v:.3f}"))


def _figures(df, res, oofs, by_room, out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax, pname in zip(axes, ["leave-one-setup-out", "random-window (leaky)"], strict=True):
        for mname, style in (("threshold(var_mean)", "--"), ("gradient boosting", "-")):
            o = oofs[(pname, mname)]
            fpr, tpr, _ = roc_curve(o["y_true"], o["score"])
            auc = res.query("protocol == @pname and model == @mname and task == 'presence'")["auc"]
            ax.plot(fpr, tpr, style, label=f"{mname} (AUC {auc.iloc[0]:.3f})")
        ax.plot([0, 1], [0, 1], ":", color="grey", lw=1)
        ax.set(title=f"Presence ROC - {pname}", xlabel="false positive rate",
               ylabel="true positive rate")  # fmt: skip
        ax.legend(loc="lower right", fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "roc_presence.png", dpi=130)
    plt.close(fig)

    pres = res[res["task"] == "presence"].pivot(index="protocol", columns="model", values="f1")
    ax = pres.loc[["leave-one-setup-out", "nlos-cross-antenna", "random-window (leaky)"]].plot.bar(
        rot=0, figsize=(8, 4), ylim=(0, 1.05)
    )
    ax.set(title="Presence F1 by evaluation protocol", ylabel="F1", xlabel="")
    plt.tight_layout()
    plt.savefig(out / "f1_by_protocol.png", dpi=130)
    plt.close()

    fig, ax = plt.subplots(figsize=(6, 3.5))
    ax.bar(by_room["room"].astype(str), by_room["recall"])
    ax.set(
        title="NLOS presence recall vs room (leave-one-setup-out, GBM)",
        xlabel="room = number of 25 cm brick walls",
        ylabel="recall",
        ylim=(0, 1.05),
    )
    fig.tight_layout()
    fig.savefig(out / "nlos_recall_by_room.png", dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 3.5))
    for rid in ["NLOS-BQ-b1", "NLOS-BQ-w1", "NLOS-BQ-w5"]:
        g = df[df["rec_id"] == rid]
        ax.plot(g["t_end"] - g["t_end"].min(), g[BASELINE_FEATURE], label=rid, lw=1)
    ax.set_yscale("log")
    ax.set(
        title="Amplitude variance per 4 s window (NLOS, biquad antenna)",
        xlabel="time [s]",
        ylabel="var_mean (log)",
        xlim=(0, 120),
    )
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "variance_traces.png", dpi=130)
    plt.close(fig)


def _markdown(res, by_room, args, n_win, n_rec, n_feat) -> None:
    def fmt(v):
        return "–" if pd.isna(v) else f"{v:.3f}"

    lines = [
        "# Wallhack1.8k: E0 pipeline check",
        "",
        f"Generated by `host/scripts/run_wallhack.py` "
        f"(window {args.window:g} s, hop {args.hop:g} s); "
        f"{n_win} windows from {n_rec} recordings, {n_feat} features per window.",
        "",
        "## Presence (empty vs person)",
        "",
        "| protocol | model | F1 | AUC | precision | recall "
        "| false alarms / empty hour | F1 worst fold |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for _, r in res[res["task"] == "presence"].iterrows():
        if pd.isna(r["fa_per_hour"]):
            fa = "n/a"
        else:
            fa = f"{r['fa_per_hour']:.0f} ({int(r['fa_count'])} in {r['empty_hours']:.2f} h)"
        lines.append(
            f"| {r['protocol']} | {r['model']} | {fmt(r['f1'])} | {fmt(r['auc'])} | "
            f"{fmt(r['precision'])} | {fmt(r['recall'])} | {fa} | {fmt(r['f1_fold_min'])} |"
        )
    lines += ["", "## Activity (empty / walk / walk + wave), gradient boosting", "",
              "| protocol | macro-F1 | accuracy |", "|---|---|---|"]  # fmt: skip
    for _, r in res[res["task"] != "presence"].iterrows():
        lines.append(f"| {r['protocol']} | {fmt(r['macro_f1'])} | {fmt(r['accuracy'])} |")
    lines += ["", "## NLOS recall by room (leave-one-setup-out, GBM)", "",
              "| room (walls) | recall |", "|---|---|"]  # fmt: skip
    for _, r in by_room.iterrows():
        lines.append(f"| {int(r['room'])} | {r['recall']:.3f} |")
    (args.out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
