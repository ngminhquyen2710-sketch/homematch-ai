"""Resume the audit in bounded, per-process disposable PostgreSQL lanes."""
import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--completed',type=Path,required=True)
    parser.add_argument('--workers',type=int,choices=[1,2,3],default=3)
    args=parser.parse_args()
    previous=json.loads(args.completed.read_text(encoding='utf-8-sig'))
    completed={r['module'] for r in previous if r['exit_code']==0}
    names=sorted(p.name for p in (ROOT/'tests/integration').glob('test_*.py') if p.name not in completed and p.name!='test_audit_corrected_contracts.py')
    output=ROOT/'data'/('audit-integration-lanes-'+uuid4().hex)
    output.mkdir()
    groups=[names[i::args.workers] for i in range(args.workers)]
    def run(index,group):
        command=[sys.executable,str(ROOT/'scripts/verify_pilot.py')]
        for name in group:
            command.extend(['--module',name])
        log=output/f'lane-{index}.log'
        with log.open('w',encoding='utf-8') as stream:
            process=subprocess.run(command,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        text=log.read_text(encoding='utf-8')
        match=re.search(r'Results: (.+results\.json)',text)
        rows=json.loads(Path(match[1]).read_text()) if match else []
        return {'lane':index,'modules':group,'exit_code':process.returncode,'log':str(log),'results':match[1] if match else None,'rows':rows}
    print('Evidence: '+str(output),flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(run,i,group) for i,group in enumerate(groups) if group]
        result=[]
        for future in futures:
            lane=future.result()
            result.append(lane)
            (output/'lanes.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
            print(f"Lane {lane['lane']}: exit {lane['exit_code']} ({len(lane['rows'])} modules)",flush=True)
    (output/'results.json').write_text(json.dumps(previous+[r for lane in result for r in lane['rows']],indent=2),encoding='utf-8')
    return int(any(r['exit_code'] for r in result))
if __name__=='__main__':
    raise SystemExit(main())
