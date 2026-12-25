#!/usr/bin/env python3
"""Pipeline por lotes para prueba de modelos pequeños — Repsol (REP.BME)"""
from __future__ import annotations
import json, os, subprocess, sys, time, shutil
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

OLLAMA_URL = "http://localhost:11434/api/chat"
BATCH_SIZE = 4
REQUEST_TIMEOUT = 280   # segundos por modelo (api.chat de ollama respeta timeout HTTP)
SLEEP_BETWEEN_MODELS = 3
SLEEP_BETWEEN_BATCHES = 30

BASE_DIR = Path("/home/ia/workspace")
RESULTS_DIR = BASE_DIR / "results"
LOG_DIR = BASE_DIR / "logs"
DATA_DIR = BASE_DIR / "data"
for d in (RESULTS_DIR, LOG_DIR, DATA_DIR):
    d.mkdir(parents=True, exist_ok=True)

LOG_FILE = LOG_DIR / f"pipeline_{datetime.now():%Y%m%d}.log"

ALL_MODELS = [
    "hf.co/ggml-org/SmolLM3-3B-GGUF:Q4_K_M",
    "pedrolucas/smollm3:3b-q4_k_m",
    "hermes3:3b",
    "hermes3-tools:latest",
    "phi3:latest",
    "hf.co/unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M",
    "wesjos/Qwen3-4B-toolcall:Q4_K_M",
    "llama3.2:3b",
    "jan-v3.5-4b:latest",
    "qwen3.5:4b",
    "batiai/gemma4-e2b:q4",
    "gemma4:e4b-it-q4_K_M",
    "gemma3:4b",
    "gemma3n:e2b",
    "llama3-groq-tool-use:latest",
    "deepseek-r1-distill-llama-8b:latest",
    "qwen2.5:7b",
    "qwen2.5:7b-64k",
    "qwen2.5:latest",
    "llama3.2:3b",
]

PROMPT = (
    "Proporciona un análisis canónico profundo de las perspectivas financieras de "
    "Repsol S.A. (Ticker: REP.BME) para el próximo trimestre. Incluye tendencia de "
    "precios, métricas clave (P/E, ROE, deuda), exposiciones geopolíticas, riesgos, "
    "catalizadores de mejora de precios 2025-2026, valoración de estrés y al menos "
    "tres ideas de inversión con justificación basada en datos."
)

