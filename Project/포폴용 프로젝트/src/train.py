"""Training pipeline for the UCI SECOM Autoencoder anomaly detection model."""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.model import Autoencoder
from src.preprocess import preprocess_data

DEFAULT_MODEL_PATH = PROJECT_ROOT / "artifacts" / "best_ae.pth"
DEFAULT_LOSS_PLOT_PATH = PROJECT_ROOT / "artifacts" / "loss_curve.png"


def set_seed(seed: int = 42) -> None:
    """Fix random seeds for reproducibility."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


class EarlyStopping:
    """Stop training early when validation loss stops improving and retain best state."""

    def __init__(
        self,
        patience: int = 15,
        min_delta: float = 0.0,
    ) -> None:
        self.patience = int(patience)
        self.min_delta = float(min_delta)
        self.best_loss: float = float("inf")
        self.best_epoch: int = 0
        self.best_state_dict: dict[str, torch.Tensor] | None = None
        self.counter: int = 0
        self.early_stop: bool = False

    def step(
        self,
        val_loss: float,
        epoch: int,
        model: Autoencoder,
    ) -> bool:
        """Update early stopping state and snapshot best model weights in memory."""
        if val_loss < self.best_loss - self.min_delta:
            self.best_loss = float(val_loss)
            self.best_epoch = int(epoch)
            self.best_state_dict = {
                k: v.detach().cpu().clone() for k, v in model.state_dict().items()
            }
            self.counter = 0
            return True

        self.counter += 1
        if self.counter >= self.patience:
            self.early_stop = True
        return False


def plot_loss_curve(
    train_losses: list[float],
    val_losses: list[float],
    best_epoch: int,
    loss_type: str = "l1",
    save_path: str | Path = DEFAULT_LOSS_PLOT_PATH,
) -> None:
    """Plot and save Train vs Validation loss curves."""
    out_path = Path(save_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    loss_label = "MAE (L1) Loss" if loss_type == "l1" else "MSE Loss"
    epochs = range(1, len(train_losses) + 1)
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(epochs, train_losses, label=f"Train {loss_label}", linewidth=2.0)
    ax.plot(epochs, val_losses, label=f"Validation {loss_label}", linewidth=2.0)
    if best_epoch > 0:
        ax.axvline(
            best_epoch,
            color="crimson",
            linestyle="--",
            linewidth=1.5,
            label=f"Best Epoch ({best_epoch})",
        )
    ax.set_title(f"UCI SECOM Autoencoder Training & Validation ({loss_label})")
    ax.set_xlabel("Epoch")
    ax.set_ylabel(loss_label)
    ax.grid(True, linestyle=":", alpha=0.6)
    ax.legend()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def _run_epoch(
    model: Autoencoder,
    loader: DataLoader,
    criterion: nn.Module,
    device: torch.device,
    optimizer: torch.optim.Optimizer | None = None,
    grad_clip_norm: float = 1.0,
) -> float:
    """Run one training or evaluation epoch and return sample-weighted mean loss."""
    is_train = optimizer is not None
    model.train(is_train)

    total_loss = 0.0
    total_samples = 0

    with torch.set_grad_enabled(is_train):
        for (batch_x,) in loader:
            batch_x = batch_x.to(device)
            recon = model(batch_x)
            loss = criterion(recon, batch_x)

            if is_train:
                optimizer.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip_norm)
                optimizer.step()

            batch_size = batch_x.size(0)
            total_loss += float(loss.item()) * batch_size
            total_samples += batch_size

    return total_loss / max(total_samples, 1)


def train_autoencoder(
    epochs: int = 200,
    batch_size: int = 32,
    lr: float = 1e-3,
    weight_decay: float = 1e-4,
    patience: int = 15,
    latent_dim: int = 16,
    dropout: float = 0.2,
    grad_clip_norm: float = 1.0,
    scaler_type: str = "quantile",
    loss_type: str = "l1",
    split_mode: str = "random",
    train_ratio: float = 0.70,
    val_ratio: float = 0.15,
    test_normal_ratio: float = 0.15,
    seed: int = 42,
    model_save_path: str | Path | None = DEFAULT_MODEL_PATH,
    plot_save_path: str | Path | None = DEFAULT_LOSS_PLOT_PATH,
    verbose: bool = True,
) -> dict[str, Any]:
    """Train Autoencoder on normal SECOM samples with EarlyStopping and LR scheduling."""
    if loss_type not in {"l1", "mse"}:
        raise ValueError("loss_type must be 'l1' or 'mse'.")
    if scaler_type not in {"quantile", "robust"}:
        raise ValueError("scaler_type must be 'quantile' or 'robust'.")

    set_seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    clip_value = 5.0 if scaler_type == "quantile" else None
    save_prep_artifact = (
        (split_mode == "random")
        and (scaler_type == "quantile")
        and (model_save_path is not None)
    )
    data = preprocess_data(
        train_ratio=train_ratio,
        val_ratio=val_ratio,
        test_normal_ratio=test_normal_ratio,
        scaler_type=scaler_type,
        clip_value=clip_value,
        split_mode=split_mode,
        save_artifact=save_prep_artifact,
    )
    X_train = data["X_train"]
    X_val = data["X_val"]
    input_dim = int(X_train.shape[1])

    train_dataset = TensorDataset(torch.from_numpy(X_train))
    val_dataset = TensorDataset(torch.from_numpy(X_val))

    drop_last = len(train_dataset) % batch_size == 1
    train_loader = DataLoader(
        train_dataset,
        batch_size=batch_size,
        shuffle=True,
        drop_last=drop_last,
    )
    val_loader = DataLoader(
        val_dataset,
        batch_size=batch_size,
        shuffle=False,
    )

    model = Autoencoder(
        input_dim=input_dim,
        latent_dim=latent_dim,
        dropout=dropout,
    ).to(device)

    criterion: nn.Module = nn.L1Loss() if loss_type == "l1" else nn.MSELoss()
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=lr,
        weight_decay=weight_decay,
    )
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
        optimizer,
        mode="min",
        factor=0.5,
        patience=5,
        min_lr=1e-6,
    )
    early_stopping = EarlyStopping(patience=patience)

    train_losses: list[float] = []
    val_losses: list[float] = []

    if verbose:
        print(
            f"Training Autoencoder (scaler={scaler_type}, loss={loss_type}) on "
            f"device={device}, input_dim={input_dim}, "
            f"train_samples={len(X_train)}, val_samples={len(X_val)}"
        )

    for epoch in range(1, epochs + 1):
        train_loss = _run_epoch(
            model=model,
            loader=train_loader,
            criterion=criterion,
            device=device,
            optimizer=optimizer,
            grad_clip_norm=grad_clip_norm,
        )
        val_loss = _run_epoch(
            model=model,
            loader=val_loader,
            criterion=criterion,
            device=device,
            optimizer=None,
        )

        if not (np.isfinite(train_loss) and np.isfinite(val_loss)):
            raise RuntimeError(
                f"Non-finite loss detected at epoch {epoch}: "
                f"train_loss={train_loss}, val_loss={val_loss}"
            )

        train_losses.append(train_loss)
        val_losses.append(val_loss)

        scheduler.step(val_loss)
        improved = early_stopping.step(val_loss, epoch, model)
        current_lr = optimizer.param_groups[0]["lr"]

        if verbose and (
            epoch == 1 or epoch % 10 == 0 or improved or early_stopping.early_stop
        ):
            status = " *" if improved else ""
            print(
                f"Epoch {epoch:03d}/{epochs:03d} | "
                f"Train Loss: {train_loss:.6f} | "
                f"Val Loss: {val_loss:.6f} | "
                f"LR: {current_lr:.2e}{status}"
            )

        if early_stopping.early_stop:
            if verbose:
                print(
                    f"Early stopping triggered at epoch {epoch} "
                    f"(best epoch: {early_stopping.best_epoch}, "
                    f"best val loss: {early_stopping.best_loss:.6f})."
                )
            break

    # Restore best weights and compute per-sensor error normalization stats on Train ONLY
    if early_stopping.best_state_dict is not None:
        model.load_state_dict(early_stopping.best_state_dict)
    model.eval()

    with torch.no_grad():
        train_t = torch.from_numpy(X_train).to(device)
        train_recon = model(train_t).cpu().numpy()

    if loss_type == "l1":
        train_err = np.abs(train_recon - X_train)
    else:
        train_err = (train_recon - X_train) ** 2

    sensor_err_mean = [float(v) for v in train_err.mean(axis=0)]
    sensor_err_std = [float(v) for v in (train_err.std(axis=0) + 1e-6)]

    checkpoint: dict[str, Any] = {
        "model_state_dict": {
            k: v.detach().cpu() for k, v in model.state_dict().items()
        },
        "input_dim": int(model.input_dim),
        "latent_dim": int(model.latent_dim),
        "dropout": float(model.dropout),
        "scaler_type": str(scaler_type),
        "loss_type": str(loss_type),
        "best_val_loss": float(early_stopping.best_loss),
        "best_epoch": int(early_stopping.best_epoch),
        "sensor_err_mean": sensor_err_mean,
        "sensor_err_std": sensor_err_std,
    }

    if model_save_path is not None:
        out_model = Path(model_save_path)
        out_model.parent.mkdir(parents=True, exist_ok=True)
        torch.save(checkpoint, out_model)

    if plot_save_path is not None:
        plot_loss_curve(
            train_losses=train_losses,
            val_losses=val_losses,
            best_epoch=early_stopping.best_epoch,
            loss_type=loss_type,
            save_path=plot_save_path,
        )

    return {
        "device": str(device),
        "input_dim": input_dim,
        "scaler_type": scaler_type,
        "loss_type": loss_type,
        "epochs_trained": len(train_losses),
        "best_epoch": early_stopping.best_epoch,
        "best_val_loss": early_stopping.best_loss,
        "final_train_loss": train_losses[-1],
        "final_val_loss": val_losses[-1],
        "model_path": str(model_save_path) if model_save_path is not None else None,
        "plot_path": str(plot_save_path) if plot_save_path is not None else None,
        "model": model,
        "checkpoint": checkpoint,
    }


if __name__ == "__main__":
    summary = train_autoencoder()
    print("\n=== Training Complete ===")
    for key, value in summary.items():
        if key not in {"model", "checkpoint"}:
            print(f"{key}: {value}")
