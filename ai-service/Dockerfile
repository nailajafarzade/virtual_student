FROM python:3.11-slim

# System dependencies: curl, ca-certificates, and Ollama
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://ollama.com/install.sh | sh

# Python dependencies
WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the ai-service code into /app
COPY . /app/

# Environment defaults (features ON for HF Spaces deployment)
ENV TEACHER_NLP=1
ENV RAG=1
ENV OLLAMA_HOST=http://127.0.0.1:11434
ENV OLLAMA_BASE_URL=http://127.0.0.1:11434
ENV LLM_ENABLED=true
ENV OLLAMA_NUM_GPU=0

# Make start script executable
RUN chmod +x /app/start.sh

EXPOSE 7860

CMD ["/app/start.sh"]
