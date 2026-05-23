"""
OpenClaw Web Manager - FastAPI 后端
"""
import json, os, subprocess, time, urllib.request, ssl
from pathlib import Path
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi import Query
import uvicorn

# ── 路径配置 ──
OC_DIR = Path.home() / ".openclaw"
CONFIG_FILE = OC_DIR / "openclaw.json"
BACKUP_DIR = OC_DIR / "backups"
OC_BIN = "/home/zbc/.nvm/versions/node/v24.15.0/bin/openclaw"

# ── FastAPI 初始化 ──
app = FastAPI(title="OpenClaw Web Manager", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ══════════════════════════════════════════
# 工具函数
# ══════════════════════════════════════════
def load_config() -> dict:
    with open(CONFIG_FILE) as f:
        return json.load(f)

def save_config(data: dict):
    with open(CONFIG_FILE, "w") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

def oc_cmd(*args) -> tuple[str, int]:
    """运行 openclaw 命令，返回 (stdout, returncode)"""
    try:
        result = subprocess.run(
            [OC_BIN] + list(args),
            capture_output=True, text=True, timeout=30,
            env={**os.environ, "HOME": str(Path.home())}
        )
        return result.stdout.strip(), result.returncode
    except Exception as e:
        return str(e), 1

def oc_config_get(path: str) -> Optional[str]:
    out, code = oc_cmd("config", "get", path)
    return out if code == 0 else None

def oc_config_set(path: str, value: str) -> bool:
    out, code = oc_cmd("config", "set", path, value)
    return code == 0

def gw_running() -> dict:
    """检测 Gateway 运行状态 (三级检测)"""
    out, code = oc_cmd("gateway", "status")
    running = code == 0 and ("Runtime: running" in out)
    listen = ""
    for line in out.split("\n"):
        if "Listening" in line:
            listen = line.strip()
    # 2. 端口检测
    port_ok = False
    try:
        import socket
        s = socket.socket()
        s.settimeout(2)
        s.connect(("127.0.0.1", 18789))
        s.close()
        port_ok = True
    except:
        pass
    # 3. 进程检测
    try:
        result = subprocess.run(["pgrep", "-f", "openclaw-gateway"], capture_output=True, text=True, timeout=3)
        if result.returncode == 0 and result.stdout.strip():
            running = True
    except:
        pass
    return {"running": running, "listen": listen, "port_ok": port_ok}

# ══════════════════════════════════════════
# 首页
# ══════════════════════════════════════════
@app.get("/")
async def root():
    return FileResponse(str(Path(__file__).parent / "static" / "index.html"))

# ══════════════════════════════════════════
# Gateway 状态
# ══════════════════════════════════════════
@app.get("/api/gateway/status")
async def gateway_status():
    gw = gw_running()
    gw_ver, _ = oc_cmd("--version")
    cfg = load_config()
    agents = cfg.get("agents", {}).get("defaults", {})
    model = agents.get("model", {})
    providers = cfg.get("models", {}).get("providers", {})
    
    # 磁盘
    import shutil
    disk_usage = shutil.disk_usage(Path.home())
    disk_pct = round(disk_usage.used / disk_usage.total * 100, 1)
    
    return {
        "gateway": gw,
        "version": gw_ver,
        "primary_model": model.get("primary", "未设置"),
        "fallbacks": model.get("fallbacks", []),
        "providers": {p: len(v.get("models", [])) for p, v in providers.items()},
        "disk": {"used_gb": round(disk_usage.used / (1024**3), 1),
                 "total_gb": round(disk_usage.total / (1024**3), 1),
                 "pct": disk_pct},
        "config_size": CONFIG_FILE.stat().st_size,
        "config_valid": True,
    }

@app.post("/api/gateway/restart")
async def gateway_restart():
    oc_cmd("gateway", "stop")
    time.sleep(2)
    oc_cmd("gateway", "start")
    time.sleep(3)
    return {"ok": True, "message": "Gateway 已重启"}

# ══════════════════════════════════════════
# 模型管理
# ══════════════════════════════════════════
@app.get("/api/models/all")
async def models_all():
    cfg = load_config()
    providers = cfg.get("models", {}).get("providers", {})
    result = {}
    for pname, pdata in providers.items():
        models = pdata.get("models", [])
        result[pname] = {
            "baseUrl": pdata.get("baseUrl", ""),
            "count": len(models),
            "models": [
                {
                    "id": m if isinstance(m, str) else m.get("id", ""),
                    "name": m if isinstance(m, str) else m.get("name", ""),
                    "reasoning": m.get("reasoning", False) if isinstance(m, dict) else False,
                    "contextWindow": m.get("contextWindow", 0) if isinstance(m, dict) else 0,
                    "maxTokens": m.get("maxTokens", 0) if isinstance(m, dict) else 0,
                    "input_cost": m.get("cost", {}).get("input", 0) if isinstance(m, dict) else 0,
                    "output_cost": m.get("cost", {}).get("output", 0) if isinstance(m, dict) else 0,
                }
                for m in models
            ]
        }
    return result

@app.get("/api/models/current")
async def models_current():
    cfg = load_config()
    agents = cfg.get("agents", {}).get("defaults", {})
    model = agents.get("model", {})
    return {
        "primary": model.get("primary", ""),
        "fallbacks": model.get("fallbacks", []),
    }

@app.post("/api/models/switch")
async def models_switch(primary: str = Query(...), fallbacks: str = Query("")):
    # primary
    ok1 = oc_config_set("agents.defaults.model.primary", primary)
    # fallbacks (逗号分隔)
    if fallbacks:
        # 直接写 JSON 数组到配置
        cfg = load_config()
        fb_list = [f.strip() for f in fallbacks.split(",") if f.strip()]
        cfg.setdefault("agents", {}).setdefault("defaults", {}).setdefault("model", {})["fallbacks"] = fb_list
        save_config(cfg)
        ok2 = True
    else:
        ok2 = True
    return {"ok": ok1 and ok2, "primary": primary, "fallbacks": fallbacks}

@app.post("/api/models/add")
async def models_add(request: Request):
    """添加 Provider 或模型"""
    body = await request.json()
    cfg = load_config()
    pdata = cfg.setdefault("models", {}).setdefault("providers", {})

    if "provider" in body and "provider_name" not in body:
        body["provider_name"] = body.pop("provider")

    pname = body.get("provider_name")
    model = body.get("model")  # dict or None

    if pname:
        # 添加/更新 Provider
        provider_conf = {
            "baseUrl": body.get("baseUrl", ""),
            "apiKey": body.get("apiKey", ""),
            "api": body.get("api", "openai-completions"),
            "models": []
        }
        if pname in pdata:
            # 保留现有模型列表
            provider_conf["models"] = pdata[pname].get("models", [])
        pdata[pname] = provider_conf

    if model:
        # 向指定 Provider 添加模型
        target_pname = model.get("provider_name") or pname
        if not target_pname or target_pname not in pdata:
            raise HTTPException(400, f"Provider '{target_pname}' 不存在，请先添加 Provider")
        m = {
            "id": model.get("id", ""),
            "name": model.get("name", model.get("id", "")),
            "reasoning": model.get("reasoning", False),
            "contextWindow": model.get("contextWindow", 0),
            "maxTokens": model.get("maxTokens", 0),
            "input": model.get("input", ["text"]),
            "cost": model.get("cost", {}),
            "api": model.get("api", "openai-completions"),
        }
        pdata[target_pname].setdefault("models", []).append(m)

    save_config(cfg)
    return {"ok": True, "providers": list(pdata.keys())}

@app.post("/api/models/remove")
async def models_remove(request: Request):
    """删除 Provider 或模型"""
    body = await request.json()
    cfg = load_config()
    pdata = cfg.get("models", {}).get("providers", {})

    provider_name = body.get("provider_name")
    model_id = body.get("model_id")  # 如果有则为删除单个模型，否则删除整个 Provider

    if not provider_name:
        raise HTTPException(400, "provider_name 必填")

    if provider_name not in pdata:
        raise HTTPException(404, f"Provider '{provider_name}' 不存在")

    if model_id:
        # 删除单个模型
        models = pdata[provider_name].get("models", [])
        before = len(models)
        if isinstance(models[0], str):
            pdata[provider_name]["models"] = [m for m in models if m != model_id]
        else:
            pdata[provider_name]["models"] = [m for m in models if m.get("id") != model_id]
        removed = before - len(pdata[provider_name]["models"])
        save_config(cfg)
        return {"ok": True, "action": "remove_model", "provider": provider_name, "removed": removed}
    else:
        # 删除整个 Provider
        del pdata[provider_name]
        save_config(cfg)
        return {"ok": True, "action": "remove_provider", "provider": provider_name}

@app.post("/api/models/edit")
async def models_edit(request: Request):
    """编辑 Provider 配置或模型信息"""
    body = await request.json()
    cfg = load_config()
    pdata = cfg.get("models", {}).get("providers", {})

    pname = body.get("provider_name")
    if not pname or pname not in pdata:
        raise HTTPException(400, f"Provider '{pname}' 不存在")

    if "model_id" in body:
        # 编辑某个模型
        model_id = body["model_id"]
        models = pdata[pname].get("models", [])
        found = False
        for m in models:
            mid = m if isinstance(m, str) else m.get("id", "")
            if mid == model_id:
                if isinstance(m, dict):
                    for k, v in body.items():
                        if k not in ("provider_name", "model_id"):
                            m[k] = v
                found = True
                break
        if not found:
            raise HTTPException(404, f"模型 '{model_id}' 不存在")
    else:
        # 编辑 Provider 本身
        for k, v in body.items():
            if k not in ("provider_name", "model_id"):
                pdata[pname][k] = v

    save_config(cfg)
    return {"ok": True}

@app.post("/api/models/discover")
async def models_discover(provider: str = Query(...)):
    disc = Path.home() / "maintenance" / "scripts" / "model-discovery.sh"
    if not disc.exists():
        return {"ok": False, "message": "model-discovery.sh 不存在"}
    out, code = subprocess.run(
        ["bash", str(disc), provider],
        capture_output=True, text=True, timeout=60
    ).__dict__.values()
    result = subprocess.run(
        ["bash", str(disc), provider],
        capture_output=True, text=True, timeout=60
    )
    return {"ok": result.returncode == 0, "output": result.stdout[:2000]}

# ══════════════════════════════════════════
# 模型测试
# ══════════════════════════════════════════
@app.get("/api/models/test/connectivity")
async def test_connectivity():
    cfg = load_config()
    providers = cfg.get("models", {}).get("providers", {})
    ctx = ssl.create_default_context()
    results = []
    
    for pname, pdata in providers.items():
        base = pdata.get("baseUrl", "")
        apikey = pdata.get("apiKey", "")
        if not base:
            results.append({"provider": pname, "status": "skip", "msg": "无 baseUrl"})
            continue
        url = base.rstrip("/") + "/models"
        try:
            req = urllib.request.Request(url)
            if apikey:
                req.add_header("Authorization", f"Bearer {apikey}")
            t0 = time.time()
            resp = urllib.request.urlopen(req, timeout=10, context=ctx)
            t = time.time() - t0
            data = json.loads(resp.read().decode())
            models_count = len(data.get("data", []))
            results.append({"provider": pname, "status": "ok", "latency_ms": round(t*1000), "models": models_count})
        except Exception as e:
            err = str(e)
            if "401" in err or "403" in err:
                results.append({"provider": pname, "status": "auth_error", "msg": "API Key 无效"})
            elif "timeout" in err.lower():
                results.append({"provider": pname, "status": "timeout", "msg": "网络超时"})
            else:
                results.append({"provider": pname, "status": "error", "msg": err[:80]})
    
    return {"results": results}

@app.get("/api/models/test/latency")
async def test_latency(model_id: str = Query(...)):
    cfg = load_config()
    providers = cfg.get("models", {}).get("providers", {})
    provider_name = model_id.split("/")[0]
    model_name = "/".join(model_id.split("/")[1:])
    pdata = providers.get(provider_name, {})
    base = pdata.get("baseUrl", "")
    apikey = pdata.get("apiKey", "")
    
    if not base:
        raise HTTPException(400, "Provider baseUrl 不存在")
    
    url = base.rstrip("/") + "/chat/completions"
    times = []
    for i in range(3):
        payload = json.dumps({
            "model": model_name,
            "messages": [{"role": "user", "content": "Say hello in one word"}],
            "max_tokens": 5
        }).encode()
        req = urllib.request.Request(url, data=payload)
        req.add_header("Authorization", f"Bearer {apikey}")
        req.add_header("Content-Type", "application/json")
        t0 = time.time()
        try:
            resp = urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context())
            t = time.time() - t0
            times.append(round(t * 1000))
        except Exception as e:
            return {"ok": False, "error": str(e)[:100], "round": i+1}
    
    return {
        "ok": True,
        "model": model_id,
        "rounds": times,
        "avg_ms": round(sum(times) / len(times)),
        "min_ms": min(times),
        "max_ms": max(times),
    }

