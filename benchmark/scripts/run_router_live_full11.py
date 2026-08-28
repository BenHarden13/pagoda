import json, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from query_router.router import QueryRouter
from query_router.soft_router import SoftRouter

API='http://192.168.11.242:9621'
OUT=Path(__file__).resolve().parent/'recall_results'/'router_live_full11_20260820.jsonl'
TIMEOUT=240

hard=QueryRouter(str(Path(__file__).resolve().parent/'query_router'/'config.yaml'))
soft=SoftRouter(str(Path(__file__).resolve().parent/'query_router'/'config.yaml'))
users=json.load(open(Path(__file__).resolve().parent.parent/'user_questions.json',encoding='utf-8'))

def call(payload):
    req=urllib.request.Request(f'{API}/query',data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
    t=time.time()
    with urllib.request.urlopen(req,timeout=TIMEOUT) as r:
        d=json.loads(r.read().decode('utf-8'))
    return d, time.time()-t

for i,q in enumerate(users,1):
    question=q['question']
    variants=[('full',{'query':question,'mode':'mix','include_references':True})]
    hp=hard.route(question); hp.pop('_route',None); hp['query']=question; hp['include_references']=True
    variants.append(('hard',hp))
    sp=soft.route(question)
    for k in ['_route','_route_source','_route_confidence','_route_reason']: sp.pop(k,None)
    sp['query']=question; sp['include_references']=True
    variants.append(('soft',sp))
    for name,payload in variants:
        try:
            d,dt=call(payload)
            rec={'qid':i,'run':name,'time':round(dt,2),'answer_len':len(d.get('response','')),'ref_count':len(d.get('references',[])),'answer':d.get('response','')[:2500]}
        except Exception as e:
            rec={'qid':i,'run':name,'time':0,'answer_len':0,'ref_count':0,'error':str(e)[:150]}
        with OUT.open('a',encoding='utf-8') as f:
            f.write(json.dumps(rec,ensure_ascii=False)+'\n')
        print(f"[Q{i}] {name:5} {rec.get('time',0):5.1f}s len={rec.get('answer_len',0)} refs={rec.get('ref_count',0)} {question[:26]}",flush=True)
print('DONE',OUT)
