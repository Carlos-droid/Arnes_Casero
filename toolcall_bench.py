#!/usr/bin/env python3
import json, requests, time
OLLAMA="http://localhost:11434/api/chat"
TIMEOUT=300
PROMPT="Escribe una función en Python que reciba una lista de precios de cierre diarios de REP.BME y devuelva True si hay 20 días de alzas consecutivas o False. Incluye docstring, manejo de errores, tests con asserts usando [100,101,...,120]."
TOOL_PROMPT="¿Cuál es el último precio de cierre de REP.BME? Usa la herramienta obtener_ultimo_precio."
SYSTEM_TOOL="Eres asistente financiero. Tienes la herramienta obtener_ultimo_precio. Cuando pidas el precio, llama a la herramienta."
TOOLS=[{"type":"function","function":{"name":"obtener_ultimo_precio","description":"Último cierre de un ticker BME","parameters":{"type":"object","properties":{"ticker":{"type":"string"}},"required":["ticker"]}}}]
MODELS=["qwen3.5:4b","qwen2.5:latest","gemma4:e2b-it-q4_K_M","hermes3-tools:latest","phi3:latest","llama3.2:3b"]
def bench(model, messages, tools=None):
    t0=time.time()
    try:
        r=requests.post(OLLAMA,json={"model":model,"messages":messages,"stream":False,"timeout":TIMEOUT,**({} if not tools else {"tools":tools})},timeout=TIMEOUT)
        rd=json.loads(r.text)
        m=rd.get("message",{})
        content=m.get("content","") or ""
        pct=m.get("tool_calls",[])
        pd=rd.get("prompt_eval_duration",0)/1e9
        ed=rd.get("eval_duration",0)/1e9
        pt=rd.get("prompt_eval_count",0)
        et=rd.get("eval_count",0)
        pr=pt/pd if pd else 0
        gr=et/ed if ed else 0
        return {"model":model,"ok":True,"elapsed":round(time.time()-t0,2),"pt_s":round(pr,0),"gr_s":round(gr,1),"pt":pt,"et":et,"tt":pt+et,"content":content[:200],"tools":pct}
    except Exception as e:
        return {"model":model,"ok":False,"error":str(e),"elapsed":round(time.time()-t0,2)}
print("INICIO benchmark tool-call 2026-09-30",flush=True)
for m in MODELS:
    print(f"\n{'='*70}\nMODELO: {m}\n{'='*70}",flush=True)
    # code gen
    r1=bench(m,[{"role":"user","content":PROMPT}])
    print("CODE-GEN:",json.dumps({k:v for k,v in r1.items() if k!='content'},indent=2),flush=True)
    if "content" in r1:
        print("CONTENT:",r1["content"][:500],flush=True)
    # tool-use
    r2=bench(m,[{"role":"system","content":SYSTEM_TOOL},{"role":"user","content":TOOL_PROMPT}],tools=TOOLS)
    print("TOOL-USE:",json.dumps({k:v for k,v in r2.items() if k!='content'},indent=2),flush=True)
    if "content" in r2:
        print("CONTENT:",r2["content"][:300],flush=True)
    if not r1["ok"] or not r2["ok"]:
        print("ALGO FALLÓ",flush=True)
print("\nFIN benchmark",flush=True)