@app.get("/api/models/test/response")
async def test_response(model_id: str = Query(...)):
    cfg = load_config()
    providers = cfg.get("models", {}).get("providers", {})
    provider_name = model_id.split("/")[0]
    model_name = "/".join(model_id.split("/")[1:])
    pdata = providers.get(provider_name, {})
    base = pdata.get("baseUrl", "")
    apikey = pdata.get("apiKey", "")
    
    url = base.rstrip("/") + "/chat/completions"
    payload = json.dumps({
        "model": model_name,
        "messages": [{"role": "user", "content": "Hi. Reply with just OK."}],
        "max_tokens": 10
    }).encode()
    req = urllib.request.Request(url, data=payload)
    req.add_header("Authorization", f"Bearer {apikey}")
    req.add_header("Content-Type", "application/json")
    
    t0 = time.time()
    try:
        resp = urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context())
        t = time.time() - t0
        body = json.loads(resp.read().decode())
        reply = body.get("choices", [{}])[0].get("message", {}).get("content", "")
        usage = body.get("usage", {})
        return {
            "ok": True,
            "latency_ms": round(t*1000),
            "reply": reply.strip(),
            "input_tokens": usage.get("prompt_tokens", "?"),
            "output_tokens": usage.get("completion_tokens", "?"),
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:150]}

