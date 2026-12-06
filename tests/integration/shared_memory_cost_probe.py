"""Pure local prompt cost probe. Optional tiktoken is a development dependency."""
import json
import hashlib
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from shared_memory_tools import shared_memory_instruction
from shared_memory_guidance import MANAGED_GUIDANCE


def main():
    scope={'room_id':'room','space_id':'space','team_id':'team','task_id':'task',
        'roles':{'lead':{'handle':'literature-review-lead','agent_id':'agt-vf0j1gk6fw'},
                 'reader':{'handle':'研究员','agent_id':'agt-vf0wv5tlwr'}},
        'shared_memory_policy':{'writer_member_id':'lead','mode':'all_members','policy_version':2}}
    reviews=[{'request_id':hashlib.sha256(('receipt-'+str(i)).encode()).hexdigest(),
              'actor':{'handle':'研究员'}} for i in range(1,4)]
    cases={'administrator':('lead',()),'member':('reader',()),'administrator_three_reviews':('lead',reviews)}
    try:
        import tiktoken
        tokenizers={name:tiktoken.get_encoding(name) for name in ('cl100k_base','o200k_base')}
    except ImportError:
        tokenizers={}
    results={}
    for name,(member,inbox) in cases.items():
        hint=shared_memory_instruction(scope,member,inbox)
        assert len(hint.encode())<=1536
        samples=[]
        for _ in range(10000):
            start=time.perf_counter_ns()
            shared_memory_instruction(scope,member,inbox)
            samples.append((time.perf_counter_ns()-start)/1000000)
        results[name]={'hint_utf8_bytes':len(hint.encode()),'samples':len(samples),
            'p50_ms':round(statistics.median(samples),6),'p95_ms':round(sorted(samples)[9499],6),
            'tokens':{n:{'hint':len(enc.encode(hint)),'native_block':len(enc.encode(MANAGED_GUIDANCE)),
                         'combined':len(enc.encode(hint+'\n'+MANAGED_GUIDANCE))}
                      for n,enc in tokenizers.items()}}
    print(json.dumps({'scope':'pure hint construction only; excludes existing network admission/verification',
        'added_per_turn_network_calls':0,'added_model_rounds':0,'native_guidance_utf8_bytes':len(MANAGED_GUIDANCE.encode()),
        'tokenizer_package':getattr(tiktoken,'__version__',None) if tokenizers else None,'cases':results},ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
