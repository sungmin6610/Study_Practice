"""Interactive Streamlit dashboard for UCI SECOM Autoencoder anomaly detection."""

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
import streamlit as st
import torch
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.download_secom import download_secom
from src.evaluate import compute_anomaly_scores, load_trained_model
from src.model import Autoencoder
from src.preprocess import (
    DEFAULT_DATA_PATH,
    DEFAULT_PREPROCESSOR_PATH,
    LABEL_COL,
    TIME_COL_CANDIDATES,
    load_preprocessor,
    preprocess_data,
    transform_with_preprocessor,
)

ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
MODEL_PATH = ARTIFACTS_DIR / "best_ae.pth"
METRICS_PATH = ARTIFACTS_DIR / "metrics.json"
MODEL_COMP_IMG = ARTIFACTS_DIR / "model_comparison.png"
TIME_DRIFT_IMG = ARTIFACTS_DIR / "time_drift_validation.png"

sns.set_theme(style="whitegrid")

st.set_page_config(
    page_title="UCI SECOM 이상 탐지 대시보드",
    page_icon="🔬",
    layout="wide",
)


def _ensure_dataset_exists() -> None:
    """Download UCI SECOM CSV automatically if missing (for Cloud deployments)."""
    data_path = Path(DEFAULT_DATA_PATH)
    if not data_path.exists():
        download_secom(data_path)


@st.cache_resource
def load_dashboard_state() -> dict[str, Any]:
    """Load preprocessed data, V2 Autoencoder, preprocessor, and anomaly scores."""
    _ensure_dataset_exists()

    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"학습된 모델 체크포인트가 없습니다: {MODEL_PATH}. 먼저 python src/train.py를 실행하세요."
        )

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model, ckpt = load_trained_model(MODEL_PATH, device)

    scaler_type = ckpt.get("scaler_type", "quantile")
    clip_value = 5.0 if scaler_type == "quantile" else None
    data = preprocess_data(
        scaler_type=scaler_type,
        clip_value=clip_value,
        save_artifact=False,
    )

    preprocessor = (
        load_preprocessor(DEFAULT_PREPROCESSOR_PATH)
        if Path(DEFAULT_PREPROCESSOR_PATH).exists()
        else data["preprocessor"]
    )

    X_val = data["X_val"]
    X_test = data["X_test"]
    y_test = data["y_test"]
    feature_names = data["feature_names"]

    _, _, val_scores = compute_anomaly_scores(model, X_val, device, ckpt=ckpt)
    X_test_recon, test_sensor_scores, test_scores = compute_anomaly_scores(
        model, X_test, device, ckpt=ckpt
    )

    metrics_meta: dict[str, Any] = {}
    if METRICS_PATH.exists():
        metrics_meta = json.loads(METRICS_PATH.read_text(encoding="utf-8"))

    default_threshold = float(
        metrics_meta.get("best_threshold", {}).get(
            "threshold", np.percentile(val_scores, 90)
        )
    )

    return {
        "device": device,
        "model": model,
        "ckpt": ckpt,
        "preprocessor": preprocessor,
        "X_val": X_val,
        "X_test": X_test,
        "X_test_recon": X_test_recon,
        "raw_test_df": data["raw_test_df"],
        "y_test": y_test,
        "feature_names": feature_names,
        "val_scores": val_scores,
        "test_sensor_scores": test_sensor_scores,
        "test_scores": test_scores,
        "roc_auc": float(roc_auc_score(y_test, test_scores)),
        "pr_auc": float(average_precision_score(y_test, test_scores)),
        "default_threshold": default_threshold,
        "metrics_meta": metrics_meta,
    }


def build_sample_csv_bytes(
    raw_test_df: pd.DataFrame,
    y_test: np.ndarray,
    test_scores: np.ndarray,
) -> bytes:
    """Create a 20-row sample CSV (12 normal + 8 anomaly) for quick upload testing."""
    norm_idx = np.where(y_test == 0)[0]
    anom_idx = np.where(y_test == 1)[0]

    # Pick 12 normal rows evenly spaced and 8 anomalies sorted descending by score
    picked_norm = norm_idx[
        np.linspace(0, len(norm_idx) - 1, min(12, len(norm_idx)), dtype=int)
    ]
    anom_sorted = anom_idx[np.argsort(test_scores[anom_idx])[::-1]]
    picked_anom = anom_sorted[: min(8, len(anom_sorted))]

    combined_idx = np.concatenate([picked_norm, picked_anom])
    sample_df = raw_test_df.iloc[combined_idx].reset_index(drop=True)
    return sample_df.to_csv(index=False).encode("utf-8")


