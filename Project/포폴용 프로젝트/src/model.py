"""Symmetric Autoencoder model for UCI SECOM anomaly detection."""

from __future__ import annotations

import torch
from torch import nn


class Autoencoder(nn.Module):
    """Symmetric deep Autoencoder with BatchNorm, LeakyReLU, and Dropout."""

    def __init__(
        self,
        input_dim: int,
        latent_dim: int = 16,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if input_dim <= 0:
            raise ValueError("input_dim must be a positive integer.")
        if latent_dim <= 0:
            raise ValueError("latent_dim must be a positive integer.")

        self.input_dim = int(input_dim)
        self.latent_dim = int(latent_dim)
        self.dropout = float(dropout)

        self.encoder = nn.Sequential(
            nn.Linear(self.input_dim, 128),
            nn.BatchNorm1d(128),
            nn.LeakyReLU(0.2, inplace=True),
            nn.Dropout(self.dropout),
            nn.Linear(128, 64),
            nn.BatchNorm1d(64),
            nn.LeakyReLU(0.2, inplace=True),
            nn.Dropout(self.dropout),
            nn.Linear(64, self.latent_dim),
        )

        self.decoder = nn.Sequential(
            nn.Linear(self.latent_dim, 64),
            nn.BatchNorm1d(64),
            nn.LeakyReLU(0.2, inplace=True),
            nn.Dropout(self.dropout),
            nn.Linear(64, 128),
            nn.BatchNorm1d(128),
            nn.LeakyReLU(0.2, inplace=True),
            nn.Dropout(self.dropout),
            nn.Linear(128, self.input_dim),
        )

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        """Project input tensor into the latent bottleneck space."""
        return self.encoder(x)

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        """Reconstruct input space from latent representation."""
        return self.decoder(z)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Encode and decode input tensor."""
        z = self.encode(x)
        return self.decode(z)
