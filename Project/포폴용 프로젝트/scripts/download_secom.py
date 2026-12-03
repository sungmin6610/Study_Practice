"""Download the UCI SECOM dataset (id=179) and save it as data/uci-secom.csv."""

from pathlib import Path

from ucimlrepo import fetch_ucirepo


def download_secom(output_path: Path) -> None:
    """Fetch UCI SECOM dataset, rename label column to Pass/Fail, and save CSV."""
    secom = fetch_ucirepo(id=179)
    if secom.data.original is None:
        raise RuntimeError("Fetched SECOM dataset has no 'original' DataFrame.")

    df = secom.data.original.copy()
    if "class" not in df.columns:
        raise RuntimeError("Expected label column 'class' was not found in SECOM dataset.")

    df = df.rename(columns={"class": "Pass/Fail"})
    feature_cols = [col for col in df.columns if col != "Pass/Fail"]
    df = df[feature_cols + ["Pass/Fail"]]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False)

    print(f"Saved: {output_path}")
    print(f"Shape: {df.shape}")
    print(f"First 5 columns: {list(df.columns[:5])}")
    print(f"Last 5 columns: {list(df.columns[-5:])}")
    print("Pass/Fail distribution:")
    print(df["Pass/Fail"].value_counts(dropna=False))


def main() -> None:
    project_root = Path(__file__).resolve().parent.parent
    output_path = project_root / "data" / "uci-secom.csv"
    download_secom(output_path)


if __name__ == "__main__":
    main()