def run_csv_inference(
    df_raw: pd.DataFrame,
    preprocessor: dict[str, Any],
    model: Autoencoder,
    ckpt: dict[str, Any],
    device: torch.device,
    threshold: float,
) -> dict[str, Any]:
    """Preprocess an uploaded raw CSV and compute anomaly scores & Top-10 explanations."""
    if df_raw.empty:
        raise ValueError("업로드된 CSV 파일이 비어 있습니다.")

    time_cols = [c for c in df_raw.columns if c.lower() in TIME_COL_CANDIDATES]
    timestamps = (
        df_raw[time_cols[0]].astype(str).tolist()
        if time_cols
        else [f"Row {i}" for i in range(len(df_raw))]
    )

    y_true: np.ndarray | None = None
    if LABEL_COL in df_raw.columns:
        raw_labels = df_raw[LABEL_COL]
        mapped = raw_labels.map({-1: 0, 1: 1, 0: 0})
        if not mapped.isna().any():
            y_true = mapped.to_numpy(dtype=np.int64)

    drop_cols = time_cols + ([LABEL_COL] if LABEL_COL in df_raw.columns else [])
    df_features = df_raw.drop(columns=drop_cols)

    X_scaled = transform_with_preprocessor(df_features, preprocessor)
    X_recon, sensor_scores, sample_scores = compute_anomaly_scores(
        model, X_scaled, device, ckpt=ckpt
    )
    y_pred = (sample_scores > threshold).astype(np.int64)

    feature_names = preprocessor["selected_feature_names"]
    top1_indices = np.argmax(sensor_scores, axis=1)

    rows: list[dict[str, Any]] = []
    for i in range(len(sample_scores)):
        top_fi = int(top1_indices[i])
        row_dict: dict[str, Any] = {
            "Row": i,
            "Timestamp": timestamps[i],
            "Anomaly Score (Z-MAE)": round(float(sample_scores[i]), 4),
            "Prediction": "이상 (Anomaly)" if y_pred[i] == 1 else "정상 (Normal)",
            "Top-1 Cause Sensor": feature_names[top_fi],
            "Top-1 Z-Score (σ)": round(float(sensor_scores[i, top_fi]), 2),
        }
        if y_true is not None:
            row_dict["True Label"] = "불량 (1)" if y_true[i] == 1 else "정상 (0)"
        rows.append(row_dict)

    results_df = pd.DataFrame(rows)

    eval_metrics: dict[str, Any] | None = None
    if y_true is not None:
        eval_metrics = {
            "precision": float(precision_score(y_true, y_pred, zero_division=0)),
            "recall": float(recall_score(y_true, y_pred, zero_division=0)),
            "f1_score": float(f1_score(y_true, y_pred, zero_division=0)),
            "roc_auc": (
                float(roc_auc_score(y_true, sample_scores))
                if len(np.unique(y_true)) == 2
                else None
            ),
        }

    return {
        "X_scaled": X_scaled,
        "X_recon": X_recon,
        "sensor_scores": sensor_scores,
        "sample_scores": sample_scores,
        "y_pred": y_pred,
        "y_true": y_true,
        "timestamps": timestamps,
        "results_df": results_df,
        "eval_metrics": eval_metrics,
        "feature_names": feature_names,
    }


def make_confusion_matrix_fig(cm: np.ndarray, threshold: float) -> plt.Figure:
    """Create a confusion matrix heatmap figure."""
    fig, ax = plt.subplots(figsize=(5.5, 4.5))
    sns.heatmap(
        cm,
        annot=True,
        fmt="d",
        cmap="Blues",
        cbar=False,
        xticklabels=["Normal (0)", "Anomaly (1)"],
        yticklabels=["Normal (0)", "Anomaly (1)"],
        annot_kws={"size": 13, "weight": "bold"},
        ax=ax,
    )
    ax.set_title(f"Confusion Matrix (Threshold = {threshold:.4f})")
    ax.set_xlabel("Predicted Label")
    ax.set_ylabel("True Label")
    fig.tight_layout()
    return fig


