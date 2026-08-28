"""30-question benchmark with query routing: simple vs complex."""
import json, urllib.request, time, os

OUT = r"D:\百果园\01_Benchmark\recall_results\lightrag_30q_routed.jsonl"
BENCH = r"D:\百果园\01_Benchmark\benchmark_retrieval_evidence_30.json"
URL = "http://127.0.0.1:9621/query"

# Route definitions - conservative: only clearly simple categories
SIMPLE_CATS = {'原文查询', '问题改写', '不存在答案'}
COMPLEX_CATS = {'阶段总结', '推理答案', '错误假设'}

SIMPLE_PARAMS = {
    'mode': 'mix', 'top_k': 40, 'chunk_top_k': 15,
    'max_total_tokens': 15000, 'enable_rerank': False,
    'user_prompt': '基于两本书内容简明回答。信息不足请说明。',
}
COMPLEX_PARAMS = {
    'mode': 'mix', 'top_k': 60, 'chunk_top_k': 30,
    'enable_rerank': False,
    'user_prompt': '基于两本书内容深度回答。分点清晰，引用案例数据。信息不足请说明不要编造。',
}

with open(BENCH, 'r', encoding='utf-8') as f:
    questions = json.load(f)

# Resume
done_ids = set()
if os.path.exists(OUT):
    with open(OUT, 'r', encoding='utf-8') as f:
        for line in f:
            if line.strip():
                try: done_ids.add(json.loads(line)['benchmark_index'])
                except: pass

pending = [q for q in questions if q['benchmark_index'] not in done_ids]
if not pending:
    # All done - just print stats
    pass
else:
    print(f'Pending: {len(pending)}, already done: {len(done_ids)}')
    print(f'简单路由: {SIMPLE_CATS} ({sum(1 for q in pending if q["category"] in SIMPLE_CATS)}题)')
    print(f'复杂路由: {COMPLEX_CATS} ({sum(1 for q in pending if q["category"] in COMPLEX_CATS)}题)')
    print()

ok = empty = err = 0
t0 = time.time()

for i, q in enumerate(pending):
    cat = q['category']
    params = SIMPLE_PARAMS if cat in SIMPLE_CATS else COMPLEX_PARAMS
    route = 'SIMPLE' if cat in SIMPLE_CATS else 'COMPLEX'

    payload = {'query': q['question']}
    payload.update(params)
    d = json.dumps(payload).encode()

    req = urllib.request.Request(URL, data=d, headers={'Content-Type': 'application/json'})
    try:
        ts = time.time()
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        elapsed = time.time() - ts

        answer = data.get('response', '')
        refs = data.get('references', [])
        ref_files = [r.get('file_path', '') for r in refs]
        status = 'ok' if len(answer) > 20 else 'empty'
        if status == 'ok': ok += 1
        else: empty += 1

        r = {
            'benchmark_index': q['benchmark_index'],
            'category': cat, 'route': route,
            'question': q['question'], 'answer': answer,
            'answer_len': len(answer), 'ref_count': len(refs),
            'ref_files': ref_files, 'time': round(elapsed, 1),
            'status': status,
        }
    except Exception as e:
        err += 1
        r = {
            'benchmark_index': q['benchmark_index'],
            'category': cat, 'route': route,
            'question': q['question'], 'answer': '',
            'answer_len': 0, 'ref_count': 0, 'ref_files': [],
            'time': 0, 'status': f'err:{str(e)[:100]}',
        }

    with open(OUT, 'a', encoding='utf-8') as f:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')

    done_c = len(done_ids) + i + 1
    elapsed_total = (time.time() - t0) / 60
    eta = elapsed_total / (i + 1) * (len(pending) - i - 1) if i > 0 else 0
    print(f'[{done_c:2d}/30] [{route:7s}] [{cat:8s}] {elapsed:5.1f}s | '
          f'ok={ok} e={empty} err={err} | eta {eta:.0f}m | {q["question"][:45]}')

# Final stats
with open(OUT, 'r', encoding='utf-8') as f:
    all_r = [json.loads(l) for l in f if l.strip()]

# Deduplicate
seen = set()
uniq = []
for r in all_r:
    if r['benchmark_index'] not in seen:
        seen.add(r['benchmark_index'])
        uniq.append(r)

simple_r = [r for r in uniq if r.get('route') == 'SIMPLE']
complex_r = [r for r in uniq if r.get('route') == 'COMPLEX']

elapsed_total = (time.time() - t0) / 60

print(f"\n{'='*60}")
print(f"路由 Benchmark 完成 ({len(uniq)}题) in {elapsed_total:.1f}min")
print()

ok_n = sum(1 for r in uniq if r['status'] == 'ok')
print(f'总 OK={ok_n}/{len(uniq)}')

print(f'\n简单路由 ({len(simple_r)}题):')
s_ok = sum(1 for r in simple_r if r['status'] == 'ok')
s_times = [r['time'] for r in simple_r if r['time'] > 0]
s_lens = [r['answer_len'] for r in simple_r if r['answer_len'] > 0]
print(f'  OK={s_ok}/{len(simple_r)}  平均 {sum(s_times)/len(s_times):.0f}s  {sum(s_lens)/len(s_lens):.0f}字')

print(f'\n复杂路由 ({len(complex_r)}题):')
c_ok = sum(1 for r in complex_r if r['status'] == 'ok')
c_times = [r['time'] for r in complex_r if r['time'] > 0]
c_lens = [r['answer_len'] for r in complex_r if r['answer_len'] > 0]
print(f'  OK={c_ok}/{len(complex_r)}  平均 {sum(c_times)/len(c_times):.0f}s  {sum(c_lens)/len(c_lens):.0f}字')

# Token estimate
total_tokens = len(simple_r) * 22000 + len(complex_r) * 42000
print(f'\n估算总token: ~{total_tokens/1000:.0f}k')
print(f'相比全量当前(1260k)节省: ~{(1260000-total_tokens)/1260000*100:.0f}%')
print(f'相比全部优化(660k)多花: ~{(total_tokens-660000)/660000*100:.0f}%')
print(f'\n输出: {OUT}')
