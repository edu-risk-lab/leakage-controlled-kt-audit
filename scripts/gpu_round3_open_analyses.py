"""GPU round for the two analyses left open in the JEDM manuscript.

Does not edit the manuscript or the published result tables. Writes only
under results/q1/gpu_round3/ and data/processed/xes3g5m/fold_0/e_pre_inject*.csv.

1. Rebuild the three XES3G5M fold-0 injection graphs with the same sampling
   rule as the supplement (seed 42+100p, no validation rows), save them, and
   record retained-edge support. Then train simpleKT, GKT, and GIKT on those
   saved graphs so the AUC belongs to the same edge lists.
2. Train GKT and GIKT on the published train-only graph and the pooled graph
   for fold 0, export every test-sequence prediction, and compute cold-start
   stratum AUC only where the two files describe the same positions.

Requires a CUDA PyTorch install and data/processed/xes3g5m.parquet.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cold_start_report import bin_kcs_by_frequency, per_stratum_metrics
from src.dag_audit import prune_cycles
from src.graph_builder import (
    build_q_matrix_from_train,
    count_kc_transitions,
    filter_prerequisite_counts,
)
from src.io_utils import load_interactions, load_yaml
from src.split_checker import learner_based_folds

LOG = logging.getLogger("gpu_round3")
OUT = ROOT / "results" / "q1" / "gpu_round3"
DATASET = "xes3g5m"
FOLD = 0
SEED = 42
INJECTION = ((0.0, "inject00"), (0.05, "inject05"), (0.20, "inject20"))
INJECTION_MODELS = ("simplekt", "gikt", "gkt")
STRATUM_MODELS = ("gkt", "gikt")
# Printed manuscript counts, used only as a side-by-side check.
PUBLISHED_SUPPORT = {
    "inject00": {"candidates": 1162, "retained": 701, "test_edges": 0},
    "inject05": {"candidates": 1378, "retained": 823, "test_edges": 665},
    "inject20": {"candidates": 1417, "retained": 850, "test_edges": 843},
}


def _python() -> str:
    return sys.executable


def preflight(allow_cpu: bool) -> None:
    parquet = ROOT / "data" / "processed" / f"{DATASET}.parquet"
    if not parquet.exists():
        raise SystemExit(f"Missing {parquet}. The processed log is required and is not in git.")
    full_pre = ROOT / "data" / "processed" / DATASET / "full_log" / "e_pre.csv"
    train_pre = ROOT / "data" / "processed" / DATASET / f"fold_{FOLD}" / "e_pre_train_only.csv"
    if not full_pre.exists() or not train_pre.exists():
        raise SystemExit(
            "Missing the published train-only or full-log edge list "
            f"({train_pre} and {full_pre}). The stratum ablation compares those graphs."
        )
    import torch

    cuda = bool(torch.cuda.is_available())
    LOG.info("torch %s cuda %s", torch.__version__, cuda)
    if not cuda and not allow_cpu:
        raise SystemExit("CUDA is not available. Re-run with --allow-cpu only for a wiring check.")
    import pykt  # noqa: F401


def _support_map(frame: pd.DataFrame) -> dict[tuple[int, int], int]:
    if frame.empty:
        return {}
    return {
        (int(r.src_kc), int(r.dst_kc)): int(r.support)
        for r in frame.itertuples(index=False)
    }


def build_injection_graphs(rebuild: bool) -> pd.DataFrame:
    cfg = load_yaml(ROOT / "configs" / "xes3g5m.yaml")
    graph_cfg = cfg.get("graph", {})
    df = load_interactions(ROOT / "data" / "processed" / f"{DATASET}.parquet")
    ratios = tuple(cfg.get("split", {}).get("ratios", [0.7, 0.1, 0.2]))
    _fold, _seed, splits = next(
        learner_based_folds(df, ratios, cfg.get("split", {}), default_seed=SEED)
    )
    if _fold != FOLD:
        raise SystemExit(f"Expected fold 0 first, got fold {_fold}.")
    train = splits["train"].copy()
    test = splits["test"].copy()
    q_train = build_q_matrix_from_train(train)
    train_counts = count_kc_transitions(train)
    out_dir = ROOT / "data" / "processed" / DATASET / f"fold_{FOLD}"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for rate, tag in INJECTION:
        if rate > 0:
            n_inject = int(len(test) * rate)
            draw_seed = SEED + int(rate * 100)
            injected = test.sample(n=n_inject, random_state=draw_seed)
            test_counts = count_kc_transitions(injected)
        else:
            n_inject = 0
            draw_seed = SEED
            test_counts = train_counts.iloc[0:0].copy()
        train_map = _support_map(train_counts)
        test_map = _support_map(test_counts)
        keys = set(train_map) | set(test_map)
        combined = pd.DataFrame(
            {
                "src_kc": [k[0] for k in keys],
                "dst_kc": [k[1] for k in keys],
                "support": [train_map.get(k, 0) + test_map.get(k, 0) for k in keys],
            }
        )
        filtered, _stages = filter_prerequisite_counts(
            combined,
            max_edges=int(graph_cfg.get("e_pre_max_edges", 5000)),
            top_k_per_node=int(graph_cfg.get("e_pre_top_k_per_node", 5)),
            support_quantile=float(graph_cfg.get("e_pre_support_quantile", 0.95)),
            source_tag="injection_reconstruction",
        )
        saved = out_dir / f"e_pre_{tag}.csv"
        if saved.exists() and not rebuild:
            pruned = pd.read_csv(saved)
            LOG.info("Keeping saved graph %s", saved)
        else:
            pruned, _log = prune_cycles(filtered)
            pruned.to_csv(saved, index=False)
            pd.DataFrame(columns=["src_kc", "dst_kc", "weight", "source"]).to_csv(
                out_dir / f"e_sim_{tag}.csv", index=False
            )
        n_test_edges = 0
        test_transitions = 0
        counted = 0
        for edge in pruned.itertuples(index=False):
            key = (int(edge.src_kc), int(edge.dst_kc))
            n_te = test_map.get(key, 0)
            n_tr = train_map.get(key, 0)
            counted += n_tr + n_te
            test_transitions += n_te
            if n_te > 0:
                n_test_edges += 1
        published = PUBLISHED_SUPPORT[tag]
        rows.append(
            {
                "arm": tag,
                "injection_rate": rate,
                "sample_seed": draw_seed,
                "n_injected_rows": n_inject,
                "candidates": int(len(filtered)),
                "retained": int(len(pruned)),
                "test_supported_edges": n_test_edges,
                "test_transitions": test_transitions,
                "counted_transitions": counted,
                "published_candidates": published["candidates"],
                "published_retained": published["retained"],
                "published_test_edges": published["test_edges"],
            }
        )
        LOG.info(
            "%s candidates %s retained %s test-supported %s (published %s / %s / %s)",
            tag,
            len(filtered),
            len(pruned),
            n_test_edges,
            published["candidates"],
            published["retained"],
            published["test_edges"],
        )
    table = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / "injection_graph_support.csv", index=False)
    return table


def _drop_job_cache(model: str, graph: str) -> None:
    cache = ROOT / "results" / "cache"
    for suffix in ("result.json", "preds.csv"):
        path = cache / f"{DATASET}_fold_{FOLD}_{model}_s{SEED}_{graph}_{suffix}"
        if path.exists():
            path.unlink()


def _run_model(model: str, graph: str | None, export: bool) -> int:
    if graph is not None:
        _drop_job_cache(model, graph)
    cmd = [
        _python(),
        "-m",
        "src.baseline_runner",
        "--config",
        "configs/xes3g5m.yaml",
        "--baseline-backend",
        "pykt",
        "--fold-idx",
        str(FOLD),
        "--seed",
        str(SEED),
        "--models",
        model,
        "--skip-cold-start",
        "--isolated-results",
        "gpu_round3",
        "--log-level",
        "INFO",
    ]
    if graph is not None:
        cmd.extend(["--graph-construction", graph])
    if export:
        cmd.extend(["--export-full-predictions", model])
    LOG.info("RUN %s", " ".join(cmd))
    completed = subprocess.run(cmd, cwd=ROOT)
    return int(completed.returncode)


def train_injection() -> list[dict]:
    status = []
    for _rate, tag in INJECTION:
        for model in INJECTION_MODELS:
            code = _run_model(model, tag, export=False)
            status.append({"analysis": "injection", "model": model, "graph": tag, "exit_code": code})
    return status


def train_stratum_pair() -> list[dict]:
    # One call per model runs train-only and then full-log when the pooled graph exists.
    status = []
    for model in STRATUM_MODELS:
        _drop_job_cache(model, "train_only")
        _drop_job_cache(model, "full_log")
        code = _run_model(model, graph=None, export=True)
        status.append({"analysis": "stratum", "model": model, "graph": "train_only+full_log", "exit_code": code})
    return status


def _aligned(left: pd.DataFrame, right: pd.DataFrame) -> bool:
    if len(left) != len(right) or len(left) == 0:
        return False
    for column in ("y_true", "kc_id", "user_id"):
        if column not in left.columns or column not in right.columns:
            return False
        if not left[column].reset_index(drop=True).equals(right[column].reset_index(drop=True)):
            return False
    return True


def stratum_table() -> None:
    cfg = load_yaml(ROOT / "configs" / "xes3g5m.yaml")
    df = load_interactions(ROOT / "data" / "processed" / f"{DATASET}.parquet")
    ratios = tuple(cfg.get("split", {}).get("ratios", [0.7, 0.1, 0.2]))
    _fold, _seed, splits = next(
        learner_based_folds(df, ratios, cfg.get("split", {}), default_seed=SEED)
    )
    strata = bin_kcs_by_frequency(splits["train"])
    rows = []
    notes = []
    pred_root = ROOT / "results" / "predictions" / DATASET / f"fold_{FOLD}"
    for model in STRATUM_MODELS:
        train_path = pred_root / f"{model}_train_only.parquet"
        full_path = pred_root / f"{model}_full_log.parquet"
        if not train_path.exists() or not full_path.exists():
            notes.append(f"{model}: missing {train_path.name} or {full_path.name}")
            continue
        train_pred = pd.read_parquet(train_path)
        full_pred = pd.read_parquet(full_path)
        if not _aligned(train_pred, full_pred):
            notes.append(
                f"{model}: prediction files are not the same positions "
                f"(n={len(train_pred)} vs {len(full_pred)}). No stratum delta was computed."
            )
            continue
        train_metrics = per_stratum_metrics(train_pred, strata).set_index("stratum")
        full_metrics = per_stratum_metrics(full_pred, strata).set_index("stratum")
        for stratum in train_metrics.index.intersection(full_metrics.index):
            rows.append(
                {
                    "model": model,
                    "stratum": stratum,
                    "n": int(train_metrics.loc[stratum, "n"]),
                    "auc_train_only": train_metrics.loc[stratum, "auc"],
                    "auc_full_log": full_metrics.loc[stratum, "auc"],
                    "delta_auc": float(full_metrics.loc[stratum, "auc"])
                    - float(train_metrics.loc[stratum, "auc"]),
                }
            )
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUT / "cold_start_stratum_ablation.csv", index=False)
    (OUT / "cold_start_stratum_notes.txt").write_text("\n".join(notes) + ("\n" if notes else ""), encoding="utf-8")
    for line in notes:
        LOG.warning(line)


def collect_injection_auc() -> None:
    records = []
    cache = ROOT / "results" / "cache"
    for _rate, tag in INJECTION:
        for model in INJECTION_MODELS:
            path = cache / f"{DATASET}_fold_{FOLD}_{model}_s{SEED}_{tag}_result.json"
            if not path.exists():
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            records.append(
                {
                    "model": model,
                    "arm": tag,
                    "auc": payload.get("auc"),
                    "acc": payload.get("acc"),
                    "nll": payload.get("nll"),
                }
            )
    table = pd.DataFrame(records)
    if table.empty:
        LOG.warning("No injection AUC json files were written.")
        return
    clean = table[table["arm"] == "inject00"].set_index("model")["auc"]
    table["delta_auc_vs_inject00"] = table.apply(
        lambda row: row["auc"] - clean.get(row["model"]) if row["model"] in clean.index else None,
        axis=1,
    )
    table.to_csv(OUT / "injection_auc_on_reconstructed_graphs.csv", index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-cpu", action="store_true")
    parser.add_argument("--graphs-only", action="store_true")
    parser.add_argument("--skip-graphs", action="store_true")
    parser.add_argument(
        "--rebuild-graphs",
        action="store_true",
        help="Overwrite saved e_pre_inject*.csv. The default keeps graphs already on disk.",
    )
    parser.add_argument("--injection-only", action="store_true")
    parser.add_argument("--stratum-only", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if str(ROOT) != str(Path.cwd()):
        LOG.info("Working directory is %s; commands run with cwd %s", Path.cwd(), ROOT)
    preflight(args.allow_cpu)
    OUT.mkdir(parents=True, exist_ok=True)
    work = ROOT / "results" / "pykt_work" / "gpu_round3"
    if work.exists() and not args.graphs_only:
        shutil.rmtree(work)
    status: list[dict] = []
    if not args.skip_graphs and not args.stratum_only:
        build_injection_graphs(rebuild=args.rebuild_graphs)
    if args.graphs_only:
        return
    if not args.stratum_only:
        status.extend(train_injection())
        collect_injection_auc()
    if not args.injection_only:
        status.extend(train_stratum_pair())
        stratum_table()
    (OUT / "job_status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    failed = [row for row in status if row["exit_code"] != 0]
    if failed:
        raise SystemExit(f"{len(failed)} training jobs failed. See {OUT / 'job_status.json'}")


if __name__ == "__main__":
    main()
