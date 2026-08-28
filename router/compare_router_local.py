# -*- coding: utf-8 -*-
"""本地对比: 三层路由(soft_router) vs 生产两层路由(规则+默认)
用有代表性的问题测试三层路由的 KNN/LLM 层是否值得上生产
"""
import sys, json, time, os
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from soft_router import SoftRouter
from router_service_lite import classify as prod_classify

sr = SoftRouter()

# 测试集: 覆盖 规则命中 / 规则未命中(KNN) / KNN不确定(LLM) / 查有无(fast)
tests = [
    # (问题, 期望档位, 备注)
    ("什么是连锁", "fast", "概念定义→fast"),
    ("直营和特许加盟有什么区别", "fast", "对比简答→fast"),
    ("书中对区块链技术有哪些分析和展望", "fast", "查有无→fast(规则未命中,应KNN/LLM判fast)"),
    ("总结四种加盟模式的特点和适用场景", "standard", "总结→standard"),
    ("单店盈利模型的核心要素是什么", "standard", "盈利模型→standard"),
    ("连锁企业进一步扩张需要考虑什么方面", "standard", "扩张→standard"),
    ("推导连锁企业人才复制的底层原理", "deep", "推导→deep"),
    ("书中认为速度为第一优先级这个观点对吗", "deep", "观点对错→deep"),
    ("分析标准化、数智化、品牌化三者之间的关系", "standard", "三者关系→standard(实际可能deep)"),
    ("长沙的美妆闪电仓选址推荐并进行排名", "deep", "选址+排名→deep"),
    ("连锁企业的发展分为几个阶段", "fast", "发展阶段→fast"),
    ("合伙人机制包括哪些类型和案例", "fast", "类型案例→fast"),
    ("三感七觉系统的核心内容和商业价值", "standard", "核心内容→standard"),
    ("存量市场下养生小店如何提升单店盈利能力", "deep", "方案设计→deep"),
    ("输出一份Excel表格的闪电仓选址标准", "excel", "表格→excel"),
    ("以上内容帮我输出PPT", "ppt", "PPT→ppt"),
]

print(f"{'问题':<40} {'期望':<8} {'prod两层':<8} {'三层(soft)':<14} 备注")
print("=" * 110)
prod_correct = sr_correct = 0
for q, expected, note in tests:
    t0 = time.time()
    prod = prod_classify(q)
    t1 = time.time()
    s_level, s_src, s_conf, s_reason = sr.classify(q)
    t2 = time.time()
    pc = "✓" if prod == expected else "✗"
    sc = "✓" if s_level == expected else "✗"
    if prod == expected: prod_correct += 1
    if s_level == expected: sr_correct += 1
    print(f"{q[:36]:<40} {expected:<8} {prod + pc:<9} {s_level}({s_src},{s_conf:.2f}){sc:<7} {note}")

print("=" * 110)
print(f"生产两层路由: {prod_correct}/{len(tests)} 正确")
print(f"三层路由(soft): {sr_correct}/{len(tests)} 正确")
