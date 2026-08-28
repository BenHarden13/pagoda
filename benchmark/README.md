# 测评说明

> 这套库是用来验证"回答质量够不够好"的：题库 + 跑分脚本 + 结果报告。

---

## 1. 题库

| 文件 | 说明 |
|------|------|
| `题库/benchmark题库_300题.json` | 300 题（机器可读） |
| `题库/benchmark题库_300题.md` | 300 题（人看的） |

300 题构成：概念 100 / 案例 70 / 关系 55 / 数字 25 / 模式 20 / 全书 30。
全部来自两本书：《万店赢利连锁之道》《商业新突破：万利连锁》。

> 另外还有 30 题版和企业真实反馈 11 题，原始数据在服务器/本地工作目录（见第 4 节）。

---

## 2. 脚本干什么的

| 脚本 | 干嘛的 |
|------|--------|
| `run_30q_benchmark.py` | 30 题基础跑分 |
| `run_30q_routed.py` | 30 题**走路由**跑分（验证路由分档后质量） |
| `run_router_ab_30q.py` | 有路由 vs 没路由 的对比（30题） |
| `run_router_live_full11.py` | 企业真实 11 题实测（线上） |
| `run_benchmark_local.py` | 本地全量跑分 |
| `run_lightrag_remote_benchmark.py` | 打远程 LightRAG 跑分 |
| `run_kg_offline_recall_test.py` | 离线测"能不能找到该找的内容"（召回） |
| `run_recall_test.py` | 召回测试（走 Dify 链路） |
| `run_dify_benchmark.py` | 打 Dify 链路测评 |
| `run_dify_param_experiment.py` | 参数实验 |
| `run_robust.py` | 稳不稳测试 |
| `watchdog.py` | 监控 |

---

## 3. 怎么跑

```bash
# 前提：LightRAG 已经在跑（见 deploy/README.md）

# 30 题走路由
python run_30q_routed.py --base http://10.201.35.42:9621

# 本地基准
python run_benchmark_local.py

# 有路由 vs 没路由
python run_router_ab_30q.py
```

> 每个脚本开头有常量（LightRAG 地址、题库路径、输出目录），按你的环境改。脚本没做成"改参数就通用"的，接手时看一下开头几行。

---

## 4. 结果去哪看

- `../docs/`：路由说明 + 提速方案（核心文档）
- 测评原始结果（30 题证据、300 题结果、企业 11 题反馈）在**服务器和本地工作目录**里，仓库只保留题库和脚本，不塞过程数据。

---

## 5. 测评口径（重要）

- **质量测评**：看回答事实对不对、有没有依据（evidence），不只对答案
- **召回测评**：看该找到的内容找没找到（Hit@1 指标）
- **路由测评**：看问题分档对不对、走路由后质量掉没掉

接手后台跑一次 30 题（`run_30q_routed.py`）就能摸清楚系统现状。
