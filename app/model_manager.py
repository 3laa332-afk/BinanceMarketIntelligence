from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

from app.model_config import ModelConfig, ModelState, ModelStatus

logger = logging.getLogger(__name__)


class ModelManager:
    """Manages image-generation models: registration, availability, loading, unloading.

    Models are loaded on demand and unloaded when no longer needed to free memory.
    No model is downloaded implicitly; availability is checked explicitly.
    """

    def __init__(self) -> None:
        self._configs: dict[str, ModelConfig] = {}
        self._statuses: dict[str, ModelStatus] = {}
        self._loaded_pipelines: dict[str, Any] = {}
        self._lock = None  # set lazily to avoid async dependency at import time

    # ------------------------------------------------------------------ config

    def register_model(self, config: ModelConfig) -> None:
        self._configs[config.model_id] = config
        self._statuses[config.model_id] = ModelStatus(
            model_id=config.model_id,
            state=ModelState.NOT_CONFIGURED,
        )
        logger.info("image_model_registered", extra={"model_id": config.model_id})

    def get_config(self, model_id: str) -> ModelConfig | None:
        return self._configs.get(model_id)

    def list_configs(self) -> dict[str, ModelConfig]:
        return dict(self._configs)

    # ---------------------------------------------------------------- availability

    def check_availability(self, model_id: str) -> ModelStatus:
        """Check whether a model can be loaded on this device without downloading."""
        config = self._configs.get(model_id)
        if config is None:
            return ModelStatus(model_id=model_id, state=ModelState.NOT_CONFIGURED,
                               reason="model_not_registered")

        status = self._statuses.get(model_id)
        if status is None:
            status = ModelStatus(model_id=model_id, state=ModelState.NOT_CONFIGURED)
            self._statuses[model_id] = status

        # Already terminal?
        if status.state in {ModelState.READY, ModelState.FAILED, ModelState.NOT_AVAILABLE}:
            return status

        status.state = ModelState.CHECKING
        status.reason = None
        status.load_error = None

        try:
            self._probe_model(config, status)
        except Exception as exc:
            status.state = ModelState.FAILED
            status.load_error = f"{type(exc).__name__}: {exc}"
            status.reason = status.load_error
            logger.exception("image_model_availability_check_failed", extra={"model_id": model_id})

        return status

    def _probe_model(self, config: ModelConfig, status: ModelStatus) -> None:
        import torch

        # Device check
        if config.device == "cuda" and not torch.cuda.is_available():
            status.state = ModelState.NOT_AVAILABLE
            status.reason = "cuda_requested_but_not_available"
            return
        if config.device == "cpu" and torch.cuda.is_available():
            # CPU is fine even when CUDA exists; note it.
            pass

        # Local path check
        if config.local_path:
            from pathlib import Path
            p = Path(config.local_path).expanduser()
            if not p.is_dir():
                status.state = ModelState.NOT_AVAILABLE
                status.reason = f"local_model_path_missing:{p}"
                return

        # Memory check (rough)
        try:
            import psutil  # type: ignore
            ram_gb = psutil.virtual_memory().total / (1024 ** 3)
            if ram_gb < config.min_ram_gb:
                status.state = ModelState.NOT_AVAILABLE
                status.reason = f"insufficient_ram:{ram_gb:.1f}gb_<{config.min_ram_gb}gb"
                return
        except ImportError:
            pass

        if config.device == "cuda" and torch.cuda.is_available():
            vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
            if vram_gb < config.max_vram_gb:
                status.state = ModelState.NOT_AVAILABLE
                status.reason = f"insufficient_vram:{vram_gb:.1f}gb_<{config.max_vram_gb}gb"
                return

        status.state = ModelState.READY
        status.reason = "model_available_for_loading"

    # ---------------------------------------------------------------- load / unload

    def load_model(self, model_id: str) -> ModelStatus:
        """Load a model into memory on demand. Returns the resulting status."""
        config = self._configs.get(model_id)
        if config is None:
            return ModelStatus(model_id=model_id, state=ModelState.NOT_CONFIGURED,
                               reason="model_not_registered")

        status = self._statuses.get(model_id) or ModelStatus(model_id=model_id,
                                                              state=ModelState.NOT_CONFIGURED)
        if status.state == ModelState.READY and model_id in self._loaded_pipelines:
            return status

        status.state = ModelState.LOADING
        status.reason = None
        status.load_error = None
        t0 = time.monotonic()

        try:
            pipeline = self._load_pipeline(config)
            self._loaded_pipelines[model_id] = pipeline
            status.state = ModelState.READY
            status.loaded_at = datetime.now(UTC).isoformat()
            status.last_generation_seconds = round(time.monotonic() - t0, 2)
            logger.info("image_model_loaded", extra={"model_id": model_id,
                                                      "load_seconds": status.last_generation_seconds})
        except Exception as exc:
            status.state = ModelState.FAILED
            status.load_error = f"{type(exc).__name__}: {exc}"
            status.reason = status.load_error
            logger.exception("image_model_load_failed", extra={"model_id": model_id})

        return status

    def _load_pipeline(self, config: ModelConfig) -> Any:
        import torch
        from diffusers import DiffusionPipeline

        kwargs: dict[str, Any] = {
            "torch_dtype": getattr(torch, config.torch_dtype, torch.float32),
            "use_safetensors": True,
        }
        if config.local_path:
            pipeline = DiffusionPipeline.from_pretrained(
                config.local_path, local_files_only=True, **kwargs
            )
        else:
            pipeline = DiffusionPipeline.from_pretrained(config.model_id, **kwargs)

        pipeline = pipeline.to(config.device)
        # Enable memory-efficient attention on CPU where supported.
        try:
            pipeline.enable_attention_slicing()
        except Exception as exc:  # noqa: BLE001
            logger.debug("enable_attention_slicing_failed", extra={"error": str(exc)})
        return pipeline

    def unload_model(self, model_id: str) -> None:
        self._loaded_pipelines.pop(model_id, None)
        status = self._statuses.get(model_id)
        if status:
            status.state = ModelState.NOT_CONFIGURED
            status.loaded_at = None
        try:
            import gc

            import torch
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("unload_model_cleanup_failed", extra={"error": str(exc)})
        logger.info("image_model_unloaded", extra={"model_id": model_id})

    def unload_all(self) -> None:
        for model_id in list(self._loaded_pipelines.keys()):
            self.unload_model(model_id)

    # ---------------------------------------------------------------- generation

    def generate(
        self,
        model_id: str,
        prompt: str,
        *,
        width: int | None = None,
        height: int | None = None,
        num_inference_steps: int | None = None,
        negative_prompt: str | None = None,
    ) -> tuple[str, bytes, dict[str, Any]]:
        """Generate an image with the specified model.

        Returns (provider_name, image_bytes, metadata).
        Raises RuntimeError if the model is not available or generation fails.
        """
        config = self._configs.get(model_id)
        if config is None:
            raise RuntimeError("model_not_registered")

        status = self.check_availability(model_id)
        if status.state != ModelState.READY:
            raise RuntimeError(f"model_not_available:{status.reason or 'unknown'}")

        # Load if not already loaded
        if model_id not in self._loaded_pipelines:
            load_status = self.load_model(model_id)
            if load_status.state != ModelState.READY:
                raise RuntimeError(f"model_load_failed:{load_status.load_error or 'unknown'}")

        pipeline = self._loaded_pipelines[model_id]
        w = width or config.width
        h = height or config.height
        steps = num_inference_steps or config.num_inference_steps

        t0 = time.monotonic()
        try:
            result = pipeline(
                prompt=prompt,
                negative_prompt=negative_prompt,
                width=w,
                height=h,
                num_inference_steps=steps,
            )
            image = result.images[0]
        except Exception as exc:
            raise RuntimeError(f"generation_failed:{type(exc).__name__}:{exc}") from exc

        gen_seconds = round(time.monotonic() - t0, 2)

        import io
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        image_bytes = buf.getvalue()

        # Update status
        status = self._statuses[model_id]
        status.last_generation_at = datetime.now(UTC).isoformat()
        status.generation_count += 1
        status.last_generation_seconds = gen_seconds

        metadata = {
            "model_id": model_id,
            "model_type": config.model_type,
            "device": config.device,
            "width": w,
            "height": h,
            "num_inference_steps": steps,
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "generation_seconds": gen_seconds,
            "ai_generated": True,
        }
        return "local_diffusers", image_bytes, metadata

    def get_status(self, model_id: str) -> ModelStatus | None:
        return self._statuses.get(model_id)

    def list_statuses(self) -> dict[str, ModelStatus]:
        return dict(self._statuses)

    def close(self) -> None:
        self.unload_all()
