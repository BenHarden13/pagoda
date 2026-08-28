# 路由服务说明

> 路由是这套系统的"问题分流器"：判断问题难度，按档位调整检索参数，让回答又快又对。
> 生产用的是**两层规则路由**（`router_service_lite.py`）。

---

## 1. 每个文件是干嘛的

| 文件 | 用途 |
|------|------|
| `router_service_lite.py` | **生产版**，两层规则路由（服务器上跑的就是它） |
| `config.yaml` | 规则 / 参数 / 示例的配置（已内嵌进生产版，这个文件是方便看的） |
| `soft_router.py` | 三层软路由原型（规则+KNN+大模型）**备选，没上线** |
| `router.py` | 三层路由另一版原型（规则+KNN+默认档） |
| `compare_router_local.py` | 两层 vs 三层对比测试（本地跑） |
| `test_real_user_questions.py` | 用企业真实问题测路由（本地跑） |

---

## 2. 两层路由怎么工作

```
问题进来
  → 一条条正则去匹配（比如"推导""底层原理" → deep；"总结" → standard）
  → 匹配到哪档，就用哪档的参数
  → 全都没匹配到 → 兜底 fast（当简单题处理）
```

**五档分别适合什么：**

| 档位 | 适合的问题 | 回答风格 |
|------|-----------|---------|
| fast | 什么是XX、XX是什么 | 简短要点 |
| standard | 总结、对比、方案 | 多段论述、有结构 |
| deep | 推导、深度分析、排名 | 结论先行、逻辑链、最全 |
| ppt | 帮我做PPT | 按大纲层次 |
| excel | 给我表格 | Markdown 表格 |

---

## 3. 怎么改规则（最常用的操作）

改 `router_service_lite.py` 里的 `RULES`（或 `config.yaml` 的 `rules`）：

```python
# 例：把"如何选址"归到 standard
(re.compile(r"如何选址|选址建议"), "standard"),
```

**两条铁律：**
1. **顺序敏感**：`ppt` / `excel` 的规则必须放在 `standard` 前面。否则"帮我输出PPT"会被"总结"先抢走，出成普通格式。
2. 加规则 = 加一行正则，改完重启路由（`sudo systemctl restart lightrag-router`）。

---

## 4. 参数档位表（各档用多少上下文）

| 档位 | 找多少概念/关系 | 找多少文本块 | 上下文预算 | 格式 |
|------|---------------|-------------|-----------|------|
| fast | 40 | 12 | 8000 | 要点 |
| standard | 40 | 15 | 22000 | 多段 |
| deep | 50 | 20 | 26000 | 多段 |
| ppt | 40 | 15 | 22000 | 多段 |
| excel | 40 | 15 | 22000 | 多段 |

> 上下文预算越大，找的内容越多、回答越全、也越慢。
> `max_total_tokens` 是**找多少**不是**输出多长**。

---

## 5. 为什么能提速（关键优化）

路由给 LightRAG 传参时，故意：
```python
ll_keywords = [问句原文]   # 用问题本身当检索关键词
hl_keywords = []           # 高层关键词留空
```
这样 LightRAG **跳过"让大模型先提取关键词"这一步**（原本要 5~15 秒），首字从 18 秒降到 2 秒。

副作用：LightRAG 日志会打 `high_level_keywords is empty`——**正常，别管它**。

---

## 6. 本地测试怎么跑

```bash
# 装依赖
pip install fastapi uvicorn httpx numpy pyyaml

# 对比两层 vs 三层
python compare_router_local.py

# 企业真实问题测试
python test_real_user_questions.py
```

---

## 7. 为什么不用三层（KNN+大模型）

`soft_router.py` 三层方案：规则没匹配到时，用语义相似度（KNN）猜，还不确定就让大模型判断。理论更聪明，但：
- **慢**：多一次判断要 200ms~30 秒
- **多故障点**：依赖向量接口 + 大模型接口
- **实测没好到哪去**：16 题两层 15 对、三层 13 对（虽然对比不完全公平，两层是硬编码命中）

**结论：先两层。** 三层留作备选——以后如果规则命中率明显下降（问题类型越来越杂），把示例补够、规则同步后再评估。

---

## 8. 接口（给调用方看的）

```
POST /query          非流式 → {"response": "...", "references": [...]}
POST /query/stream   流式（Dify 用）→ 逐块 {"response": "..."}
GET  /health         → {"status":"ok","lightrag":"..."}
```

- 问题少于 3 个字 → 400 `{"error":"query too short"}`
- 上游（LightRAG）挂了 → 502
