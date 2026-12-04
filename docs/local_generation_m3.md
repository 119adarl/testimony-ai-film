# Local Generation Optimisation for Apple M3 Pro

This document provides guidance for running parts of the film
generation pipeline locally on an Apple M3 Pro chip.  While cloud
services offer the highest‑quality models, local generation can
reduce cost and latency during development and for internal
preview versions.

## Models to Run Locally vs via API

| Component          | Run Locally on M3 Pro                         | Use Cloud API                                          |
|--------------------|-----------------------------------------------|--------------------------------------------------------|
| **LLM planning**   | Use lighter open‑source models like Llama 3, Mistral or Phi‑3 for initial drafts; they run on CPU or GPU via the [`transformers`](https://github.com/huggingface/transformers) library. | For final planning, call Claude or GPT‑4 via API for higher quality and nuance.  Cache results to minimise calls. |
| **Image generation** | Run Stable Diffusion 1.5/2.1 or SDXL base models using the **Diffusers** library with Apple Silicon support (`torch.device('mps')`).  Apply LoRA fine‑tunes locally if available. | Use paid APIs (e.g. DALL‑E, Stability AI) to generate high‑resolution, style‑consistent images if the local model cannot achieve the desired quality. |
| **TTS**            | Use open‑source TTS engines like **Coqui TTS** or **eSpeak NG** for drafts and internal review.  They can run on the CPU without a GPU. | Use premium voices from providers like ElevenLabs or Amazon Polly for final narration. |
| **Rendering**      | Always local.  FFmpeg is installed and runs efficiently on the M3 Pro. | N/A |

## Memory Constraints

The M3 Pro typically has 18–36 GB of unified memory.  Running
diffusion models at high resolutions (e.g. 1024×1024) may consume
8–16 GB of memory.  To avoid swapping:

1. Use `torch.float16` precision on the `mps` device when loading
   models with Diffusers.
2. Generate images at a moderate resolution (512×512 or 768×768) and
   upscale using a lightweight upscaler (e.g. `diffusers.ImagePipeline`
   with `upscale=True`).
3. Use sequential generation rather than batching to keep memory
   footprint low.
4. If memory is tight, offload the model to CPU for non‑performance
   critical tasks or use `fp32` with smaller sub‑models.

## Quantisation and Performance

Quantising models to 8‑bit or 4‑bit can dramatically reduce memory
usage.  Tools like **bitsandbytes** and **auto‑GPTQ** allow loading
LLMs in 4‑bit on Apple Silicon.  For diffusion models, use
weight‑only quantisation where supported.  Keep in mind that
quantisation may slightly degrade image quality or text generation
accuracy.

To tune performance:

* Set environment variable `PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0` to
  allow more memory usage on MPS.
* Use `torch.backends.cuda.matmul.allow_tf32 = True` (where applicable)
  to enable faster matrix multiplies.
* Monitor CPU/GPU utilisation with `Activity Monitor` and adjust
  concurrency accordingly.

## Best Image Resolution Trade‑off

For the documentary style targeted by this project, 512×512 or
576×704 images are often sufficient, especially when a Ken Burns
effect is applied.  Generating at 768×768 yields better detail but
uses more memory.  As a rule of thumb:

- **Draft/previews** – 512×512, half precision, 1–2 steps fewer.
- **Final versions** – 768×768, full 50–60 inference steps.
  Upscale to 1920×1080 with a GAN upscaler if required for HD
  output.

By following these guidelines, you can leverage the M3 Pro for
development and iterative work, falling back to cloud providers when
final quality or scale demands it.
