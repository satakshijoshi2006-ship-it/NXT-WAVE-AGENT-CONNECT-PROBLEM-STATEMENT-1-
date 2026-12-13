
#!/bin/bash
set -e

MODEL="${OLLAMA_MODEL:-llama3.2:1b}"

echo "Starting Ollama..."
ollama serve > /tmp/ollama.log 2>&1 &

echo "Waiting for Ollama to start..."

READY=0

for i in $(seq 1 90); do
    if curl -fsS http://127.0.0.1:11434/api/tags >/dev/null; then
        READY=1
        break
    fi
    sleep 2
done

if [ "$READY" -ne 1 ]; then
    echo "Ollama failed to start."
    cat /tmp/ollama.log
    exit 1
fi

echo "Downloading model: $MODEL"
ollama pull "$MODEL"

echo "Ollama is ready!"

echo "Starting FastAPI..."
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-10000}"