# ══════════════════════════════════════════
# 配置管理
# ══════════════════════════════════════════
@app.get("/api/config/get")
async def config_get(section: str = Query("")):
    cfg = load_config()
    if not section:
        return cfg
    parts = section.split(".")
    d = cfg
    for p in parts:
        if isinstance(d, dict):
            d = d.get(p, {})
        else:
            return {}
    return d if isinstance(d, (dict, list)) else {"value": d}

@app.post("/api/config/set")
async def config_set(path: str = Query(...), value: str = Query(...)):
    ok = oc_config_set(path, value)
    return {"ok": ok, "path": path, "value": value}

# ══════════════════════════════════════════
# 备份管理
# ══════════════════════════════════════════
@app.get("/api/backup/list")
async def backup_list():
    BACKUP_DIR.mkdir(exist_ok=True)
    files = []
    for p in BACKUP_DIR.iterdir():
        if p.is_file() and (
            "manual-backup" in p.name or p.suffix == ".gz" and "openclaw" in p.name
        ):
            files.append({
                "name": p.name,
                "size": p.stat().st_size,
                "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "size_hr": _format_size(p.stat().st_size),
            })
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return files

@app.post("/api/backup/create")
async def backup_create():
    BACKUP_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = BACKUP_DIR / f"openclaw.json.manual-backup-{ts}"
    import shutil
    shutil.copy2(CONFIG_FILE, dest)
    return {"ok": True, "path": str(dest), "name": dest.name}

