FROM python:3.11-slim

# System dependencies: curl, ca-certificates, zstd, and Ollama
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    zstd \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://ollama.com/install.sh | sh

# Python dependencies
WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Create non-root user (HF Spaces requires uid 1000)
RUN useradd -u 1000 -m appuser

# Ollama models directory (writable by the appuser)
ENV OLLAMA_MODELS=/home/appuser/.ollama/models
ENV OLLAMA_HOST=http://127.0.0.1:11434
ENV OLLAMA_BASE_URL=http://127.0.0.1:11434

# Download models during build for fast cold starts
RUN ollama serve & \
    OLLAMA_PID=$!; \
    for i in $(seq 1 30); do \
        if curl -s http://127.0.0.1:11434/api/tags > /dev/null 2>&1; then break; fi; \
        sleep 1; \
    done \
    && ollama pull llama3.2:3b \
    && ollama pull nomic-embed-text \
    && { kill $OLLAMA_PID 2>/dev/null || true; } \
    && chown -R appuser:appuser /home/appuser

# Copy the ai-service code into /app
COPY --chown=appuser:appuser . /app/

# Environment defaults (features ON for HF Spaces deployment)
ENV TEACHER_NLP=1
ENV RAG=1
ENV LLM_ENABLED=true
ENV OLLAMA_NUM_GPU=0

# Make start script executable
RUN chmod +x /app/start.sh

# Run as non-root user
USER appuser

EXPOSE 7860

CMD ["/app/start.sh"]
