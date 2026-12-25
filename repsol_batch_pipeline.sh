#!/bin/bash
# Pipeline canónico Repsol (REP.BME) - Lotes de 4 modelos por tamaño ascendente
# Sin credenciales; cualquier secreto en comandos fuente debe ser reemplazado por [REDACTED]
# Respetar variables actuales OMP_NUM_THREADS, MKL_NUM_THREADS, OPENBLAS_NUM_THREADS; no usar taskset
# Contexto máximo 4096 tokens para API; temperatura ~0.7 si aplica
# Guardar resultados por lote en /home/ia/workspace/results/ y logs en /home/ia/workspace/logs/
# Incluir observabilidad, trazabilidad de logs y watchdog para evitar cuelgues/bucle infinitos
# Flujo: recuperación de datos de mercado (mock) -> LLM analysis (prompts por modelo) -> registro de resultados, tiempos, tokens
# Ejecutar ollama API a través de curl (no web browser)

# set -euo pipefail  # desactivado para permitir continuacion past failures
set -o pipefail

# --- RUTAS Y CONFIGURACIÓN ---------------------------------------------------

BASE_DIR="/home/ia/workspace"
DATA_DIR="$BASE_DIR/data"
RESULTS_DIR="$BASE_DIR/results"
LOG_DIR="$BASE_DIR/logs"
mkdir -p "$RESULTS_DIR" "$LOG_DIR" "$DATA_DIR"

# Modelos Ollama ordenados por tamaño ascendente (basado en últimas muestras)
# Conjunto completo (25). Se tomará el slice según lotes definidos más abajo
ALL_MODELS=(
  "hf.co/ggml-org/SmolLM3-3B-GGUF:Q4_K_M"
  "pedrolucas/smollm3:3b-q4_k_m"
  "hermes3:3b"
  "hermes3-tools:latest"
  "phi3:latest"
  "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M"
  "wesjos/Qwen3-4B-toolcall:Q4_K_M"
  "llama3.2:3b"
  "jan-v3.5-4b:latest"
  "qwen3.5:4b"
  "batiai/gemma4-e2b:q4"
  "gemma4:e4b-it-q4_K_M"
  "gemma3:4b"
  "gemma3n:e2b"
  "llama3-groq-tool-use:latest"
  "deepseek-r1-distill-llama-8b:latest"
  "qwen2.5:7b"
  "qwen2.5:7b-64k"
  "qwen2.5:latest"
  "llama3.2:3b"
)

# Verificación de Ollama (asumir que localhost:11434)
check_ollama() {
  if ! curl -s "http://localhost:11434/api/version" >"$LOG_DIR/ollama_version_check_$(date +%s).json" 2>/dev/null; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: Ollama no está respondiendo" | tee -a "$LOG_DIR/pipeline_$(date +%Y%m%d).log"
    exit 1
  fi
}