@app.post("/api/backup/restore")
async def backup_restore(name: str = Query(...)):
    src = BACKUP_DIR / name
    if not src.exists():
        raise HTTPException(404, "备份文件不存在")
    # 先备份当前
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    cur_backup = BACKUP_DIR / f"openclaw.json.manual-backup-{ts}"
    import shutil
    shutil.copy2(CONFIG_FILE, cur_backup)
    shutil.copy2(src, CONFIG_FILE)
    return {"ok": True, "message": f"已恢复到 {name}，当前配置已备份为 {cur_backup.name}"}

def _format_size(size: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}GB"

# ══════════════════════════════════════════
# 配置保存（整文件替换）
# ══════════════════════════════════════════
@app.post("/api/config/save")
async def config_save(request: Request):
    """保存整个 openclaw.json（前端直接 POST JSON 内容）"""
    try:
        raw_body = await request.body()
        data = json.loads(raw_body)
        save_config(data)
        return {"ok": True, "message": "配置已保存"}
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"JSON 格式错误: {e}")

# ══════════════════════════════════════════
# 静态文件
# ══════════════════════════════════════════
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

# ══════════════════════════════════════════
# 启动
# ══════════════════════════════════════════
def run(port: int = 8765):
    print(f"🚀 OpenClaw Web Manager 启动中 http://localhost:{port}")
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")

if __name__ == "__main__":
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    run(port)