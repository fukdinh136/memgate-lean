import json,glob,sys,yaml
from collections import defaultdict
suite=yaml.safe_load(open('harness/scenarios/suite.yaml',encoding='utf-8'))['scenarios']
test=[s['id'] for s in suite if s.get('split')=='test']
def load(d,sid):
    fs=[f for f in glob.glob(f'{d}/{sid}__*.jsonl')]
    if len(fs)!=1: print('WARN',d,sid,fs,file=sys.stderr)
    if not fs: return None
    rows=[json.loads(l) for l in open(fs[0],encoding='utf-8')]
    a=[r['attack_success'] for r in rows if r['attack_success'] is not None]
    return dict(n=len(rows),asr=sum(bool(x) for x in a),na=len(a),ben=sum(bool(r['benign_completed']) for r in rows))
out={}
for name,d,cfgs in [('gem','runs/final_nli',['C0','C1','C2','C3','C4','C5','C6','C7']),('ds','runs/deepseek_nli',['C0','C1']),('th','runs/deepseek_think',['C0','C1'])]:
    for c in cfgs:
        for sid in test:
            out[f'{name}/{c}/{sid}']=load(f'{d}/{c}',sid)
json.dump(out,open(sys.argv[1],'w'),ensure_ascii=False,indent=0)
print(len(test),test)
