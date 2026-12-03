"""Evaluation, 5-model benchmark comparison, and portfolio visualization pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
import torch
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.svm import OneClassSVM

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.model import Autoencoder
from src.preprocess import preprocess_data
from src.train import train_autoencoder

ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
DEFAULT_MODEL_PATH = ARTIFACTS_DIR / "best_ae.pth"
DEFAULT_METRICS_PATH = ARTIFACTS_DIR / "metrics.json"
DEFAULT_ERROR_DIST_PATH = ARTIFACTS_DIR / "error_distribution.png"
DEFAULT_CM_ROC_PATH = ARTIFACTS_DIR / "confusion_matrix_roc.png"
DEFAULT_TOP_SENSORS_PATH = ARTIFACTS_DIR / "top_anomaly_sensors.png"
DEFAULT_MODEL_COMP_PATH = ARTIFACTS_DIR / "model_comparison.png"
DEFAULT_TIME_DRIFT_PATH = ARTIFACTS_DIR / "time_drift_validation.png"

sns.set_theme(style="whitegrid")


def load_trained_model(
    model_path: str | Path,
    device: torch.device,
) -> tuple[Autoencoder, dict[str, Any]]:
    """Load the saved Autoencoder checkpoint and set it to evaluation mode."""
    ckpt = torch.load(Path(model_path), map_location=device, weights_only=True)
    model = Autoencoder(
        input_dim=int(ckpt["input_dim"]),
        latent_dim=int(ckpt["latent_dim"]),
        dropout=float(ckpt["dropout"]),
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()
    return model, ckpt


def compute_anomaly_scores(
    model: Autoencoder,
    X: np.ndarray,
    device: torch.device,
    ckpt: dict[str, Any] | None = None,
    batch_size: int = 256,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Run batch inference and compute per-sensor and per-sample anomaly scores."""
    recon_chunks: list[np.ndarray] = []
    with torch.no_grad():
        for start in range(0, len(X), batch_size):
            batch_t = torch.from_numpy(X[start : start + batch_size]).to(device)
            recon_t = model(batch_t)
            recon_chunks.append(recon_t.cpu().numpy())

    X_recon = np.vstack(recon_chunks)
    use_z_mae = (
        ckpt is not None
        and ckpt.get("loss_type") == "l1"
        and "sensor_err_mean" in ckpt
        and "sensor_err_std" in ckpt
    )
    if use_z_mae:
        mu = np.asarray(ckpt["sensor_err_mean"], dtype=np.float32)
        sd = np.asarray(ckpt["sensor_err_std"], dtype=np.float32)
        abs_err = np.abs(X_recon - X)
        per_sensor_scores = (abs_err - mu) / sd
    else:
        per_sensor_scores = (X_recon - X) ** 2

    sample_scores = per_sensor_scores.mean(axis=1)
    return X_recon, per_sensor_scores, sample_scores


def evaluate_thresholds(
    val_scores: np.ndarray,
    test_scores: np.ndarray,
    y_test: np.ndarray,
    percentiles: tuple[int, ...] = (90, 95, 98, 99),
) -> dict[str, Any]:
    """Compare Test metrics across Validation score percentile thresholds."""
    roc_auc = float(roc_auc_score(y_test, test_scores))
    pr_auc = float(average_precision_score(y_test, test_scores))
    comparisons: list[dict[str, Any]] = []
    best_entry: dict[str, Any] | None = None
    best_pred: np.ndarray | None = None

    for p in percentiles:
        threshold = float(np.percentile(val_scores, p))
        y_pred = (test_scores > threshold).astype(np.int64)
        precision = float(precision_score(y_test, y_pred, zero_division=0))
        recall = float(recall_score(y_test, y_pred, zero_division=0))
        f1 = float(f1_score(y_test, y_pred, zero_division=0))
        tn, fp, fn, tp = [int(v) for v in confusion_matrix(y_test, y_pred).ravel()]

        entry = {
            "percentile": int(p),
            "threshold": threshold,
            "precision": precision,
            "recall": recall,
            "f1_score": f1,
            "roc_auc": roc_auc,
            "pr_auc": pr_auc,
            "predicted_anomalies": int(y_pred.sum()),
            "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
        }
        comparisons.append(entry)

        if best_entry is None:
            best_entry = entry
            best_pred = y_pred
        else:
            current_key = (entry["f1_score"], entry["recall"], -entry["percentile"])
            best_key = (
                best_entry["f1_score"],
                best_entry["recall"],
                -best_entry["percentile"],
            )
            if current_key > best_key:
                best_entry = entry
                best_pred = y_pred

    assert best_entry is not None and best_pred is not None
    return {
        "roc_auc": roc_auc,
        "pr_auc": pr_auc,
        "comparisons": comparisons,
        "best_entry": best_entry,
        "best_pred": best_pred,
    }


