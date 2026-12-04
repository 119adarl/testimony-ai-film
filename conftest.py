"""Root conftest — registers custom pytest markers and keeps tests offline-safe."""

import os

import pytest

# The image generator lazy-loads Stable Diffusion XL when torch is installed.
# Without this, the first image test would start a multi-gigabyte model
# download from the Hugging Face Hub.  In offline mode the load fails fast
# and the generator falls back to its HTTP / Pillow placeholder path.
# Export HF_HUB_OFFLINE=0 before running pytest to exercise the real model.
os.environ.setdefault("HF_HUB_OFFLINE", "1")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "slow: marks tests as slow (deselect with '-m \"not slow\"')",
    )
    config.addinivalue_line(
        "markers",
        "timeout(seconds): per-test timeout (enforced only if pytest-timeout is installed)",
    )