def log(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")

def sanitize(name: str) -> str:
    return name.replace("/", "_").replace(":", "_").replace(" ", "_")

def check_ollama() -> bool:
    try:
        r = subprocess.run(
            ["curl", "-s", "http://localhost:11434/api/version"],
            capture_output=True, text=True, timeout=10
        )
        if r.returncode != 0:
            log(f"ERROR: Ollama no responde (rc={r.returncode})")
            return False
        data = json.loads(r.stdout)
        log(f"Ollama v{data.get('version','?')} detectado")
        return True
    except Exception as e:
        log(f"ERROR: Ollama check falló: {e}")
        return False

def run_model(model: str) -> dict:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = sanitize(model)
    out_file = RESULTS_DIR / f"analysis_{safe}_{ts}.json"
    data_file = DATA_DIR / f"rep_sol_{safe}_{ts}.csv"
    result_file = RESULTS_DIR / f"analysis_{safe}_{ts}.result.json"

    log(f"Iniciando análisis con {model}")
    t0 = time.monotonic()

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "stream": False,
        "options": {"num_ctx": 3200, "temperature": 0.7},
    }

    try:
        r = subprocess.run(
            ["curl", "-s", "-X", "POST", OLLAMA_URL,
             "-H", "Content-Type: application/json",
             "-d", json.dumps(payload)],
            capture_output=True, text=True, timeout=REQUEST_TIMEOUT
        )
        elapsed = time.monotonic() - t0
        body = r.stdout

        # parsear respuesta
        try:
            resp = json.loads(body)
            content = resp.get("message", {}).get("content", "")
            total_dur = resp.get("total_duration", 0)
            prompt_eval_dur = resp.get("prompt_eval_duration", 0)
            eval_dur = resp.get("eval_duration", 0)
            prompt_tokens = resp.get("prompt_eval_count", 0)
            eval_tokens = resp.get("eval_count", 0)
            total_tokens = resp.get("total_tokens", prompt_tokens + eval_tokens)
        except (json.JSONDecodeError, Exception) as e:
            content = f"[[PARSE_ERROR: {e}]]\n{body[:500]}"
            total_dur = prompt_eval_dur = eval_dur = 0
            prompt_tokens = eval_tokens = total_tokens = 0

        # guardar respuesta cruda
        with open(out_file, "w") as f:
            json.dump(resp if 'resp' in dir() else {"raw": body}, f, indent=2, ensure_ascii=False)

        # métrica por modelo
        result = {
            "model": model,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "elapsed_seconds": round(elapsed, 3),
            "prompt_eval_duration_ms": round(prompt_eval_dur / 1e6, 1) if prompt_eval_dur else 0,
            "eval_duration_ms": round(eval_dur / 1e6, 1) if eval_dur else 0,
            "total_duration_ms": round(total_dur / 1e6, 1) if total_dur else 0,
            "prompt_tokens": prompt_tokens,
            "eval_tokens": eval_tokens,
            "total_tokens": total_tokens,
            "prompt_eval_tokens_per_s": round(prompt_tokens / (prompt_eval_dur / 1e9), 1) if prompt_eval_dur and prompt_tokens else 0,
            "eval_tokens_per_s": round(eval_tokens / (eval_dur / 1e9), 1) if eval_dur and eval_tokens else 0,
            "content_preview": content[:300].replace("\n", " "),
            "out_file": str(out_file),
        }
        with open(result_file, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

        log(f"Finalizado {model} | {elapsed:.1f}s | "
            f"prompt: {result['prompt_eval_tokens_per_s']:.0f} tok/s | "
            f"gen: {result['eval_tokens_per_s']:.1f} tok/s | "
            f"tokens: {total_tokens}")
        return result

    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - t0
        log(f"TIMEOUT {model} ({elapsed:.0f}s) — matando")
        result = {"model": model, "timestamp": datetime.now(timezone.utc).isoformat(),
                  "elapsed_seconds": round(elapsed, 1), "error": "timeout"}
        with open(result_file, "w") as f:
            json.dump(result, f, indent=2)
        return result
    except Exception as e:
        elapsed = time.monotonic() - t0
        log(f"ERROR {model}: {e}")
        result = {"model": model, "timestamp": datetime.now(timezone.utc).isoformat(),
                  "elapsed_seconds": round(elapsed, 1), "error": str(e)}
        with open(result_file, "w") as f:
            json.dump(result, f, indent=2)
        return result

def main():
    if not check_ollama():
        sys.exit(1)

    log(f"Iniciando procesamiento por lotes para modelos {len(ALL_MODELS)}")
    num_batches = (len(ALL_MODELS) + BATCH_SIZE - 1) // BATCH_SIZE

    all_results = []
    for batch_idx in range(num_batches):
        log(f"Procesando lote {batch_idx+1}/{num_batches}")
        start_idx = batch_idx * BATCH_SIZE
        end_idx = min(start_idx + BATCH_SIZE - 1, len(ALL_MODELS) - 1)
        batch_models = ALL_MODELS[start_idx:end_idx+1]
        log(f"  Modelos en lote: {len(batch_models)}")

        batch_results = []
        with ThreadPoolExecutor(max_workers=len(batch_models)) as pool:
            futures = {pool.submit(run_model, m): m for m in batch_models}
            for fut in as_completed(futures):
                model = futures[fut]
                try:
                    res = fut.result()
                    batch_results.append(res)
                except Exception as e:
                    log(f"Lote falló inesperadamente para {model}: {e}")

        all_results.extend(batch_results)

        # resumen del lote
        ok = [r for r in batch_results if "error" not in r or r.get("error") != "timeout"]
        to = [r for r in batch_results if r.get("error") == "timeout"]
        log(f"Lote {batch_idx+1} finalizado: {len(ok)} OK, {len(to)} timeout")

        if batch_idx < num_batches - 1:
            log(f"Espera {SLEEP_BETWEEN_BATCHES}s entre lotes...")
            time.sleep(SLEEP_BETWEEN_BATCHES)

    # resumen final
    log("=" * 60)
    log("RESUMEN FINAL")
    log("=" * 60)
    successful = [r for r in all_results if "error" not in r]
    failed = [r for r in all_results if "error" in r]
    timeouts = [r for r in all_results if r.get("error") == "timeout"]

    log(f"Total modelos: {len(ALL_MODELS)}")
    log(f"Completados: {len(successful)}")
    log(f"Fallidos: {len(failed)} (timeout: {len(timeouts)})")

    if successful:
        log("\nRendimiento por modelo (OK):")
        log(f"{'Modelo':<45} {'Elapsed':>8} {'Prompt tok/s':>13} {'Gen tok/s':>10} {'Tokens':>7}")
        log("-" * 85)
        for r in sorted(successful, key=lambda x: x.get("prompt_eval_tokens_per_s", 0) or 0):
            pps = r.get("prompt_eval_tokens_per_s", 0) or 0
            eps = r.get("eval_tokens_per_s", 0) or 0
            log(f"{r['model']:<45} {r['elapsed_seconds']:>8.1f} "
                f"{pps:>13.0f} {eps:>10.1f} {r['total_tokens']:>7}")

        # promedio
        avg_pps = sum(r.get("prompt_eval_tokens_per_s", 0) or 0 for r in successful) / len(successful)
        avg_eps = sum(r.get("eval_tokens_per_s", 0) or 0 for r in successful) / len(successful)
        log(f"\nPromedio: prompt {avg_pps:.0f} tok/s | generación {avg_eps:.1f} tok/s")

    log(f"\nResultados en: {RESULTS_DIR}")
    log(f"Logs en: {LOG_DIR}")

if __name__ == "__main__":
    main()