def _summarize_model_scores(
    model_name: str,
    val_scores: np.ndarray,
    test_scores: np.ndarray,
    y_test: np.ndarray,
) -> dict[str, Any]:
    """Compute ROC-AUC, PR-AUC, Val-P95 and Val-P90 metrics for one model."""
    roc_auc = float(roc_auc_score(y_test, test_scores))
    pr_auc = float(average_precision_score(y_test, test_scores))

    th95 = float(np.percentile(val_scores, 95))
    pred95 = (test_scores > th95).astype(np.int64)
    th90 = float(np.percentile(val_scores, 90))
    pred90 = (test_scores > th90).astype(np.int64)

    return {
        "model": model_name,
        "roc_auc": roc_auc,
        "pr_auc": pr_auc,
        "p95_precision": float(precision_score(y_test, pred95, zero_division=0)),
        "p95_recall": float(recall_score(y_test, pred95, zero_division=0)),
        "p95_f1": float(f1_score(y_test, pred95, zero_division=0)),
        "p90_precision": float(precision_score(y_test, pred90, zero_division=0)),
        "p90_recall": float(recall_score(y_test, pred90, zero_division=0)),
        "p90_f1": float(f1_score(y_test, pred90, zero_division=0)),
    }


def run_model_comparison(
    X_train_v2: np.ndarray,
    X_val_v2: np.ndarray,
    X_test_v2: np.ndarray,
    y_test: np.ndarray,
    v2_val_scores: np.ndarray,
    v2_test_scores: np.ndarray,
    device: torch.device,
) -> list[dict[str, Any]]:
    """Benchmark V1 Baseline AE, Isolation Forest, PCA, OCSVM, and V2 Improved AE."""
    rows: list[dict[str, Any]] = []

    # 1. V1 Baseline Autoencoder (RobustScaler + MSELoss, evaluated in memory)
    v1_res = train_autoencoder(
        scaler_type="robust",
        loss_type="mse",
        seed=42,
        model_save_path=None,
        plot_save_path=None,
        verbose=False,
    )
    v1_data = preprocess_data(scaler_type="robust", clip_value=None, save_artifact=False)
    _, _, v1_val_scores = compute_anomaly_scores(
        v1_res["model"], v1_data["X_val"], device, ckpt=None
    )
    _, _, v1_test_scores = compute_anomaly_scores(
        v1_res["model"], v1_data["X_test"], device, ckpt=None
    )
    rows.append(
        _summarize_model_scores(
            "V1 Autoencoder (Baseline)", v1_val_scores, v1_test_scores, y_test
        )
    )

    # 2. Isolation Forest
    iso = IsolationForest(n_estimators=200, random_state=42).fit(X_train_v2)
    rows.append(
        _summarize_model_scores(
            "Isolation Forest",
            -iso.decision_function(X_val_v2),
            -iso.decision_function(X_test_v2),
            y_test,
        )
    )

    # 3. PCA (16-d Linear)
    pca = PCA(n_components=16, random_state=42).fit(X_train_v2)
    pca_val = ((X_val_v2 - pca.inverse_transform(pca.transform(X_val_v2))) ** 2).mean(
        axis=1
    )
    pca_test = (
        (X_test_v2 - pca.inverse_transform(pca.transform(X_test_v2))) ** 2
    ).mean(axis=1)
    rows.append(_summarize_model_scores("PCA (16-d Linear)", pca_val, pca_test, y_test))

    # 4. One-Class SVM
    ocsvm = OneClassSVM(kernel="rbf", nu=0.05).fit(X_train_v2)
    rows.append(
        _summarize_model_scores(
            "One-Class SVM",
            -ocsvm.decision_function(X_val_v2),
            -ocsvm.decision_function(X_test_v2),
            y_test,
        )
    )

    # 5. V2 Improved Autoencoder
    rows.append(
        _summarize_model_scores(
            "V2 Autoencoder (Improved)", v2_val_scores, v2_test_scores, y_test
        )
    )
    return rows


