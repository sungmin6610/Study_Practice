"""Preprocessing pipeline for the UCI SECOM semiconductor manufacturing dataset."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_selection import VarianceThreshold
from sklearn.impute import SimpleImputer
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import QuantileTransformer, RobustScaler

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_PATH = PROJECT_ROOT / "data" / "uci-secom.csv"
DEFAULT_PREPROCESSOR_PATH = PROJECT_ROOT / "artifacts" / "preprocessor.joblib"

LABEL_COL = "Pass/Fail"
TIME_COL_CANDIDATES = {"time", "timestamp"}


def transform_with_preprocessor(
    X_df: pd.DataFrame,
    preprocessor: dict[str, Any],
) -> np.ndarray:
    """Apply a fitted preprocessor dictionary to a raw feature DataFrame."""
    kept_cols = preprocessor["kept_after_missing_cols"]
    missing_required = [col for col in kept_cols if col not in X_df.columns]
    if missing_required:
        preview = ", ".join(missing_required[:5])
        raise ValueError(
            f"업로드된 데이터에 필수 센서 컬럼 {len(missing_required)}개가 누락되었습니다 "
            f"(예: {preview}). UCI SECOM 형식의 센서 컬럼이 필요합니다."
        )

    X_subset = X_df[kept_cols]
    X_imputed = preprocessor["imputer"].transform(X_subset)
    X_selected = preprocessor["selector"].transform(X_imputed)
    X_scaled = preprocessor["scaler"].transform(X_selected)
    clip_value = preprocessor.get("clip_value")
    if clip_value is not None:
        X_scaled = np.clip(X_scaled, -float(clip_value), float(clip_value))
    return np.asarray(X_scaled, dtype=np.float32)


def load_preprocessor(
    artifact_path: str | Path = DEFAULT_PREPROCESSOR_PATH,
) -> dict[str, Any]:
    """Load the saved preprocessing pipeline dictionary from disk."""
    return joblib.load(Path(artifact_path))


def _parse_timestamps(df: pd.DataFrame, time_cols: list[str]) -> pd.Series | None:
    """Parse the first available timestamp column into pandas datetimes."""
    if not time_cols:
        return None
    raw_series = df[time_cols[0]]
    parsed = pd.to_datetime(raw_series, format="mixed", dayfirst=True, errors="coerce")
    if parsed.isna().any():
        parsed = pd.to_datetime(raw_series, errors="coerce")
    return parsed


def preprocess_data(
    data_path: str | Path = DEFAULT_DATA_PATH,
    artifact_path: str | Path = DEFAULT_PREPROCESSOR_PATH,
    missing_threshold: float = 0.5,
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_normal_ratio: float = 0.15,
    scaler_type: str = "quantile",
    clip_value: float | None = 5.0,
    split_mode: str = "random",
    random_state: int = 42,
    save_artifact: bool = True,
) -> dict[str, Any]:
    """Load UCI SECOM CSV, split leak-free ('random' or 'time'), fit on Train only."""
    if not np.isclose(train_ratio + val_ratio + test_normal_ratio, 1.0):
        raise ValueError(
            "train_ratio + val_ratio + test_normal_ratio must sum to 1.0."
        )
    if scaler_type not in {"quantile", "robust"}:
        raise ValueError("scaler_type must be 'quantile' or 'robust'.")
    if split_mode not in {"random", "time"}:
        raise ValueError("split_mode must be 'random' or 'time'.")

    df_raw = pd.read_csv(Path(data_path))

    dropped_time_cols = [
        col for col in df_raw.columns if col.lower() in TIME_COL_CANDIDATES
    ]
    parsed_ts = _parse_timestamps(df_raw, dropped_time_cols)

    if LABEL_COL not in df_raw.columns:
        raise ValueError(f"Expected label column '{LABEL_COL}' not found in dataset.")

    y_mapped = df_raw[LABEL_COL].map({-1: 0, 1: 1})
    if y_mapped.isna().any():
        unexpected = df_raw.loc[y_mapped.isna(), LABEL_COL].unique().tolist()
        raise ValueError(f"Unexpected label values in '{LABEL_COL}': {unexpected}")

    if split_mode == "time":
        if parsed_ts is None or parsed_ts.isna().any():
            raise ValueError("split_mode='time' requires a valid timestamp column without NaTs.")

        order = np.argsort(parsed_ts.to_numpy())
        df_raw = df_raw.iloc[order].reset_index(drop=True)
        parsed_ts = parsed_ts.iloc[order].reset_index(drop=True)
        y = df_raw[LABEL_COL].map({-1: 0, 1: 1}).to_numpy(dtype=np.int64)
        X = df_raw.drop(columns=dropped_time_cols + [LABEL_COL])

        n_total = len(df_raw)
        i1 = int(n_total * train_ratio)
        i2 = int(n_total * (train_ratio + val_ratio))

        train_df_slice = X.iloc[:i1]
        val_df_slice = X.iloc[i1:i2]
        y_train_slice = y[:i1]
        y_val_slice = y[i1:i2]

        # Train & Val contain ONLY normal samples from past/middle periods
        X_train_df = train_df_slice.loc[y_train_slice == 0]
        X_val_df = val_df_slice.loc[y_val_slice == 0]

        # Test contains ALL future samples (normal + anomaly) in chronological order
        X_test_df = X.iloc[i2:].reset_index(drop=True)
        raw_test_df = df_raw.iloc[i2:].reset_index(drop=True)
        y_train = np.zeros(len(X_train_df), dtype=np.int64)
        y_val = np.zeros(len(X_val_df), dtype=np.int64)
        y_test = y[i2:].astype(np.int64)
        test_timestamps = [ts.isoformat() for ts in parsed_ts.iloc[i2:]]
    else:
        y = y_mapped.to_numpy(dtype=np.int64)
        X = df_raw.drop(columns=dropped_time_cols + [LABEL_COL])

        normal_mask = y == 0
        X_normal = X.loc[normal_mask]
        X_anomaly = X.loc[~normal_mask]
        raw_normal = df_raw.loc[normal_mask]
        raw_anomaly = df_raw.loc[~normal_mask]

        temp_ratio = val_ratio + test_normal_ratio
        X_train_df, X_temp_df, _, raw_temp = train_test_split(
            X_normal,
            raw_normal,
            test_size=temp_ratio,
            random_state=random_state,
        )
        X_val_df, X_test_normal_df, _, raw_test_normal = train_test_split(
            X_temp_df,
            raw_temp,
            test_size=test_normal_ratio / temp_ratio,
            random_state=random_state,
        )

        X_test_df = pd.concat([X_test_normal_df, X_anomaly], axis=0, ignore_index=True)
        raw_test_df = pd.concat([raw_test_normal, raw_anomaly], axis=0, ignore_index=True)

        y_train = np.zeros(len(X_train_df), dtype=np.int64)
        y_val = np.zeros(len(X_val_df), dtype=np.int64)
        y_test = np.concatenate(
            [
                np.zeros(len(X_test_normal_df), dtype=np.int64),
                np.ones(len(X_anomaly), dtype=np.int64),
            ]
        )
        if dropped_time_cols:
            ts_test_parsed = _parse_timestamps(raw_test_df, dropped_time_cols)
            test_timestamps = (
                [ts.isoformat() if pd.notna(ts) else "" for ts in ts_test_parsed]
                if ts_test_parsed is not None
                else None
            )
        else:
            test_timestamps = None

    # Fit all preprocessing steps strictly on X_train_df
    missing_ratios = X_train_df.isna().mean()
    dropped_missing_cols = missing_ratios[
        missing_ratios >= missing_threshold
    ].index.tolist()
    kept_after_missing_cols = [
        col for col in X_train_df.columns if col not in dropped_missing_cols
    ]

    X_train_filtered = X_train_df[kept_after_missing_cols]

    imputer = SimpleImputer(strategy="median")
    X_train_imputed = imputer.fit_transform(X_train_filtered)

    selector = VarianceThreshold(threshold=0.0)
    X_train_selected = selector.fit_transform(X_train_imputed)

    support_mask = selector.get_support()
    selected_feature_names = [
        col for col, keep in zip(kept_after_missing_cols, support_mask) if keep
    ]
    dropped_constant_cols = [
        col for col, keep in zip(kept_after_missing_cols, support_mask) if not keep
    ]

    if scaler_type == "quantile":
        scaler = QuantileTransformer(
            n_quantiles=min(200, len(X_train_selected)),
            output_distribution="normal",
            random_state=random_state,
        )
        effective_clip = clip_value
    else:
        scaler = RobustScaler()
        effective_clip = None

    scaler.fit(X_train_selected)

    preprocessor: dict[str, Any] = {
        "dropped_time_cols": dropped_time_cols,
        "dropped_missing_cols": dropped_missing_cols,
        "dropped_constant_cols": dropped_constant_cols,
        "kept_after_missing_cols": kept_after_missing_cols,
        "selected_feature_names": selected_feature_names,
        "imputer": imputer,
        "selector": selector,
        "scaler": scaler,
        "scaler_type": scaler_type,
        "clip_value": effective_clip,
        "split_mode": split_mode,
        "missing_threshold": missing_threshold,
        "random_state": random_state,
    }

    X_train = transform_with_preprocessor(X_train_df, preprocessor)
    X_val = transform_with_preprocessor(X_val_df, preprocessor)
    X_test = transform_with_preprocessor(X_test_df, preprocessor)

    if save_artifact:
        out_path = Path(artifact_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(preprocessor, out_path)

    return {
        "X_train": X_train,
        "y_train": y_train,
        "X_val": X_val,
        "y_val": y_val,
        "X_test": X_test,
        "y_test": y_test,
        "feature_names": selected_feature_names,
        "preprocessor": preprocessor,
        "raw_feature_count": X.shape[1],
        "raw_test_df": raw_test_df,
        "test_timestamps": test_timestamps,
    }


if __name__ == "__main__":
    result = preprocess_data()
    prep = result["preprocessor"]

    print("=== UCI SECOM Preprocessing Summary ===")
    print(f"Split mode                   : {prep['split_mode']}")
    print(f"Dropped time columns         : {prep['dropped_time_cols']}")
    print(f"Raw sensor feature count     : {result['raw_feature_count']}")
    print(
        f"Dropped missing (>= {prep['missing_threshold']:.0%})     : "
        f"{len(prep['dropped_missing_cols'])}"
    )
    print(
        f"Dropped zero-variance cols   : {len(prep['dropped_constant_cols'])}"
    )
    print(f"Final remaining feature count: {len(result['feature_names'])}")
    print(
        f"Scaler / Clip                : {prep['scaler_type']} / {prep['clip_value']}"
    )
    print(f"X_train shape                : {result['X_train'].shape}")
    print(f"X_val shape                  : {result['X_val'].shape}")
    print(f"X_test shape                 : {result['X_test'].shape}")
    print(
        f"y_test counts                : "
        f"normal={(result['y_test'] == 0).sum()}, "
        f"anomaly={(result['y_test'] == 1).sum()}"
    )
    print(f"Saved preprocessor artifact  : {DEFAULT_PREPROCESSOR_PATH}")
