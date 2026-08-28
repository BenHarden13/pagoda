# LightRAG 查询路由说明

> 生产环境：`10.201.35.42:9621`（systemd: lightrag-router）
> 更新：2026-08-27

---

## 1. 现状

Dify → 路由 `:9621` → LightRAG `:9623` → 宝塔 LLM 网关。

路由做的事：判断问句属于哪一档（fast / standard / deep / ppt / excel），按档注入检索参数，再转发给 LightRAG。本身不检索、不生成，纯转发。

目前的部署是**两层规则路由**。另有一个**三层软路由**原型（本地 `soft_router.py`，未上线），两种方案都列在下面。

---

## 2. 方案一：两层规则路由（生产在用）

### 2.1 逻辑

```
问句 → 规则层（正则按顺序匹配，命中即返回档位） → 全不中则兜底 fast
```

两层 = 规则层 + 默认层。纯正则，不调网络。

**规则表**（18 条，从上到下优先级递减）：

| 档位 | 规则 | 例 |
|------|------|-----|
| deep | `推导\|底层原理\|底层逻辑\|内在规律\|内在逻辑` | 推导人才复制的底层原理 |
| deep | `书中认为.*对吗\|这个观点对吗\|是否意味着` | 书中认为速度为第一优先级，对吗 |
| deep | `发生了.*质变\|演进.*规律\|说明了什么` | 盈利模式发生了什么质变 |
| deep | `完整框架\|体系.*构建\|系统.*阐述` | 体系如何构建 |
| deep | `十定\|资深.*咨询师\|请帮我分析\|提升.*盈利` | 养生小店如何提升单店盈利 |
| deep | `排名` | 前5名企业排名分析 |
| ppt | `输出.*PPT\|PPT\|幻灯片\|做.*课件` | 以上内容帮我输出PPT |
| excel | `Excel\|表格` | 输出一份Excel选址标准 |
| standard | `需要考虑\|扩张\|怎么.*办\|如何.*规划\|战略` | 进一步扩张需要考虑什么 |
| standard | `总结\|概括\|概述\|归纳\|梳理` | 总结四种加盟模式 |
| standard | `之间.*关系\|核心.*论述\|如何.*协同` | 三者之间的关系 |
| standard | `分别是什么\|三个行业\|单店盈利模型\|价值主张` | 单店盈利模型核心要素 |
| standard | `选址.*标准\|选址标准\|选址.*推荐` | 闪电仓选址标准 |
| fast | （兜底） | 什么是连锁 |

### 2.2 速度

| 环节 | 耗时 |
|------|------|
| 规则命中 / 未命中兜底 | 0ms（纯正则） |
| **路由总开销** | **≈ 0ms** |

### 2.3 优缺点

- 零延迟；零外部依赖（不依赖 embedding / LLM 可用性）；可解释（命中哪条规则一目了然）；加正则即可累积。
- 规则没命中的问题只会落 fast，没有"智能"兜底。

---

## 3. 方案二：三层软路由（本地原型）

代码：`01_Benchmark/query_router/soft_router.py`，未上生产。

### 3.1 逻辑

```
问句 → ①规则层（13条正则，config.yaml）
     → ②KNN层：embedding 相似度匹配 knn_examples，置信度 ≥ 0.55 返回
     → ③LLM层：KNN 置信度不足时调 deepseek 三分类（fast/standard/deep）
     → 兜底：LLM 失败 → standard
```

- KNN：问句向量和预存的示例向量（每档 10~13 条）算余弦相似度，top-5 投票，置信度取平均相似度。
- LLM：提示词三分类，`max_tokens=50`。

### 3.2 速度

| 环节 | 耗时 |
|------|------|
| 规则命中 | 0ms |
| KNN | +200ms~2s（1 次 embedding 调用） |
| LLM | +2~30s（1 次 deepseek 分类，超时上限 30s） |
| **路由总开销** | **0ms ~ 30s+** |

### 3.3 优缺点

- 能处理规则没覆盖的问题（KNN 相似度 + LLM 语义判断），理论上覆盖更全。
- 有延迟（KNN 200ms~2s，LLM 最慢 30s）；多两个故障点（embedding API、LLM 分类）；黑盒不可解释；当前原型示例集太小、规则集没同步，兜底效果还没发挥出来（见 4.2）。