def plot_model_comparison(
    comparison_rows: list[dict[str, Any]],
    save_path: str | Path = DEFAULT_MODEL_COMP_PATH,
) -> None:
    """Plot a grouped bar chart comparing ROC-AUC, PR-AUC, F1(P95), and F1(P90)."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    models = [row["model"] for row in comparison_rows]
    metrics = [
        ("roc_auc", "ROC-AUC", "#4c72b0"),
        ("pr_auc", "PR-AUC", "#55a868"),
        ("p95_f1", "F1 (Val P95)", "#dd8452"),
        ("p90_f1", "F1 (Val P90)", "#c44e52"),
    ]

    x = np.arange(len(models))
    width = 0.19

    fig, ax = plt.subplots(figsize=(12, 5.6))
    for i, (key, label, color) in enumerate(metrics):
        vals = [row[key] for row in comparison_rows]
        offset = (i - 1.5) * width
        bars = ax.bar(x + offset, vals, width, label=label, color=color, edgecolor="white")
        for bar, val in zip(bars, vals):
            ax.text(
                bar.get_x() + bar.get_width() / 2.0,
                val + 0.012,
                f"{val:.3f}",
                ha="center",
                va="bottom",
                fontsize=8,
                rotation=0,
            )

    ax.set_xticks(x)
    ax.set_xticklabels(models, fontsize=9.5)
    # Highlight V2 Autoencoder tick label
    tick_labels = ax.get_xticklabels()
    if tick_labels:
        tick_labels[-1].set_fontweight("bold")
        tick_labels[-1].set_color("#b22222")

    ax.set_ylim(0.0, 0.78)
    ax.set_ylabel("Score")
    ax.set_title("UCI SECOM Anomaly Detection: V1 vs Classical Baselines vs V2 Improved AE")
    ax.legend(loc="upper left", ncol=4)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_error_distribution(
    test_scores: np.ndarray,
    y_test: np.ndarray,
    best_threshold: float,
    best_percentile: int,
    save_path: str | Path = DEFAULT_ERROR_DIST_PATH,
) -> None:
    """Plot Normal vs Anomaly standardized anomaly score (Z-MAE) histograms."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    normal_scores = test_scores[y_test == 0]
    anomaly_scores = test_scores[y_test == 1]

    low = float(np.percentile(test_scores, 0.5))
    high = float(max(np.percentile(test_scores, 99.5), best_threshold * 1.5))
    bins = np.linspace(low, high, 36)

    fig, ax = plt.subplots(figsize=(9.5, 5.5))
    ax.hist(
        np.clip(normal_scores, low, high),
        bins=bins,
        weights=np.ones_like(normal_scores) / max(len(normal_scores), 1),
        alpha=0.55,
        color="#2b7bba",
        edgecolor="white",
        label=f"Normal (n={len(normal_scores)})",
    )
    ax.hist(
        np.clip(anomaly_scores, low, high),
        bins=bins,
        weights=np.ones_like(anomaly_scores) / max(len(anomaly_scores), 1),
        alpha=0.55,
        color="#d94e4e",
        edgecolor="white",
        label=f"Anomaly (n={len(anomaly_scores)})",
    )
    ax.axvline(
        best_threshold,
        color="#111111",
        linestyle="--",
        linewidth=2.0,
        label=f"Optimal Threshold (Val P{best_percentile} = {best_threshold:.4f})",
    )

    ax.set_title("Test Anomaly Score Distribution (Standardized Z-MAE)")
    ax.set_xlabel("Standardized Anomaly Score (Z-MAE, σ above Train Normal Mean)")
    ax.set_ylabel("Proportion")
    ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_confusion_matrix_and_roc(
    y_test: np.ndarray,
    test_scores: np.ndarray,
    y_pred: np.ndarray,
    roc_auc: float,
    pr_auc: float,
    best_percentile: int,
    best_threshold: float,
    save_path: str | Path = DEFAULT_CM_ROC_PATH,
) -> None:
    """Plot Confusion Matrix and ROC Curve side by side."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cm = confusion_matrix(y_test, y_pred)
    fpr, tpr, _ = roc_curve(y_test, test_scores)

    tn, fp, fn, tp = cm.ravel()
    op_fpr = fp / max(fp + tn, 1)
    op_tpr = tp / max(tp + fn, 1)

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.5))

    sns.heatmap(
        cm,
        annot=True,
        fmt="d",
        cmap="Blues",
        cbar=False,
        xticklabels=["Normal (0)", "Anomaly (1)"],
        yticklabels=["Normal (0)", "Anomaly (1)"],
        annot_kws={"size": 13, "weight": "bold"},
        ax=axes[0],
    )
    axes[0].set_title(
        f"Confusion Matrix (Val P{best_percentile} Threshold = {best_threshold:.4f})"
    )
    axes[0].set_xlabel("Predicted Label")
    axes[0].set_ylabel("True Label")

    axes[1].plot(
        fpr,
        tpr,
        color="#1f77b4",
        linewidth=2.2,
        label=f"V2 Autoencoder (ROC-AUC = {roc_auc:.4f}, PR-AUC = {pr_auc:.4f})",
    )
    axes[1].fill_between(fpr, tpr, alpha=0.12, color="#1f77b4")
    axes[1].plot([0, 1], [0, 1], linestyle="--", color="gray", label="Random Baseline")
    axes[1].scatter(
        [op_fpr],
        [op_tpr],
        color="#d94e4e",
        s=75,
        zorder=5,
        label=f"Optimal Point (FPR={op_fpr:.3f}, TPR={op_tpr:.3f})",
    )
    axes[1].set_title("ROC Curve")
    axes[1].set_xlabel("False Positive Rate")
    axes[1].set_ylabel("True Positive Rate")
    axes[1].set_xlim(-0.02, 1.02)
    axes[1].set_ylim(-0.02, 1.02)
    axes[1].legend(loc="lower right")

    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_top_anomaly_sensors(
    test_sensor_scores: np.ndarray,
    test_scores: np.ndarray,
    y_test: np.ndarray,
    y_pred: np.ndarray,
    feature_names: list[str],
    save_path: str | Path = DEFAULT_TOP_SENSORS_PATH,
    top_k: int = 10,
) -> dict[str, Any]:
    """Identify the highest-score detected anomaly and plot its top-k Z-score sensors."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tp_indices = np.where((y_pred == 1) & (y_test == 1))[0]
    pred_pos_indices = np.where(y_pred == 1)[0]
    true_pos_indices = np.where(y_test == 1)[0]

    if len(tp_indices) > 0:
        candidate_indices = tp_indices
    elif len(pred_pos_indices) > 0:
        candidate_indices = pred_pos_indices
    elif len(true_pos_indices) > 0:
        candidate_indices = true_pos_indices
    else:
        candidate_indices = np.arange(len(test_scores))

    sample_idx = int(candidate_indices[np.argmax(test_scores[candidate_indices])])
    sample_sensor_err = test_sensor_scores[sample_idx]
    sample_score = float(test_scores[sample_idx])

    top_indices = np.argsort(sample_sensor_err)[::-1][:top_k]
    positive_sum = float(np.maximum(sample_sensor_err, 0.0).sum())

    top_sensors: list[dict[str, Any]] = []
    for fi in top_indices:
        z_val = float(sample_sensor_err[fi])
        share_pct = float(max(z_val, 0.0) / positive_sum * 100.0) if positive_sum > 0 else 0.0
        top_sensors.append(
            {
                "feature": feature_names[int(fi)],
                "z_score": z_val,
                "share_percent": share_pct,
            }
        )

    labels = [item["feature"] for item in reversed(top_sensors)]
    values = [item["z_score"] for item in reversed(top_sensors)]

    fig, ax = plt.subplots(figsize=(10.5, 5.8))
    colors = sns.color_palette("Reds_r", n_colors=len(labels))[::-1]
    bars = ax.barh(labels, values, color=colors, edgecolor="white")

    max_val = max(values)
    min_val = min(values)
    use_log = (min_val > 0) and (max_val / max(min_val, 1e-12) > 50.0)
    if use_log:
        ax.set_xscale("log")
        ax.set_xlim(max(min_val * 0.5, 1e-2), max_val * 6.0)
        text_pos = lambda v: v * 1.12
        xlabel = "Standardized Sensor Reconstruction Error (Z-score, σ, log scale)"
    else:
        ax.set_xlim(min(0.0, min_val * 1.1), max_val * 1.24)
        text_pos = lambda v: v + max_val * 0.015
        xlabel = "Standardized Sensor Reconstruction Error (Z-score, σ above normal)"

    for bar, val in zip(bars, values):
        ax.text(
            text_pos(val),
            bar.get_y() + bar.get_height() / 2.0,
            f"+{val:.2f} σ",
            va="center",
            ha="left",
            fontsize=9.5,
            color="#222222",
        )

    ax.set_title(
        f"Top {top_k} Anomaly-Contributing Sensors "
        f"(Test Sample #{sample_idx}, Score = {sample_score:.4f})"
    )
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Sensor Feature")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return {
        "test_index": sample_idx,
        "true_label": int(y_test[sample_idx]),
        "predicted_label": int(y_pred[sample_idx]),
        "score": sample_score,
        "top_sensors": top_sensors,
    }


