#!/usr/bin/env bash
set -e

# Default environment variables for Hugging Face Spaces
export TEACHER_NLP="${TEACHER_NLP:-1}"
export RAG="${RAG:-1}"
export OLLAMA_HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"
export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://localhost:11434}"
export OLLAMA_MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
export OLLAMA_MODELS="${OLLAMA_MODELS:-/home/appuser/.ollama/models}"
export LLM_ENABLED="${LLM_ENABLED:-true}"
export OLLAMA_NUM_GPU="${OLLAMA_NUM_GPU:-0}"

# Start Ollama server in the background
ollama serve &
OLLAMA_PID=$!

# Wait until Ollama responds on http://127.0.0.1:11434
echo "Waiting for Ollama to start..."
for i in $(seq 1 60); do
    if curl -s http://127.0.0.1:11434/api/tags > /dev/null 2>&1; then
        echo "Ollama is ready."
        break
    fi
    if [ "$i" -eq 60 ]; then
        echo "Ollama did not become ready in time." >&2
        exit 1
    fi
    sleep 1
done

# Pull models only if missing (heavy downloads happen at build time)
if ! ollama list | grep -q "llama3.2:3b"; then
    echo "Pulling model llama3.2:3b..."
    ollama pull llama3.2:3b
else
    echo "Model llama3.2:3b already present."
fi
if ! ollama list | grep -q "nomic-embed-text"; then
    echo "Pulling model nomic-embed-text..."
    ollama pull nomic-embed-text
else
    echo "Model nomic-embed-text already present."
fi

# Start FastAPI with uvicorn bound to 0.0.0.0 on port 7860
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 7860