def make_roc_fig(
    y_test: np.ndarray,
    test_scores: np.ndarray,
    roc_auc: float,
    pr_auc: float,
    op_fpr: float,
    op_tpr: float,
) -> plt.Figure:
    """Create a ROC curve figure with a live operating-point marker."""
    fpr, tpr, _ = roc_curve(y_test, test_scores)
    fig, ax = plt.subplots(figsize=(5.5, 4.5))
    ax.plot(
        fpr,
        tpr,
        color="#1f77b4",
        linewidth=2.2,
        label=f"V2 Autoencoder (ROC-AUC={roc_auc:.4f}, PR-AUC={pr_auc:.4f})",
    )
    ax.fill_between(fpr, tpr, alpha=0.12, color="#1f77b4")
    ax.plot([0, 1], [0, 1], linestyle="--", color="gray", label="Random Baseline")
    ax.scatter(
        [op_fpr],
        [op_tpr],
        color="#d94e4e",
        s=75,
        zorder=5,
        label=f"Current Point (FPR={op_fpr:.3f}, TPR={op_tpr:.3f})",
    )
    ax.set_title("ROC Curve")
    ax.set_xlabel("False Positive Rate")
    ax.set_ylabel("True Positive Rate")
    ax.set_xlim(-0.02, 1.02)
    ax.set_ylim(-0.02, 1.02)
    ax.legend(loc="lower right", fontsize=8.5)
    fig.tight_layout()
    return fig


def make_score_distribution_fig(
    test_scores: np.ndarray,
    y_test: np.ndarray,
    threshold: float,
) -> plt.Figure:
    """Create a Normal vs Anomaly Z-MAE score distribution histogram."""
    normal_scores = test_scores[y_test == 0]
    anomaly_scores = test_scores[y_test == 1]

    low = float(np.percentile(test_scores, 0.5))
    high = float(max(np.percentile(test_scores, 99.5), threshold * 1.25))
    bins = np.linspace(low, high, 36)

    fig, ax = plt.subplots(figsize=(10.5, 4.2))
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
        threshold,
        color="#111111",
        linestyle="--",
        linewidth=2.0,
        label=f"Current Threshold = {threshold:.4f}",
    )
    ax.set_title("Test Anomaly Score Distribution (Standardized Z-MAE)")
    ax.set_xlabel("Standardized Anomaly Score (Z-MAE, σ above Train Normal Mean)")
    ax.set_ylabel("Proportion")
    ax.legend(loc="upper right")
    fig.tight_layout()
    return fig


def make_top_sensors_fig(
    sample_sensor_scores: np.ndarray,
    feature_names: list[str],
    sample_label: str,
    sample_score: float,
    top_k: int = 10,
) -> tuple[plt.Figure, pd.DataFrame]:
    """Create a top-k standardized error-contributing sensor chart and table."""
    positive_sum = float(np.maximum(sample_sensor_scores, 0.0).sum())
    top_indices = np.argsort(sample_sensor_scores)[::-1][:top_k]

    rows: list[dict[str, Any]] = []
    for rank, fi in enumerate(top_indices, start=1):
        z_val = float(sample_sensor_scores[fi])
        share = float(max(z_val, 0.0) / positive_sum * 100.0) if positive_sum > 0 else 0.0
        rows.append(
            {
                "Rank": rank,
                "Sensor": feature_names[int(fi)],
                "Feature Index": int(fi),
                "Z-Score (σ)": z_val,
                "Share (%)": share,
            }
        )
    df_top = pd.DataFrame(rows)

    labels = df_top["Sensor"].tolist()[::-1]
    values = df_top["Z-Score (σ)"].tolist()[::-1]

    fig, ax = plt.subplots(figsize=(9.5, 4.8))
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
        f"Top {top_k} Error-Contributing Sensors "
        f"({sample_label}, Score = {sample_score:.4f})"
    )
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Sensor Feature")
    fig.tight_layout()
    return fig, df_top