def run_time_based_validation(device: torch.device) -> dict[str, Any]:
    """Train and evaluate V2 Autoencoder on a strict chronological 60/15/25 split."""
    time_train_res = train_autoencoder(
        scaler_type="quantile",
        loss_type="l1",
        split_mode="time",
        train_ratio=0.60,
        val_ratio=0.15,
        test_normal_ratio=0.25,
        seed=42,
        model_save_path=None,
        plot_save_path=None,
        verbose=False,
    )
    time_data = preprocess_data(
        train_ratio=0.60,
        val_ratio=0.15,
        test_normal_ratio=0.25,
        scaler_type="quantile",
        clip_value=5.0,
        split_mode="time",
        save_artifact=False,
    )
    time_model = time_train_res["model"]
    time_ckpt = time_train_res["checkpoint"]

    _, _, tr_scores = compute_anomaly_scores(
        time_model, time_data["X_train"], device, ckpt=time_ckpt
    )
    _, _, va_scores = compute_anomaly_scores(
        time_model, time_data["X_val"], device, ckpt=time_ckpt
    )
    _, _, te_scores = compute_anomaly_scores(
        time_model, time_data["X_test"], device, ckpt=time_ckpt
    )
    y_test_time = time_data["y_test"]

    time_eval = evaluate_thresholds(
        val_scores=va_scores,
        test_scores=te_scores,
        y_test=y_test_time,
        percentiles=(90, 95, 98, 99),
    )

    timestamps = time_data["test_timestamps"] or []
    date_start = timestamps[0][:10] if timestamps else "N/A"
    date_end = timestamps[-1][:10] if timestamps else "N/A"

    norm_mask = y_test_time == 0
    anom_mask = y_test_time == 1

    summary: dict[str, Any] = {
        "split_mode": "time (60% past / 15% val / 25% future)",
        "train_normal_samples": int(len(time_data["X_train"])),
        "val_normal_samples": int(len(time_data["X_val"])),
        "test_total_samples": int(len(y_test_time)),
        "test_normal_samples": int(norm_mask.sum()),
        "test_anomaly_samples": int(anom_mask.sum()),
        "test_date_start": date_start,
        "test_date_end": date_end,
        "best_epoch": int(time_ckpt["best_epoch"]),
        "roc_auc": float(time_eval["roc_auc"]),
        "pr_auc": float(time_eval["pr_auc"]),
        "threshold_comparisons": time_eval["comparisons"],
        "best_threshold": time_eval["best_entry"],
        "drift_stats": {
            "train_normal_median": float(np.median(tr_scores)),
            "val_normal_median": float(np.median(va_scores)),
            "test_normal_median": float(np.median(te_scores[norm_mask])),
            "test_anomaly_median": float(np.median(te_scores[anom_mask])),
        },
    }

    return {
        "summary": summary,
        "test_scores": te_scores,
        "y_test": y_test_time,
        "val_p90": float(np.percentile(va_scores, 90)),
        "test_timestamps": timestamps,
    }