---

## 4. 两种方案实测对比

### 4.1 速度

| 场景 | 两层 | 三层 |
|------|------|------|
| 规则命中（约 82%） | 0ms | 0ms |
| 规则未命中（约 18%） | 0ms（兜底 fast） | +200ms~30s |
| 最坏 | 0ms | 30s+ |

### 4.2 准确率（16 题人工标注）

> 注：两层是硬编码正则，规则命中的题必然准；三层是 KNN/LLM 语义判断，天生会"猜"。**这个对比不能说明三层技术差**——两层准是因为规则直接覆盖了这些题，不是因为它更聪明。三层的价值要看**规则没命中的题**它兜底得怎么样。

先说清楚两种方案的判定机制差别：

- **两层**：命中正则 = 100% 按规则走；未命中 = 直接兜底 fast。准确率来自"规则覆盖面"，不来自判断力。
- **三层**：未命中规则时 KNN 相似度猜，置信度不够再让 LLM 判断。准确率来自"判断力"。

实测 16 题结果：

| 方案 | 正确数 | 准确率 |
|------|--------|--------|
| 两层（正则兜底） | 15/16 | 93.8% |
| 三层（KNN/LLM） | 13/16 | 81.3% |

三层的 3 个误判都在**规则未命中**的题上（这正是它该发挥的地方）：
- "书中对区块链有哪些分析"（应 fast）→ KNN 判 deep
- "连锁企业进一步扩张考虑什么"（应 standard）→ 三层用的 config.yaml 缺"扩张"规则，KNN 判 fast
- "三感七觉核心内容"（应 standard）→ KNN 判 deep

两个事实：
1. 第三题两层也错了（没有"核心内容"规则，兜底 fast），说明两层同样有盲区。
2. 三层误判主要是 **KNN 示例覆盖不足**（`knn_examples` 每档只有 10~13 条，不够代表真实问法），不是 KNN 机制本身不行。

**所以三层当前"输"在两点，都不是原理问题：示例集太小 + 规则集没和生产同步。** 如果补齐示例、同步规则，KNN/LLM 层在规则盲区上的兜底是值得的；当前测试只说明"现在的三层原型还不到位"。

### 4.3 真实企业用户 11 题

两层和三层判定结果完全一致：

- 规则命中率 9/11 = 82%
- 分布：fast 2 / standard 4 / deep 3 / ppt 1 / excel 1（两层、三层相同）

剩余 2 题（"什么是连锁"、"可以直接下载吗"）两层兜底 fast，正确。KNN/LLM 层在企业真实问题上没有产生额外价值。

### 4.4 依赖与维护

| 维度 | 两层 | 三层 |
|------|------|------|
| 外部依赖 | 无 | embedding API + LLM API |
| 故障点 | 0 新增 | 2 新增 |
| 维护 | 加正则 | 维护示例集 + 调阈值 + 调提示词 |
| 可解释性 | 高 | 低 |

---

## 5. 分档对回答质量的影响（实测）

同一问题分别套三档参数，直调 LightRAG：

**问题1：什么是连锁**

| 档位 | 耗时 | 长度 | 情况 |
|------|------|------|------|
| fast | 0.5s | 362字 | 要点式，0引用 |
| standard | 5.2s | 620字 | 分层论述，2引用 |
| deep | 12.1s | 1449字 | 结论+三层面，对简单题过度 |

**问题2：三行业单店盈利模型**

| 档位 | 耗时 | 长度 | 情况 |
|------|------|------|------|
| fast | 19.9s | 619字 | 有区分但 0 引用，偏浅 |
| standard | 37.3s | 1491字 | 对比表格+案例依据，明显更好 |
| deep | 23.5s | 2135字 | 结论+方法论框架，最深 |

**问题3：人才复制底层原理**

| 档位 | 耗时 | 长度 | 情况 |
|------|------|------|------|
| fast | 13.4s | 734字 | 链路简答，不深 |
| standard | 25.3s | 2082字 | 逻辑起点+机制拆解，2引用 |
| deep | 0.5s | 2431字 | 完整推导（命中缓存） |

档位分错的实际后果：咨询/对比/推理类问题落 fast 会引用缺失、答得浅；简单问题落 deep 白等 10s+。

