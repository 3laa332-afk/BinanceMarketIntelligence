"""Optional, lazy image-generation backends. No model is downloaded implicitly."""
from __future__ import annotations

import base64
import importlib.util
import io
import os
import shutil
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

import httpx
from PIL import Image


class ImageProvider(Protocol):
    name: str

    def status(self) -> dict:
        ...

    def generate(self, prompt: str, *, width: int, height: int) -> bytes:
        ...


class LocalDiffusersProvider:
    """Runs a previously installed Diffusers model from a local folder only."""
    name = "local_diffusers"

    def __init__(self, model_path: str | None = None) -> None:
        configured = model_path if model_path is not None else os.getenv("BMI_IMAGE_MODEL_PATH", "")
        self.model_path = Path(configured).expanduser() if configured else Path()
        self._configured = bool(configured)
        self._pipeline = None
        self._device = "cpu"

    def status(self) -> dict:
        model_exists = self._configured and self.model_path.is_dir()
        installed = all(importlib.util.find_spec(name) for name in ("torch", "diffusers"))
        disk_free = shutil.disk_usage(self.model_path if model_exists else Path.cwd()).free
        return {"name": self.name, "available": bool(model_exists and installed),
                "reason": None if model_exists and installed else
                    "local_model_path_or_torch_diffusers_missing",
                "model_path_configured": model_exists, "dependencies_installed": installed,
                "free_disk_gb": round(disk_free / 1024**3, 2), "network_downloads": False,
                "device": self._device if self._pipeline else "not_loaded"}

    def _load(self):
        status = self.status()
        if not status["available"]:
            raise RuntimeError("local_image_provider_unavailable")
        if self._pipeline is None:
            import torch
            from diffusers import DiffusionPipeline

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            dtype = torch.float16 if self._device == "cuda" else torch.float32
            self._pipeline = DiffusionPipeline.from_pretrained(
                str(self.model_path), local_files_only=True, torch_dtype=dtype,
                use_safetensors=True,
            )
            self._pipeline.to(self._device)
        return self._pipeline

    def generate(self, prompt: str, *, width: int, height: int) -> bytes:
        pipeline = self._load()
        result = pipeline(prompt=prompt, width=width, height=height, num_inference_steps=24)
        image = result.images[0].convert("RGB")
        output = io.BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()


class OptionalHttpImageProvider:
    """Adapter for an explicitly configured HTTP provider, including local servers."""
    name = "configured_http"

    def __init__(self, endpoint: str | None = None, api_key: str | None = None) -> None:
        self.endpoint = (endpoint or os.getenv("BMI_IMAGE_PROVIDER_URL", "")).strip()
        self.api_key = api_key or os.getenv("BMI_IMAGE_PROVIDER_KEY", "")

    def status(self) -> dict:
        parsed = urlparse(self.endpoint)
        safe_scheme = bool(
            parsed.hostname and not parsed.username and not parsed.password
            and (parsed.scheme == "https" or (
                parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            ))
        )
        return {"name": self.name, "available": bool(self.endpoint and safe_scheme),
                "reason": None if self.endpoint and safe_scheme else "provider_endpoint_not_configured_or_unsafe",
                "api_key_configured": bool(self.api_key), "network_downloads": False}

    def generate(self, prompt: str, *, width: int, height: int) -> bytes:
        status = self.status()
        if not status["available"]:
            raise RuntimeError("http_image_provider_unavailable")
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

        if "api.cloudflare.com" in self.endpoint:
            if "flux-1-schnell" in self.endpoint:
                json_payload: dict[str, object] = {"prompt": prompt, "steps": 4}
            else:
                req_width, req_height = width, height
                if max(width, height) > 1024:
                    scale = 1024 / max(width, height)
                    req_width = max(256, int(width * scale) // 8 * 8)
                    req_height = max(256, int(height * scale) // 8 * 8)
                json_payload = {"prompt": prompt, "width": req_width, "height": req_height}
        else:
            json_payload = {
                "prompt": prompt,
                "width": width,
                "height": height,
                "response_format": "b64_json",
            }

        response = httpx.post(
            self.endpoint,
            json=json_payload,
            headers=headers,
            timeout=180,
        )
        response.raise_for_status()

        content_type = response.headers.get("content-type", "").lower()
        if content_type.startswith("image/"):
            raw = response.content
        else:
            payload = response.json()
            result_obj = payload.get("result")
            encoded = (
                payload.get("image_base64")
                or (payload.get("data") or [{}])[0].get("b64_json")
                or (result_obj.get("image") if isinstance(result_obj, dict) else None)
            )
            if not isinstance(encoded, str):
                raise TypeError("image_provider_response_invalid")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except ValueError as exc:
                raise RuntimeError("image_provider_image_invalid") from exc

        try:
            with Image.open(io.BytesIO(raw)) as image:
                image.verify()
        except (ValueError, OSError) as exc:
            raise RuntimeError("image_provider_image_invalid") from exc
        return raw


class ImageProviderManager:
    def __init__(self, providers: list[ImageProvider] | None = None) -> None:
        self.providers = (
            providers if providers is not None
            else [LocalDiffusersProvider(), OptionalHttpImageProvider()]
        )

    def capabilities(self) -> dict:
        providers = [provider.status() for provider in self.providers]
        return {"providers": providers,
                "available": [item["name"] for item in providers if item["available"]],
                "preferred": next((item["name"] for item in providers if item["available"]), None)}

    def generate(self, prompt: str, *, width: int = 1536, height: int = 1024,
                 provider_name: str | None = None) -> tuple[str, bytes]:
        candidates = [p for p in self.providers if (provider_name is None or p.name == provider_name)
                      and p.status()["available"]]
        if not candidates:
            raise RuntimeError("image_provider_unavailable")
        provider = candidates[0]
        return provider.name, provider.generate(prompt, width=width, height=height)