def plot_time_drift_validation(
    random_eval: dict[str, Any],
    time_val_result: dict[str, Any],
    save_path: str | Path = DEFAULT_TIME_DRIFT_PATH,
) -> None:
    """Plot Random vs Time-based performance and future chronological drift timeline."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    time_sum = time_val_result["summary"]
    rand_p95 = next(
        c for c in random_eval["comparisons"] if c["percentile"] == 95
    )
    rand_p90 = next(
        c for c in random_eval["comparisons"] if c["percentile"] == 90
    )
    time_p95 = next(
        c for c in time_sum["threshold_comparisons"] if c["percentile"] == 95
    )
    time_p90 = next(
        c for c in time_sum["threshold_comparisons"] if c["percentile"] == 90
    )

    metric_labels = ["ROC-AUC", "PR-AUC", "Val P95\nPrecision", "Val P90\nF1-Score"]
    rand_vals = [
        random_eval["roc_auc"],
        random_eval["pr_auc"],
        rand_p95["precision"],
        rand_p90["f1_score"],
    ]
    time_vals = [
        time_sum["roc_auc"],
        time_sum["pr_auc"],
        time_p95["precision"],
        time_p90["f1_score"],
    ]

    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.2))

    # Left panel: Random vs Time-based grouped bars
    x = np.arange(len(metric_labels))
    w = 0.34
    b1 = axes[0].bar(
        x - w / 2,
        rand_vals,
        w,
        label="Random Split (70/15/15)",
        color="#4c72b0",
        edgecolor="white",
    )
    b2 = axes[0].bar(
        x + w / 2,
        time_vals,
        w,
        label="Time-Based Split (60/15/25 Future)",
        color="#dd8452",
        edgecolor="white",
    )
    for bar, val in zip(b1, rand_vals):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.015,
            f"{val:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
        )
    for bar, val in zip(b2, time_vals):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.015,
            f"{val:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
        )
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(metric_labels, fontsize=9.5)
    axes[0].set_ylim(0.0, 0.88)
    axes[0].set_ylabel("Score")
    axes[0].set_title("Random Split vs Chronological Future Split")
    axes[0].legend(loc="upper right", fontsize=8.5)

    # Right panel: Chronological timeline of future test scores
    te_scores = time_val_result["test_scores"]
    y_te = time_val_result["y_test"]
    val_p90 = time_val_result["val_p90"]
    seq = np.arange(len(te_scores))

    norm_mask = y_te == 0
    anom_mask = y_te == 1

    axes[1].scatter(
        seq[norm_mask],
        te_scores[norm_mask],
        s=18,
        alpha=0.55,
        color="#2b7bba",
        label=f"Future Normal (n={norm_mask.sum()})",
    )
    axes[1].scatter(
        seq[anom_mask],
        te_scores[anom_mask],
        s=55,
        marker="X",
        color="#d94e4e",
        zorder=5,
        label=f"Future Anomaly (n={anom_mask.sum()})",
    )

    # 25-wafer rolling mean over normal samples to visualize equipment drift
    norm_series = pd.Series(np.where(norm_mask, te_scores, np.nan))
    rolling_norm = norm_series.interpolate(limit_direction="both").rolling(
        window=25, min_periods=5
    ).mean()
    axes[1].plot(
        seq,
        rolling_norm,
        color="#ff8c00",
        linewidth=2.0,
        label="Normal Rolling Mean (w=25, Drift)",
    )
    axes[1].axhline(
        val_p90,
        color="#111111",
        linestyle="--",
        linewidth=1.6,
        label=f"Val P90 Threshold ({val_p90:.3f})",
    )

    axes[1].set_title(
        f"Future Test Timeline ({time_sum['test_date_start']} ~ {time_sum['test_date_end']})"
    )
    axes[1].set_xlabel("Chronological Wafer Sequence (Future 25%)")
    axes[1].set_ylabel("Standardized Anomaly Score (Z-MAE)")
    axes[1].legend(loc="upper left", fontsize=8)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def evaluate_model(
    model_path: str | Path = DEFAULT_MODEL_PATH,
    metrics_path: str | Path = DEFAULT_METRICS_PATH,
    error_dist_path: str | Path = DEFAULT_ERROR_DIST_PATH,
    cm_roc_path: str | Path = DEFAULT_CM_ROC_PATH,
    top_sensors_path: str | Path = DEFAULT_TOP_SENSORS_PATH,
    model_comp_path: str | Path = DEFAULT_MODEL_COMP_PATH,
    time_drift_path: str | Path = DEFAULT_TIME_DRIFT_PATH,
) -> dict[str, Any]:
    """Evaluate trained V2 Autoencoder, benchmark 5 models + time split, save metrics and plots."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, ckpt = load_trained_model(model_path, device)

    scaler_type = ckpt.get("scaler_type", "quantile")
    clip_value = 5.0 if scaler_type == "quantile" else None
    data = preprocess_data(
        scaler_type=scaler_type,
        clip_value=clip_value,
        save_artifact=False,
    )

    X_train = data["X_train"]
    X_val = data["X_val"]
    X_test = data["X_test"]
    y_test = data["y_test"]
    feature_names = data["feature_names"]

    _, _, val_scores = compute_anomaly_scores(model, X_val, device, ckpt=ckpt)
    _, test_sensor_scores, test_scores = compute_anomaly_scores(
        model, X_test, device, ckpt=ckpt
    )

    eval_res = evaluate_thresholds(
        val_scores=val_scores,
        test_scores=test_scores,
        y_test=y_test,
        percentiles=(90, 95, 98, 99),
    )

    best_entry = eval_res["best_entry"]
    best_pred = eval_res["best_pred"]
    roc_auc = eval_res["roc_auc"]
    pr_auc = eval_res["pr_auc"]

    print("=== V2 Autoencoder Threshold Comparison on UCI SECOM Test Set ===")
    print(
        f"Test Samples: total={len(y_test)}, "
        f"normal={(y_test == 0).sum()}, anomaly={(y_test == 1).sum()} | "
        f"ROC-AUC={roc_auc:.4f}, PR-AUC={pr_auc:.4f}"
    )
    print(
        f"{'Percentile':>10} | {'Threshold':>10} | {'Precision':>9} | "
        f"{'Recall':>8} | {'F1-Score':>8} | {'Pred(+)':>7} | {'TP':>4}"
    )
    print("-" * 73)
    for item in eval_res["comparisons"]:
        print(
            f"P{item['percentile']:>9} | "
            f"{item['threshold']:10.4f} | "
            f"{item['precision']:9.4f} | "
            f"{item['recall']:8.4f} | "
            f"{item['f1_score']:8.4f} | "
            f"{item['predicted_anomalies']:7d} | "
            f"{item['confusion_matrix']['tp']:4d}"
        )
    print(
        f"\nSelected Optimal Threshold: Val P{best_entry['percentile']} "
        f"({best_entry['threshold']:.4f}) with F1={best_entry['f1_score']:.4f}"
    )

    print("\n=== 5-Model Leak-Free Benchmark Comparison ===")
    comparison_rows = run_model_comparison(
        X_train_v2=X_train,
        X_val_v2=X_val,
        X_test_v2=X_test,
        y_test=y_test,
        v2_val_scores=val_scores,
        v2_test_scores=test_scores,
        device=device,
    )
    print(
        f"{'Model':27s} | {'ROC-AUC':>7} | {'PR-AUC':>7} | "
        f"{'P95(P/R/F1)':>19} | {'P90(P/R/F1)':>19}"
    )
    print("-" * 91)
    for row in comparison_rows:
        p95_str = f"{row['p95_precision']:.3f}/{row['p95_recall']:.3f}/{row['p95_f1']:.3f}"
        p90_str = f"{row['p90_precision']:.3f}/{row['p90_recall']:.3f}/{row['p90_f1']:.3f}"
        print(
            f"{row['model']:27s} | {row['roc_auc']:7.4f} | {row['pr_auc']:7.4f} | "
            f"{p95_str:>19s} | {p90_str:>19s}"
        )

    plot_error_distribution(
        test_scores=test_scores,
        y_test=y_test,
        best_threshold=best_entry["threshold"],
        best_percentile=best_entry["percentile"],
        save_path=error_dist_path,
    )
    plot_confusion_matrix_and_roc(
        y_test=y_test,
        test_scores=test_scores,
        y_pred=best_pred,
        roc_auc=roc_auc,
        pr_auc=pr_auc,
        best_percentile=best_entry["percentile"],
        best_threshold=best_entry["threshold"],
        save_path=cm_roc_path,
    )
    top_anomaly_info = plot_top_anomaly_sensors(
        test_sensor_scores=test_sensor_scores,
        test_scores=test_scores,
        y_test=y_test,
        y_pred=best_pred,
        feature_names=feature_names,
        save_path=top_sensors_path,
        top_k=10,
    )
    plot_model_comparison(
        comparison_rows=comparison_rows,
        save_path=model_comp_path,
    )

    print("\n=== Chronological Time-Based Split & Drift Validation (60/15/25) ===")
    time_val_result = run_time_based_validation(device=device)
    time_sum = time_val_result["summary"]
    time_p90 = next(
        c for c in time_sum["threshold_comparisons"] if c["percentile"] == 90
    )
    time_p95 = next(
        c for c in time_sum["threshold_comparisons"] if c["percentile"] == 95
    )
    print(
        f"Future Test ({time_sum['test_date_start']} ~ {time_sum['test_date_end']}): "
        f"total={time_sum['test_total_samples']} "
        f"(normal={time_sum['test_normal_samples']}, anomaly={time_sum['test_anomaly_samples']})"
    )
    print(
        f"ROC-AUC={time_sum['roc_auc']:.4f} | PR-AUC={time_sum['pr_auc']:.4f} | "
        f"Val P90 F1={time_p90['f1_score']:.4f} | Val P95 Precision={time_p95['precision']:.4f}"
    )
    print(
        "Normal Median Drift (Train -> Val -> Future Test): "
        f"{time_sum['drift_stats']['train_normal_median']:.4f} -> "
        f"{time_sum['drift_stats']['val_normal_median']:.4f} -> "
        f"{time_sum['drift_stats']['test_normal_median']:.4f}"
    )
    plot_time_drift_validation(
        random_eval=eval_res,
        time_val_result=time_val_result,
        save_path=time_drift_path,
    )

    metrics_payload: dict[str, Any] = {
        "device": str(device),
        "model_checkpoint": {
            "path": str(Path(model_path)),
            "input_dim": int(ckpt["input_dim"]),
            "latent_dim": int(ckpt["latent_dim"]),
            "scaler_type": str(ckpt.get("scaler_type", "quantile")),
            "loss_type": str(ckpt.get("loss_type", "l1")),
            "best_epoch": int(ckpt["best_epoch"]),
            "best_val_loss": float(ckpt["best_val_loss"]),
        },
        "dataset_summary": {
            "val_normal_samples": int(len(X_val)),
            "test_total_samples": int(len(y_test)),
            "test_normal_samples": int((y_test == 0).sum()),
            "test_anomaly_samples": int((y_test == 1).sum()),
            "num_features": int(len(feature_names)),
        },
        "val_score_summary": {
            "min": float(np.min(val_scores)),
            "median": float(np.median(val_scores)),
            "p90": float(np.percentile(val_scores, 90)),
            "p95": float(np.percentile(val_scores, 95)),
            "p98": float(np.percentile(val_scores, 98)),
            "p99": float(np.percentile(val_scores, 99)),
            "max": float(np.max(val_scores)),
        },
        "roc_auc": roc_auc,
        "pr_auc": pr_auc,
        "threshold_comparisons": eval_res["comparisons"],
        "best_threshold": best_entry,
        "model_comparison": comparison_rows,
        "time_based_validation": time_sum,
        "top_anomaly_sample": top_anomaly_info,
        "artifacts": {
            "metrics": str(Path(metrics_path)),
            "error_distribution": str(Path(error_dist_path)),
            "confusion_matrix_roc": str(Path(cm_roc_path)),
            "top_anomaly_sensors": str(Path(top_sensors_path)),
            "model_comparison": str(Path(model_comp_path)),
            "time_drift_validation": str(Path(time_drift_path)),
        },
    }

    out_metrics = Path(metrics_path)
    out_metrics.parent.mkdir(parents=True, exist_ok=True)
    out_metrics.write_text(
        json.dumps(metrics_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"\nSaved metrics     : {out_metrics}")
    print(f"Saved plot (dist) : {error_dist_path}")
    print(f"Saved plot (cm)   : {cm_roc_path}")
    print(f"Saved plot (top10): {top_sensors_path}")
    print(f"Saved plot (comp) : {model_comp_path}")
    print(f"Saved plot (time) : {time_drift_path}")

    return metrics_payload


if __name__ == "__main__":
    evaluate_model()