---

## 6. 结论

**生产保持两层规则路由。** 理由：路由 0ms；当前问题分布下规则命中率 82%，兜底影响面小；零外部依赖；加正则即可持续优化，符合速度优先的目标。

**三层软路由先不上，作为后续备选。** 不是三层原理不行，而是当前原型还不到位（KNN 示例集太小、规则集没和生产同步），在规则盲区上的兜底效果没验证出来。等规则命中率明显下降、正则覆盖不过来时，把示例和规则补好后重新评估；LLM 层不建议（30s 超时风险）。三层原型保留在本地 `soft_router.py`。

---

## 7. 技术细节

### 7.1 五档参数

| 档位 | mode | top_k | chunk_top_k | max_total_tokens | response_type |
|------|------|-------|-------------|------------------|---------------|
| fast | mix | 40 | 12 | 8000 | Bullet Points |
| standard | mix | 40 | 15 | 22000 | Multiple Paragraphs |
| deep | mix | 50 | 20 | 26000 | Multiple Paragraphs |
| ppt | mix | 40 | 15 | 22000 | Multiple Paragraphs |
| excel | mix | 40 | 15 | 22000 | Multiple Paragraphs |

- `max_total_tokens` 是上下文预算，不是输出限制。
- `response_type`：fast 用要点式，其余多段论述。
- `user_prompt`：每档一份咨询顾问人设+场景指令。

### 7.2 两个关键实现点

**跳过 LLM 关键词提取**：

```python
out["ll_keywords"] = [q]   # 问句原文当低层关键词
out["hl_keywords"] = []    # 高层留空
```

默认 LightRAG 会先调 LLM 提取关键词（额外 5~15s），这里直接跳过，首 token 从 ~18s 降到 ~2s。LightRAG 日志出现 `high_level_keywords is empty` 是正常现象。

**参数注入优先级**：客户端显式传参 > 档位预设 > 默认值。但 `mode`、`ll_keywords`、`hl_keywords`、`response_type`、`enable_rerank` 恒被覆写，`top_k`、`chunk_top_k`、`max_total_tokens`、`user_prompt` 客户端可覆盖。

### 7.3 接口

```
POST /query         非流式，返回 {"response": "...", "references": [...]}
POST /query/stream  SSE 流式，逐块 {"response": "..."}，Dify 用这个
GET  /health        {"status":"ok","lightrag":"http://127.0.0.1:9623"}
```

query 少于 3 字符返回 400 `{"error":"query too short"}`；上游不可达返回 502。

### 7.4 部署

```bash
# /etc/systemd/system/lightrag-router.service
[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/lightrag-router
ExecStart=/usr/bin/python3 /home/ubuntu/lightrag-router/router_service.py --port 9621 --lightrag http://127.0.0.1:9623
Restart=always
RestartSec=5

sudo systemctl daemon-reload
sudo systemctl enable lightrag-router
sudo systemctl start lightrag-router
curl http://10.201.35.42:9621/health
```

### 7.5 日志

```bash
sudo journalctl -u lightrag-router -f
# /query/stream IN  level=fast            ← 命中档位
# /query/stream FIRST_BYTE elapsed=1.3s   ← 首 token
# /query/stream DONE  total=3.45s         ← 总耗时
```

### 7.6 文件位置

**服务器（生产）**：

| 项 | 位置 |
|----|------|
| 生产 Router 代码 | `/home/ubuntu/lightrag-router/router_service.py` |
| systemd 单元 | `/etc/systemd/system/lightrag-router.service` |
| 运行日志 | `/home/ubuntu/lightrag-router/router.log` |

**本地（`D:\百果园\01_Benchmark\query_router\`）**：

| 文件 | 说明 |
|------|------|
| `router_service_lite.py` | **生产用源码**（两层，与服务器版一致） |
| `soft_router.py` | 三层软路由原型（规则+KNN+LLM，未上线） |
| `router.py` | 三层路由原型（规则+KNN+默认，读 config.yaml） |
| `router_service.py` | 早期单文件版（比 lite 版早，非当前生产） |
| `config.yaml` | 原始配置（规则/预设/KNN示例，已内嵌进 lite 版） |