# Watchdog: matar proceso hijo si tarda más de TIMEOUT segundos
TIMEOUT=300  # segundos por lote
run_with_timeout() {
  local model="$1"
  local data_file="$2"
  local out_file="$3"
  local log_file="$4"
  (
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Iniciando análisis con $model" | tee -a "$log_file"
    # Mock de recuperación de datos de mercado (mock)
    # Para un pipeline real, aquí se conectaría a yfinance / alpaca / alpha_vantage
    echo "" > "$data_file"
    # Llamada al modelo a través de Ollama API (/api/chat). Usar /api/generate si el modelo no soporta chat.
    # El prompt incluye contexto de REP.BME. Usar temperatura 0.7 y max_tokens=3200 (por debajo de límite 4096)
    local start=$(date +%s.%N)
    local response=$(curl -s -X POST "http://localhost:11434/api/chat" \
      -H "Content-Type: application/json" \
      -d "{\"model\": \"$model\", \"messages\": [{\"role\": \"user\", \"content\": \"Proporciona un análisis canónico profundo de las perspectivas financieras de Repsol S.A. (Ticker: REP.BME) para el próximo trimestre. Incluye tendencia de precios, métricas clave (P/E, ROE, deuda), exposiciones geopolíticas, riesgos Catalizadores de mejora de precios 2025-2026, valoración de estrés y al menos tres ideas de inversión con justificación basada en datos.\"}], \"stream\": false, \"options\": {\"num_ctx\": 3200, \"temperature\": 0.7}}" 2>/dev/null || true)
    local end=$(date +%s.%N)
    local elapsed=$(echo "$end - $start" | bc)
    # Guardar la respuesta
    echo "$response" > "$out_file"
    # Extraer métricas si están presentes (intentar parsear JSON)
    local token_count=$(echo "$response" | grep -o '"total_tokens"[: ]*[0-9]*' | head -1 | sed 's/[^0-9]*//g' || echo "0")
    local time_taken=$(printf "%.3f" "$elapsed")
    # Escribir archivo de resultados (JSON) para este modelo
    cat > "${out_file%.json}.result.json" <<RESULT_EOF
{
  "model": "$model",
  "timestamp": "$(date -Iseconds)",
  "elapsed_seconds": $time_taken,
  "token_count": $token_count,
  "data_file": "$data_file",
  "response_file": "$out_file"
}
RESULT_EOF
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Finalizado $model (tiempo: $time_taken s, tokens: $token_count)" | tee -a "$log_file"
  ) &
  local pid=$!
  # Esperar hasta TIMEOUT; si falla, matar hijo
  if ! timeout "$TIMEOUT" wait "$pid"; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: Timeout excedido para $model (PID $pid)" | tee -a "$log_file"
    kill -9 "$pid" 2>/dev/null || true
    return 1
  fi
  return ${PIPESTATUS[0]}
}

# Función para registrar entradas en bitácora maestra
log_master() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_DIR/pipeline_$(date +%Y%m%d).log"
}

# --- EJECUCIÓN DE LOTES --------------------------------------------------------

check_ollama
log_master "Iniciando procesamiento por lotes para modelos ${#ALL_MODELS[@]}"

batch_size=4
num_batches=$(( ( ${#ALL_MODELS[@]} + batch_size - 1 ) / batch_size ))

for ((batch=0; batch<num_batches; batch++)); do
  log_master "Procesando lote $((batch+1))/$num_batches"
  start_idx=$((batch * batch_size))
  end_idx=$(( start_idx + batch_size - 1 ))
  if [ $end_idx -ge ${#ALL_MODELS[@]} ]; then
    end_idx=$(( ${#ALL_MODELS[@]} - 1 ))
  fi

  # Arrays temporales para este lote
  BATCH_MODELS=()
  for ((i=start_idx; i<=end_idx; i++)); do
    BATCH_MODELS+=("${ALL_MODELS[$i]}")
  done

  # Para cada modelo en el lote, ejecutar pipeline
  for model in "${BATCH_MODELS[@]}"; do
    # Nombres de archivos (baseados en modelo y timestamp)
    ts=$(date +%Y%m%d_%H%M%S)
    data_file="$DATA_DIR/rep_sol_$(echo $model | tr '/:' '_' )_$ts.csv"
    out_file="$RESULTS_DIR/analysis_${model//:/_}_$ts.json"
    log_file="$LOG_DIR/pipeline_$ts.log"
    # Ejecutar análisis con watchdog
    if run_with_timeout "$model" "$data_file" "$out_file" "$log_file"; then
      log_master "Lote $((batch+1)) modelo $model completado exitosamente"
    else
      log_master "Lote $((batch+1)) modelo $model falló (timeout/hang)"
    fi
    # Breve pausa entre modelos (evitar saturación de CPU)
    sleep 5
  done

  # Esperar a que todos los procesos del lote hayan terminado
  wait
  log_master "Lote $((batch+1)) finalizado"
  # Esperar 30 segundos entre lotes
  sleep 30

done

log_master "Procesamiento completado. Resultados en $RESULTS_DIR"
log_master "Lotes procesados: $num_batches"
EOF