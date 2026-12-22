# Image Studio

Image Studio retains the existing programmatic chart-cover renderer and adds a provider interface for optional AI artwork.

## Providers

- `LocalDiffusersProvider` is lazy and uses a model directory already present at `BMI_IMAGE_MODEL_PATH`. It uses local-only loading and never downloads weights automatically. It reports whether PyTorch, Diffusers, the configured model, and CPU/GPU are available.
- `OptionalHttpImageProvider` is enabled only when `BMI_IMAGE_PROVIDER_URL` points to an HTTPS endpoint or a loopback host. An optional `BMI_IMAGE_PROVIDER_KEY` is sent as a bearer token. The adapter accepts a base64 PNG response; the provider must be explicitly selected/configured by the operator.
- The existing Pillow-based chart/infographic rendering is independent of both AI providers.

`GET /api/image-studio/providers` reports live availability. `POST /api/image-studio/generate` accepts the seven supported editorial types. If a chart symbol is supplied, market facts and the linked chart are overlaid by Pillow after image generation. The generation prompt prohibits market figures, chart axes, or text in the generated artwork; any displayed prices and indicators come only from the Binance report. Without a linked market report, the visual is marked as illustration-only.

No PyTorch/Diffusers model or GPU runtime was installed in the inspected environment. Therefore local AI generation is unavailable until a compatible local model and dependencies are deliberately supplied. No paid API key or external provider is assumed.
