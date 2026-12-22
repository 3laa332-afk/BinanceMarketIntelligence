from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ModelState(str, Enum):
    NOT_CONFIGURED = "not_configured"
    CHECKING = "checking"
    READY = "ready"
    LOADING = "loading"
    FAILED = "failed"
    NOT_AVAILABLE = "not_available"


@dataclass
class ModelConfig:
    """Configuration for a single image-generation model."""

    model_id: str
    model_type: str = "stable-diffusion"
    local_path: str | None = None
    device: str = "cpu"
    torch_dtype: str = "float32"
    max_vram_gb: float = 0.0
    min_ram_gb: float = 4.0
    num_inference_steps: int = 20
    width: int = 512
    height: int = 512
    enabled: bool = True
    requires_auth: bool = False
    api_endpoint: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelStatus:
    """Current status of a managed model."""

    model_id: str
    state: ModelState
    reason: str | None = None
    loaded_at: str | None = None
    load_error: str | None = None
    vram_used_gb: float | None = None
    ram_used_gb: float | None = None
    last_generation_at: str | None = None
    generation_count: int = 0
    last_generation_seconds: float | None = None

