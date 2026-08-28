# 部署说明（怎么把系统跑起来）

> 生产环境：10.201.35.42（腾讯云，Ubuntu 22.04）
> 本文讲两件事：生产环境现在长什么样、从零复现怎么弄。

---

## 1. 生产环境长什么样

```
外部（Dify）──▶ 9621 路由（systemd 服务）──▶ 9623 LightRAG 容器（Docker）──▶ 宝塔 LLM 网关
```

| 组件 | 端口 | 谁在管 |
|------|------|--------|
| 路由 | 0.0.0.0:9621（对外） | systemd（lightrag-router），开机自启 |
| LightRAG | 127.0.0.1:9623（仅本机） | Docker（容器 lightrag-dify） |

**为什么 LightRAG 是 9623 不是 9621？**
LightRAG 容器内部默认 9621，但宿主机 9621 被路由占了，所以映射到 `127.0.0.1:9623`（只让本机访问）。外面访问只能走路由 9621。

---

## 2. 数据（知识库）

`data/` 目录（约 83M）是两本书的图谱 + 向量，**已经构建好的**，装好就能用，不用重新入库：
- 《万店赢利连锁之道》
- 《商业新突破：万利连锁》

**注意：这份数据没放 GitHub**（太大 + 是生成产物）。接手时从服务器拷贝 `data/` 目录，或按第 5 节重新入库。

---

## 3. 从零部署（3 步）

### 第 1 步：LightRAG 容器
```bash
cd deploy
cp .env.example .env        # 填入真实 API key
docker compose up -d
```
> 若宿主机 9621 已被路由占用，把 docker-compose.yml 的端口映射改成 `127.0.0.1:9623:9621`。
> 本仓库的 docker-compose.yml 是默认 9621:9621，按你服务器实际情况改。

### 第 2 步：路由服务（systemd）
把 `router/router_service_lite.py` 传到服务器 `/home/ubuntu/lightrag-router/`，然后：

```bash
# 创建服务文件 /etc/systemd/system/lightrag-router.service
[Unit]
Description=LightRAG Router Service
After=network.target docker.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/lightrag-router
ExecStart=/usr/bin/python3 /home/ubuntu/lightrag-router/router_service.py --port 9621 --lightrag http://127.0.0.1:9623
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target

# 启起来
sudo systemctl daemon-reload
sudo systemctl enable lightrag-router
sudo systemctl start lightrag-router
```

### 第 3 步：验证
```bash
curl http://10.201.35.42:9621/health
# {"status":"ok","lightrag":"http://127.0.0.1:9623"}
curl -X POST http://10.201.35.42:9621/query \
  -H "Content-Type: application/json" \
  -d '{"query":"什么是连锁"}'
```

---

## 4. 接 Dify

在 Dify 里配置外部工具（如果 Dify 那头需要重新接）：
- 地址：`http://10.201.35.42:9621`
- 方法：`POST /query/stream`，请求体 `{"query": "{{用户输入}}", "stream": true}`
- 从返回的 `response` 字段取回答，逐块拼

---

## 5. 如果没有 data/（要重新入库）

```bash
# 上传两本书
curl -X POST http://127.0.0.1:9623/documents/upload \
  -H "Content-Type: multipart/form-data" \
  -F "file=@万店赢利连锁之道-内文四色.md" \
  -F "file=@商业新突破：万利连锁.md"
```
> 会调用大模型抽取实体/关系，**很慢（几小时）、很费 token**。能用服务器上的 data/ 就别重跑。

---

## 6. 配置说明（.env）

| 配置 | 值 | 作用 |
|------|-----|------|
| LLM_MODEL | deepseek-v4-flash | 回答问题的模型 |
| LLM_BINDING_HOST | https://llm-gateway.pagoda.com.cn/v1 | 宝塔网关 |
| EMBEDDING_MODEL | qwen3-embedding:latest | 找内容的向量模型（1024维） |
| CHUNK_SIZE / CHUNK_OVERLAP | 1200 / 100 | 书切成多大的块 |
| LLM_TIMEOUT | 240 | 大模型超时（秒） |

⚠️ ⚠️ **注意**：
- 曾经为了提速加过 `OPENAI_LLM_REASONING_EFFORT=none` + `OPENAI_LLM_MAX_TOKENS=2000`（70秒→14秒），**后来回滚了**（Dify 报错），现在没这两行。
- 想重新提速：看 `docs/LightRAG链路优化方案_首token10秒.md`，先小流量验证。

---

## 7. 常见问题

| 现象 | 怎么处理 |
|------|---------|
| 路由 502 | LightRAG 容器没起来：`docker ps` 看，`docker restart lightrag-dify` |
| Dify 报错 | 先 curl 路由 health；路由正常就是 Dify 平台问题，跟我们无关 |
| 日志 `high_level_keywords is empty` | **正常**，路由故意跳过的 |
| 回答慢 | 命中 deep/standard 档（找得多），或网关限流 |
