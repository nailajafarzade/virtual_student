---
title: Virtual Student AI Service
sdk: docker
app_port: 7860
---

# Running the AI service locally

Spring Boot calls `http://localhost:8000/internal/child-turn`. The frontend calls
Spring Boot at `VITE_API_BASE_URL` (currently `http://localhost:8080`); it does not
call FastAPI directly. Run all services together for AI interactions to work.

From this directory in PowerShell, using the existing virtual environment:

```powershell
# Ollama must be running, with the configured model installed.
ollama list
# If llama3.2:3b is missing: ollama pull llama3.2:3b
# CPU inference works around the confirmed CUDA crash on this Windows machine.
$env:OLLAMA_NUM_GPU = '0'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Keep the process running. On first startup Whisper may download its model before
FastAPI accepts requests. Use the dependencies in `requirements.txt` if creating
a new virtual environment.

Diagnostics:

```powershell
curl.exe http://localhost:8000/internal/health
curl.exe http://localhost:8000/internal/health/llm
curl.exe http://localhost:8000/internal/health/stt
curl.exe http://localhost:8000/internal/health/tts
```

The LLM health response includes `status`, the model, and dependency error details;
HTTP 200 alone does not mean that dependency is healthy. Configuration is read
from environment variables at startup: `OLLAMA_BASE_URL` (default
`http://localhost:11434`), `OLLAMA_MODEL` (`llama3.2:3b`), and `LLM_ENABLED`
(`true`). Restart after changing them. Piper is a separate dependency at
`PIPER_BASE_URL` (default `http://localhost:5001`); text turns can succeed without
Piper, but response audio will be unavailable.

`OLLAMA_NUM_GPU=0` forces CPU inference. With the variable unset, Ollama chooses
the GPU automatically. On this machine automatic GPU inference returned HTTP 500:
`CUDA error: device kernel image is invalid`, followed by native runner exit
`0xc0000409`. The same model returned HTTP 200 with real generated text using
`num_gpu: 0`. CPU inference avoids that driver/runtime issue and may be slower.
Repair or update the compatible NVIDIA driver/Ollama runtime before re-enabling GPU inference.

If port 8000 has no listener, Spring Boot returns HTTP 502 with the AI service
error. Starting FastAPI addresses that local availability problem; a frontend
change cannot start or repair a stopped server. Invalid or unavailable model
responses return an error rather than a successful hardcoded reply.


## Evaluation and limitations

- Production uses the rule-based intent classifier.
- On test2, excluding 10 false-statement items labelled wrong_info: rules 34/50 (68%). Full test2: 58%.
- dev/test scores are optimistic (rules were tuned on them).
- Experimental hybrid (rules + kNN), leave-one-source-out on test2: 38/50 (76%). Not integrated: small sample, no untouched test set.
- Latency figures in out_compare are unreliable; do not cite them.
- Limitations: keywords "no/not/close" over-trigger wrong_info; non-question turns still update child state; C0 ignores history.
- Future work: a new blind test3 before changing the classifier.