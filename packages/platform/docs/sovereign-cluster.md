# Sovereign Forge — Training + Inference Mesh

Sovereign Forge is the opt-in training pipeline built into ProjectDavid. It turns
spare GPU hardware into a private fine-tuning and inference cluster — your data
stays on your machines, the models you train run on your hardware, and the
resulting endpoints are served through the same API surface as any other inference
provider in the stack.

## Requirements

- NVIDIA GPU with drivers installed
- [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html)
- HuggingFace token for gated model downloads (optional but recommended)

## Starting the training stack

```bash
# Training pipeline + Ray cluster only
pdavid --mode up --training

# Training pipeline + static vLLM inference server
pdavid --mode up --training --vllm

# Full sovereign stack — Ollama + vLLM + training pipeline
pdavid --mode up --gpu --training
```

Adding `--training` to a running stack is safe. Docker Compose merges the overlay
and only starts the new services — existing containers are untouched.

## What gets added

| Service | Port | Purpose |
|---|---|---|
| `training-api` | `9001` | REST API for datasets, training jobs, and model registry |
| `training-worker` | — | GPU worker that runs the training jobs of the queue |
| `inference-worker` | — | Ray head node; serves deployed models with Ray Serve |
| Ray dashboard | `8265` | Cluster visibility — http://localhost:8265, on this host only |
| Ray client | `10001` | Ray client protocol, on this host only |

Ray and Ray Serve ask their callers for no credential: the compose files publish them on
127.0.0.1. Reach the dashboard from another host with `ssh -L 8265:127.0.0.1:8265 <host>`.

Activated models are served by the `inference-worker` with Ray Serve, independent of the static
`--vllm` service. No container of the stack uses the Docker socket, and the training and
inference services receive only the settings that they read: add one of your own, such as a
proxy, in a compose override file.

## Configuration

On first run with `--training`, the orchestrator injects any missing variables
into your existing `.env` without touching secrets or other values:

```
TRAINING_PROFILE=laptop     # laptop | standard | high_end
RAY_ADDRESS=                # blank = head node; set to ray://<ip>:10001 to join
RAY_DASHBOARD_PORT=8265
```

Update them at any time:

```bash
pdavid configure --set TRAINING_PROFILE=standard
pdavid configure --set HF_TOKEN=hf_abc123
```

## Scaling out — adding a second GPU node

On any machine with a GPU and the NVIDIA Container Toolkit:

The head's Ray ports are not published to the network, so a node joins over a private overlay
(Tailscale, `TAILSCALE_AUTH_KEY`) or over a private network whose address the head names in
`RAY_BIND_ADDRESS`.

1. Run on the new node:
   ```bash
   pdavid worker --join <head_ip>
   ```

It starts an inference worker that joins the head's Ray cluster, so cluster capacity increases
immediately. No code changes required.

## Activating a model for inference

Once the training stack is running, use the ProjectDavid SDK:

```python
import projectdavid as pd

client = pd.Client()

# Deploy a base model (single GPU)
client.models.activate_base("unsloth/qwen2.5-1.5b-instruct-unsloth-bnb-4bit")

# Deploy across multiple GPUs (tensor parallelism)
client.models.activate_base(
    "unsloth/Qwen2.5-7B-Instruct",
    tensor_parallel_size=4
)

# Deploy a fine-tuned LoRA adapter
client.models.activate("ftm_abc123")
```

The deployment is scheduled by Ray and served by Ray Serve on the inference worker,
and the InferenceResolver routes requests to the correct endpoint automatically.
