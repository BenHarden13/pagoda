# -*- coding: utf-8 -*-
"""用真实企业用户 11 题验证规则层覆盖率 + 各层判定"""
import sys, os, json
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from router_service_lite import classify as prod_classify, RULES
from soft_router import SoftRouter

sr = SoftRouter()

with open(r"D:\百果园\user_questions.json", encoding="utf-8") as f:
    user_qs = json.load(f)

print(f"真实企业用户问题 {len(user_qs)} 题 — 规则层覆盖率测试")
print("=" * 100)

rule_hits = 0
prod_levels = {}
soft_levels = {}
for item in user_qs:
    q = item["question"]
    # 生产两层路由
    prod = prod_classify(q)
    # soft 三层路由
    s_level, s_src, s_conf, s_reason = sr.classify(q)
    # 是否规则命中
    hit = any(pat.search(q) for pat, _ in RULES)
    if hit: rule_hits += 1
    prod_levels[prod] = prod_levels.get(prod, 0) + 1
    soft_levels[s_level] = soft_levels.get(s_level, 0) + 1
    print(f"{'规则✓' if hit else '规则✗':<5} prod={prod:<9} soft={s_level}({s_src}) | {q[:50]}")

print("=" * 100)
print(f"规则层命中率: {rule_hits}/{len(user_qs)} = {rule_hits/len(user_qs)*100:.0f}%")
print(f"生产两层分布: {prod_levels}")
print(f"三层soft分布: {soft_levels}")
