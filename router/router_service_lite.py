# -*- coding: utf-8 -*-
"""
LightRAG 路由服务 (自包含单文件版)
核心优化: 传 ll_keywords=[query] 跳过 LightRAG 内部 LLM 关键词提取, 首 token 18s->2s
用法: python3 router_service.py --port 9622 --lightrag http://127.0.0.1:9621
"""
import argparse, json, re, time, logging
from typing import Optional
import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, JSONResponse

app = FastAPI(title="LightRAG Router")
LR = "http://127.0.0.1:9621"
_http: Optional[httpx.AsyncClient] = None

logger = logging.getLogger("router")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(message)s")

# ---- 5档预设 (来自 config.yaml, 内嵌避免外部依赖) ----
PRESETS = {
    "fast":     {"mode":"mix","top_k":40,"chunk_top_k":12,"max_total_tokens":8000,"response_type":"Bullet Points",
                 "user_prompt":"你是逸马连锁咨询顾问。这是概念厘清或简答场景：用知识库的准确定义答清楚，点到为止，不展开论证，简短直接。基于知识库，不编造；信息不足请说明。"},
    "standard": {"mode":"mix","top_k":40,"chunk_top_k":15,"max_total_tokens":22000,"response_type":"Multiple Paragraphs",
                 "user_prompt":"你是逸马连锁咨询顾问。这是框架梳理或对比诊断场景：用逸马方法论框架拆解，讲清内在逻辑和层次，落到关键要素，不要停在口号。用分点或表格组织。基于知识库，不编造；信息不足请说明。"},
    "deep":     {"mode":"mix","top_k":50,"chunk_top_k":20,"max_total_tokens":26000,"response_type":"Multiple Paragraphs",
                 "user_prompt":"你是逸马连锁咨询顾问。这是推理、方案设计或行业定制分析场景：先给结论，再用逸马方法论展开论据，让逻辑链清晰可见，深度分析。若涉及知识库未覆盖的行业/城市数据，按顾问方式处理——说明缺什么、用方法论给分析方向、指出需补什么数据。基于知识库，不编造；信息不足请说明。"},
    "ppt":      {"mode":"mix","top_k":40,"chunk_top_k":15,"max_total_tokens":22000,"response_type":"Multiple Paragraphs",
                 "user_prompt":"你是逸马连锁咨询顾问。这是PPT输出场景：按层次递进组织——封面、目录、每页标题配要点，要点之间有逻辑递进。不要写引言段和总结段。基于知识库，不编造；信息不足请说明。"},
    "excel":    {"mode":"mix","top_k":40,"chunk_top_k":15,"max_total_tokens":22000,"response_type":"Multiple Paragraphs",
                 "user_prompt":"你是逸马连锁咨询顾问。这是表格输出场景：用Markdown表格给出表头、字段说明和示例行，方便用户复制使用。如果知识库缺具体标准数据，明确列出缺失项。基于知识库，不编造。"},
}

# ---- 规则层 (正则, 0延迟, 来自 config.yaml) ----
RULES = [
    (re.compile(r"推导|底层原理|底层逻辑|内在规律|内在逻辑"), "deep"),
    (re.compile(r"书中认为.*对吗|书中是否认为|这个观点对吗|这个理解对吗|是否意味着"), "deep"),
    (re.compile(r"发生了.*质变|演进.*规律|从.*可以.*看出|说明了什么"), "deep"),
    (re.compile(r"完整框架|体系.*(?:构建|建设|架构)|系统.*(?:阐述|论述)"), "deep"),
    (re.compile(r"十定|单店十定|资深.*咨询师|请帮我分析|提升.*盈利|怎么.*提升"), "deep"),
    (re.compile(r"排名"), "deep"),
    (re.compile(r"输出.*PPT|PPT|幻灯片|做.*课件"), "ppt"),
    (re.compile(r"Excel|表格"), "excel"),
    # 咨询/方案类 → standard (不能落 fast)
    (re.compile(r"需要考虑|扩张|怎么.*办|如何.*规划|发展路径|战略"), "standard"),
    (re.compile(r"总结|概括|概述|归纳|梳理"), "standard"),
    (re.compile(r"之间.*关系|核心.*论述|如何.*协同|如何.*联动"), "standard"),
    (re.compile(r"分别是什么|三个行业|单店盈利模型|价值主张|如何提炼"), "standard"),
    (re.compile(r"选址.*标准|选址标准|选址.*推荐"), "standard"),
]

def classify(q):
    for pat, level in RULES:
        if pat.search(q):
            return level
    return "fast"

def build_params(body):
    q = body.get("query", "").strip()
    level = classify(q)
    p = PRESETS[level]
    out = dict(body)
    out["query"] = q
    out["mode"] = p["mode"]
    out["ll_keywords"] = [q]   # ★核心优化: query原文当关键词, 跳过LLM提取
    out["hl_keywords"] = []
    for k in ("top_k","chunk_top_k","max_total_tokens"):
        if out.get(k) is None:
            out[k] = p[k]
    out["response_type"] = p["response_type"]  # ★分档格式: fast→Bullet Points, standard/deep→Multiple Paragraphs
    out["enable_rerank"] = False
    if not out.get("user_prompt"):
        out["user_prompt"] = p["user_prompt"]
    return out, level

@app.post("/query")
async def proxy_query(request: Request):
    t0 = time.time()
    body = await request.json()
    q = body.get("query", "").strip()
    if len(q) < 3:
        return JSONResponse({"error":"query too short"}, status_code=400)
    out, level = build_params(body)
    logger.info(f"/query IN level={level} q={q[:30]}")
    try:
        resp = await _http.post(f"{LR}/query", json=out, timeout=180)
        logger.info(f"/query OUT level={level} status={resp.status_code} elapsed={round(time.time()-t0,2)}s q={q[:30]}")
        return JSONResponse(resp.json(), status_code=resp.status_code)
    except Exception as e:
        logger.info(f"/query ERR level={level} err={e} elapsed={round(time.time()-t0,2)}s")
        return JSONResponse({"error": str(e)}, status_code=502)

@app.post("/query/stream")
async def proxy_stream(request: Request):
    t0 = time.time()
    body = await request.json()
    q = body.get("query", "").strip()
    if len(q) < 3:
        return JSONResponse({"error":"query too short"}, status_code=400)
    out, level = build_params(body)
    out["stream"] = True
    logger.info(f"/query/stream IN level={level} q={q[:30]}")
    first_yielded = False
    async def gen():
        nonlocal first_yielded
        async with _http.stream("POST", f"{LR}/query/stream", json=out, timeout=180) as resp:
            async for chunk in resp.aiter_bytes():
                if chunk:
                    if not first_yielded:
                        logger.info(f"/query/stream FIRST_BYTE level={level} elapsed={round(time.time()-t0,2)}s q={q[:30]}")
                        first_yielded = True
                    yield chunk
        logger.info(f"/query/stream DONE level={level} total={round(time.time()-t0,2)}s q={q[:30]}")
    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/health")
async def health():
    return {"status":"ok","lightrag":LR}

@app.get("/")
async def root():
    return {"service":"LightRAG Router","endpoints":["/query","/query/stream","/health"]}

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, default=9622)
    a.add_argument("--lightrag", type=str, default="http://127.0.0.1:9621")
    args = a.parse_args()
    LR = args.lightrag
    _http = httpx.AsyncClient(timeout=httpx.Timeout(180.0))
    print(f"[Router] -> {LR}, port {args.port}", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="info")