def main() -> None:
    st.title("🔬 UCI SECOM 반도체 공정 이상 탐지 대시보드 (V2)")
    st.caption(
        "QuantileTransformer + L1 Autoencoder + 센서별 Z-Score 정규화 기반 · 임계값 시뮬레이션 · 시계열 Drift 검증 · 신규 CSV 실시간 진단"
    )

    try:
        state = load_dashboard_state()
    except Exception as exc:
        st.error(f"대시보드 초기화 중 오류가 발생했습니다: {exc}")
        st.stop()

    device = state["device"]
    model = state["model"]
    ckpt = state["ckpt"]
    preprocessor = state["preprocessor"]
    val_scores = state["val_scores"]
    test_scores = state["test_scores"]
    test_sensor_scores = state["test_sensor_scores"]
    X_test = state["X_test"]
    X_test_recon = state["X_test_recon"]
    raw_test_df = state["raw_test_df"]
    y_test = state["y_test"]
    feature_names = state["feature_names"]
    roc_auc = state["roc_auc"]
    pr_auc = state["pr_auc"]
    default_threshold = state["default_threshold"]
    metrics_meta = state["metrics_meta"]

    # Sidebar: Threshold Controls
    st.sidebar.header("⚙️ 이상 판정 임계값 설정")
    control_mode = st.sidebar.radio(
        "임계값 조절 방식",
        ["Anomaly Score (Z-MAE) 슬라이더", "Validation 분위수 (%) 슬라이더"],
        index=0,
    )

    if control_mode == "Anomaly Score (Z-MAE) 슬라이더":
        min_sc = float(np.floor(min(val_scores.min(), test_scores.min()) * 20) / 20)
        max_sc = float(
            np.ceil(
                max(np.percentile(val_scores, 99.5), np.percentile(test_scores, 99.0)) * 20
            )
            / 20
        )
        default_sc = float(np.clip(default_threshold, min_sc, max_sc))
        threshold = float(
            st.sidebar.slider(
                "Z-MAE Threshold",
                min_value=min_sc,
                max_value=max_sc,
                value=round(default_sc, 4),
                step=0.005,
            )
        )
    else:
        pct = st.sidebar.slider(
            "Validation 정상 데이터 분위수 (%)",
            min_value=50.0,
            max_value=99.9,
            value=90.0,
            step=0.5,
        )
        threshold = float(np.percentile(val_scores, pct))

    st.sidebar.metric("현재 적용 Threshold", f"{threshold:.4f}")
    st.sidebar.markdown(
        f"""
        **Validation 정상 기준 참고값**
        - P90: `{np.percentile(val_scores, 90):.4f}`
        - P95: `{np.percentile(val_scores, 95):.4f}`
        - P98: `{np.percentile(val_scores, 98):.4f}`
        - P99: `{np.percentile(val_scores, 99):.4f}`
        """
    )
    st.sidebar.divider()
    st.sidebar.markdown(
        f"""
        **V2 모델 & 데이터 요약**
        - 스케일러 / 손실: `{ckpt.get('scaler_type', 'quantile')}` / `{ckpt.get('loss_type', 'l1').upper()}`
        - 입력 / 잠재 차원: `{ckpt['input_dim']}` → `{ckpt['latent_dim']}`
        - 최적 Epoch: `{ckpt['best_epoch']}`
        - Test 구성: 정상 `{(y_test == 0).sum()}`건 / 불량 `{(y_test == 1).sum()}`건
        """
    )

    y_pred = (test_scores > threshold).astype(np.int64)
    precision = float(precision_score(y_test, y_pred, zero_division=0))
    recall = float(recall_score(y_test, y_pred, zero_division=0))
    f1 = float(f1_score(y_test, y_pred, zero_division=0))
    cm = confusion_matrix(y_test, y_pred)
    tn, fp, fn, tp = [int(v) for v in cm.ravel()]
    op_fpr = fp / max(fp + tn, 1)
    op_tpr = tp / max(tp + fn, 1)

    tab_overview, tab_single, tab_upload = st.tabs(
        [
            "📊 전체 성능 및 모델·시계열 검증",
            "🔍 단일 웨이퍼 진단",
            "📤 신규 CSV 실시간 진단",
        ]
    )

    with tab_overview:
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("Threshold", f"{threshold:.4f}")
        c2.metric("Precision", f"{precision:.4f}")
        c3.metric("Recall", f"{recall:.4f}")
        c4.metric("F1-Score", f"{f1:.4f}")
        c5.metric("ROC-AUC", f"{roc_auc:.4f}")
        c6.metric("PR-AUC", f"{pr_auc:.4f}")

        st.info(
            f"탐지 결과: 전체 {len(y_test)}건 중 **{int(y_pred.sum())}건**을 이상으로 탐지 "
            f"(TP={tp}, FP={fp}, FN={fn}, TN={tn})"
        )

        col_left, col_right = st.columns(2)
        with col_left:
            fig_cm = make_confusion_matrix_fig(cm, threshold)
            st.pyplot(fig_cm)
            plt.close(fig_cm)

        with col_right:
            fig_roc = make_roc_fig(y_test, test_scores, roc_auc, pr_auc, op_fpr, op_tpr)
            st.pyplot(fig_roc)
            plt.close(fig_roc)

        fig_dist = make_score_distribution_fig(test_scores, y_test, threshold)
        st.pyplot(fig_dist)
        plt.close(fig_dist)

        if metrics_meta.get("threshold_comparisons"):
            with st.expander("📋 Validation 분위수(90% / 95% / 98% / 99%) 기준 성능표"):
                bench_rows = [
                    {
                        "Percentile": f"P{item['percentile']}",
                        "Threshold": round(item["threshold"], 4),
                        "Precision": round(item["precision"], 4),
                        "Recall": round(item["recall"], 4),
                        "F1-Score": round(item["f1_score"], 4),
                        "Pred(+)": item["predicted_anomalies"],
                        "TP": item["confusion_matrix"]["tp"],
                    }
                    for item in metrics_meta["threshold_comparisons"]
                ]
                st.dataframe(
                    pd.DataFrame(bench_rows), use_container_width=True, hide_index=True
                )

        if metrics_meta.get("model_comparison"):
            st.subheader("📈 V1 Baseline vs 비교군 모델 vs V2 개선 모델 성능 비교")
            comp_df = pd.DataFrame(
                [
                    {
                        "Model": r["model"],
                        "ROC-AUC": round(r["roc_auc"], 4),
                        "PR-AUC": round(r["pr_auc"], 4),
                        "P95 Precision": round(r["p95_precision"], 4),
                        "P95 Recall": round(r["p95_recall"], 4),
                        "P95 F1": round(r["p95_f1"], 4),
                        "P90 Precision": round(r["p90_precision"], 4),
                        "P90 Recall": round(r["p90_recall"], 4),
                        "P90 F1": round(r["p90_f1"], 4),
                    }
                    for r in metrics_meta["model_comparison"]
                ]
            )
            st.dataframe(comp_df, use_container_width=True, hide_index=True)
            if MODEL_COMP_IMG.exists():
                st.image(str(MODEL_COMP_IMG), use_container_width=True)

        time_val = metrics_meta.get("time_based_validation")
        if time_val:
            st.subheader("🕒 시계열(Time-Based) 분할 및 설비 Drift 검증")
            st.caption(
                f"과거 60% 정상({time_val['train_normal_samples']}건) 학습 → 중기 15% 정상({time_val['val_normal_samples']}건) 검증 → "
                f"미래 25%({time_val['test_date_start']} ~ {time_val['test_date_end']}, 총 {time_val['test_total_samples']}건: 정상 {time_val['test_normal_samples']} / 불량 {time_val['test_anomaly_samples']}) 테스트"
            )
            t_p90 = next(
                c for c in time_val["threshold_comparisons"] if c["percentile"] == 90
            )
            t_p95 = next(
                c for c in time_val["threshold_comparisons"] if c["percentile"] == 95
            )
            drift = time_val["drift_stats"]
            tc1, tc2, tc3, tc4 = st.columns(4)
            tc1.metric("시계열 ROC-AUC", f"{time_val['roc_auc']:.4f}")
            tc2.metric("시계열 PR-AUC", f"{time_val['pr_auc']:.4f}")
            tc3.metric("미래 Test P90 F1", f"{t_p90['f1_score']:.4f}")
            tc4.metric("미래 Test P95 Precision", f"{t_p95['precision']:.4f}")
            st.caption(
                f"정상 중앙값 스코어 변화(Concept Drift): Train `{drift['train_normal_median']:.4f}` → "
                f"Val `{drift['val_normal_median']:.4f}` → Future Test `{drift['test_normal_median']:.4f}` "
                f"(미래 불량 중앙값: `{drift['test_anomaly_median']:.4f}`)"
            )
            if TIME_DRIFT_IMG.exists():
                st.image(str(TIME_DRIFT_IMG), use_container_width=True)

    with tab_single:
        st.subheader("단일 웨이퍼(샘플) 이상 판정 및 원인 센서 진단")
        filter_mode = st.radio(
            "샘플 필터",
            ["전체 Test 샘플", "현재 임계값 기준 이상 탐지 샘플", "실제 불량(Anomaly) 샘플"],
            horizontal=True,
        )

        if filter_mode == "현재 임계값 기준 이상 탐지 샘플":
            candidate_indices = np.where(y_pred == 1)[0].tolist()
        elif filter_mode == "실제 불량(Anomaly) 샘플":
            candidate_indices = np.where(y_test == 1)[0].tolist()
        else:
            candidate_indices = list(range(len(y_test)))

        if not candidate_indices:
            st.warning("선택한 조건에 해당하는 샘플이 없습니다. 필터를 변경하거나 임계값을 낮춰보세요.")
        else:
            tp_candidates = [
                i for i in candidate_indices if y_pred[i] == 1 and y_test[i] == 1
            ]
            if tp_candidates:
                default_idx = max(tp_candidates, key=lambda i: test_scores[i])
            else:
                default_idx = max(candidate_indices, key=lambda i: test_scores[i])

            default_pos = candidate_indices.index(default_idx)

            def _format_sample(idx: int) -> str:
                pred_str = "이상(Anomaly)" if y_pred[idx] == 1 else "정상(Normal)"
                true_str = "불량(1)" if y_test[idx] == 1 else "정상(0)"
                return (
                    f"#{idx:03d} | Score={test_scores[idx]:.4f} | "
                    f"판정={pred_str} | 실제={true_str}"
                )

            selected_idx = st.selectbox(
                "진단할 Test 샘플 선택",
                options=candidate_indices,
                index=default_pos,
                format_func=_format_sample,
            )

            sample_score = float(test_scores[selected_idx])
            sample_pred = int(y_pred[selected_idx])
            sample_true = int(y_test[selected_idx])
            diff_to_th = sample_score - threshold

            if sample_pred == 1:
                st.error(
                    f"⚠️ **이상 웨이퍼로 탐지됨 (Test #{selected_idx})** — "
                    f"이상 점수(`{sample_score:.4f}`)가 임계값(`{threshold:.4f}`)을 초과했습니다."
                )
            else:
                st.success(
                    f"✅ **정상 웨이퍼로 판정됨 (Test #{selected_idx})** — "
                    f"이상 점수(`{sample_score:.4f}`)가 임계값(`{threshold:.4f}`) 이하입니다."
                )

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("모델 판정", "이상 (Anomaly)" if sample_pred == 1 else "정상 (Normal)")
            m2.metric("실제 라벨", "불량 (1)" if sample_true == 1 else "정상 (0)")
            m3.metric("이상 점수 (Z-MAE)", f"{sample_score:.4f}")
            m4.metric("임계값 대비 차이", f"{diff_to_th:+.4f}")

            fig_top, df_top = make_top_sensors_fig(
                sample_sensor_scores=test_sensor_scores[selected_idx],
                feature_names=feature_names,
                sample_label=f"Test Sample #{selected_idx}",
                sample_score=sample_score,
                top_k=10,
            )
            st.pyplot(fig_top)
            plt.close(fig_top)

            df_top["Abs Error"] = [
                float(abs(X_test_recon[selected_idx, fi] - X_test[selected_idx, fi]))
                for fi in df_top["Feature Index"]
            ]
            df_top["Scaled Input"] = [
                float(X_test[selected_idx, fi]) for fi in df_top["Feature Index"]
            ]
            df_top["Reconstructed"] = [
                float(X_test_recon[selected_idx, fi]) for fi in df_top["Feature Index"]
            ]
            st.dataframe(
                df_top[
                    [
                        "Rank",
                        "Sensor",
                        "Z-Score (σ)",
                        "Abs Error",
                        "Scaled Input",
                        "Reconstructed",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
            )

    with tab_upload:
        st.subheader("신규 공정 CSV 파일 업로드 & 실시간 이상 탐지")
        st.markdown(
            "UCI SECOM과 동일한 센서 컬럼(`Attribute 1` ~ `Attribute 590`)을 포함한 CSV 파일을 업로드하면, "
            "저장된 전처리기(`preprocessor.joblib`)와 V2 Autoencoder(`best_ae.pth`)를 적용해 "
            "**즉시 이상 판정 및 웨이퍼별 Top 10 원인 센서**를 진단합니다. (`Pass/Fail` 라벨 컬럼은 없어도 동작합니다.)"
        )

        sample_csv_bytes = build_sample_csv_bytes(raw_test_df, y_test, test_scores)
        st.download_button(
            label="⬇️ 테스트용 샘플 CSV 다운로드 (20건: 정상 12 + 불량 8)",
            data=sample_csv_bytes,
            file_name="secom_sample_20rows.csv",
            mime="text/csv",
        )

        uploaded_file = st.file_uploader(
            "신규 공정 센서 CSV 파일 업로드",
            type=["csv"],
        )

        if uploaded_file is not None:
            try:
                df_uploaded = pd.read_csv(uploaded_file)
                inf_res = run_csv_inference(
                    df_raw=df_uploaded,
                    preprocessor=preprocessor,
                    model=model,
                    ckpt=ckpt,
                    device=device,
                    threshold=threshold,
                )
            except Exception as exc:
                st.error(f"CSV 추론 중 오류가 발생했습니다: {exc}")
            else:
                res_df = inf_res["results_df"]
                y_pred_up = inf_res["y_pred"]
                scores_up = inf_res["sample_scores"]
                n_total = len(res_df)
                n_anom = int(y_pred_up.sum())

                u1, u2, u3, u4 = st.columns(4)
                u1.metric("업로드 웨이퍼 수", f"{n_total}건")
                u2.metric("이상 탐지 건수", f"{n_anom}건 ({n_anom / max(n_total, 1) * 100:.1f}%)")
                u3.metric("최고 이상 점수", f"{float(scores_up.max()):.4f}")
                u4.metric("적용 임계값", f"{threshold:.4f}")

                eval_m = inf_res["eval_metrics"]
                if eval_m is not None:
                    em1, em2, em3, em4 = st.columns(4)
                    em1.metric("업로드 Precision", f"{eval_m['precision']:.4f}")
                    em2.metric("업로드 Recall", f"{eval_m['recall']:.4f}")
                    em3.metric("업로드 F1-Score", f"{eval_m['f1_score']:.4f}")
                    em4.metric(
                        "업로드 ROC-AUC",
                        f"{eval_m['roc_auc']:.4f}" if eval_m["roc_auc"] is not None else "N/A",
                    )

                sorted_df = res_df.sort_values(
                    by="Anomaly Score (Z-MAE)", ascending=False
                ).reset_index(drop=True)
                st.dataframe(sorted_df, use_container_width=True, hide_index=True)

                st.download_button(
                    label="⬇️ 진단 결과 CSV 다운로드",
                    data=sorted_df.to_csv(index=False).encode("utf-8"),
                    file_name="secom_diagnosis_results.csv",
                    mime="text/csv",
                )

                st.divider()
                st.subheader("업로드된 웨이퍼별 Top 10 원인 센서 상세 분석")
                ordered_indices = np.argsort(scores_up)[::-1].tolist()
                selected_up_idx = st.selectbox(
                    "상세 진단할 업로드 행(Row) 선택 (이상 점수 내림차순)",
                    options=ordered_indices,
                    index=0,
                    format_func=lambda idx: (
                        f"Row {idx} ({inf_res['timestamps'][idx]}) | "
                        f"Score={scores_up[idx]:.4f} | "
                        f"{'이상(Anomaly)' if y_pred_up[idx] == 1 else '정상(Normal)'}"
                    ),
                )

                fig_up, df_up_top = make_top_sensors_fig(
                    sample_sensor_scores=inf_res["sensor_scores"][selected_up_idx],
                    feature_names=inf_res["feature_names"],
                    sample_label=f"Uploaded Row #{selected_up_idx}",
                    sample_score=float(scores_up[selected_up_idx]),
                    top_k=10,
                )
                st.pyplot(fig_up)
                plt.close(fig_up)

                df_up_top["Scaled Input"] = [
                    float(inf_res["X_scaled"][selected_up_idx, fi])
                    for fi in df_up_top["Feature Index"]
                ]
                df_up_top["Reconstructed"] = [
                    float(inf_res["X_recon"][selected_up_idx, fi])
                    for fi in df_up_top["Feature Index"]
                ]
                st.dataframe(
                    df_up_top[
                        [
                            "Rank",
                            "Sensor",
                            "Z-Score (σ)",
                            "Scaled Input",
                            "Reconstructed",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )


if __name__ == "__main__":
    main()
