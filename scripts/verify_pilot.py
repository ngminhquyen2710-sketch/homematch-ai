"""Run integration modules against newly created local clusters, never a supplied DB.

Legacy tests require the exact hm_test name; this runner creates it only inside
its own fresh loopback cluster. Tenant modules retain their unique databases and
least-privilege fixtures. Separate processes avoid inherited settings/fixtures.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--module', action='append', help='Integration filename; defaults to every test module')
    parser.add_argument('--postgres-major', type=int, help='Require this installed PostgreSQL major before creating any cluster')
    parser.add_argument('--coverage', action='store_true', help='Accumulate coverage across isolated module processes')
    parser.add_argument('--smoke', action='store_true', help='Run only the reviewed ten integration cases')
    args = parser.parse_args()
    selection = None
    if args.smoke:
        if args.module or args.coverage:
            parser.error('--smoke cannot be combined with --module or --coverage')
        from scripts.ci_smoke import load_manifest
        selection = {Path(path).name: tests for path, tests in load_manifest()['integration'].items()}
    from scripts.postgres_binaries import resolve_postgres_bin
    try:
        binary_directory = resolve_postgres_bin(args.postgres_major)
    except RuntimeError as exc:
        parser.error(str(exc))
    # Parent cluster, child fixtures and pg_dump/pg_restore must use one toolchain.
    os.environ['HM_TEST_POSTGRES_BIN'] = str(binary_directory)
    available = {p.name:p for p in (ROOT/'tests/integration').glob('test_*.py')}
    names = sorted(selection) if selection is not None else args.module or sorted(available)
    if any(name not in available for name in names):
        parser.error('Select existing integration test filenames only')
    output = ROOT/'data'/('pilot-verification-'+uuid4().hex)
    output.mkdir(parents=True, exist_ok=False)
    coverage_dir = output / 'coverage'
    if args.coverage:
        coverage_dir.mkdir()
    cluster_dir=output/'legacy-cluster'
    cluster_dir.mkdir()
    from tests.integration.pilot_database import pilot_cluster
    cluster=pilot_cluster.__wrapped__(SimpleNamespace(mktemp=lambda name:cluster_dir))
    admin, port=next(cluster)
    results=[]
    try:
        for name in names:
            # The only fixed-name database is on this newly allocated port/root.
            with psycopg.connect(admin,autocommit=True) as c:
                c.execute('CREATE DATABASE hm_test OWNER pilot_migration')
            url=f'postgresql://pilot_migration@127.0.0.1:{port}/hm_test'
            env={**os.environ,'APP_ENV':'test','HM_DATABASE_URL':url,'HM_MIGRATION_DATABASE_URL':'',
                'DATABASE_URL':url.replace('postgresql://','postgresql+psycopg://'),
                'HM_TENANT_ENFORCEMENT':'false','HM_RATE_LIMIT_TEST_DATABASE_URL':url,
                'HM_PAYMENT_MODE':'manual_bank','HM_SMTP_HOST':'','HM_MAIL_ENABLED':'false'}
            if args.coverage:
                # Other chats/checks may combine or erase root coverage files.
                # Keep this run's parallel data inside its immutable evidence root.
                env['COVERAGE_FILE'] = str(coverage_dir / '.coverage')
            log=output/(name+'.log')
            temp=output/(name.removesuffix('.py')+'-tmp')
            print(f'RUN {name}',flush=True)
            # Legacy modules expect a pre-migrated test DB. Keep migration URL
            # empty so schema-scoped fixtures migrate their own database_url.
            subprocess.run([sys.executable,'-c','from src.core.database import run_migrations; run_migrations()'],
                cwd=ROOT,env=env,check=True,capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            with log.open('w',encoding='utf-8') as stream:
                command = [sys.executable, '-m', 'coverage', 'run', '--parallel-mode', '-m', 'pytest'] if args.coverage else [sys.executable, '-m', 'pytest']
                nodes = [str(available[name]) + '::' + test for test in selection[name]] if selection is not None else [str(available[name])]
                options = ['--ci-expected-count', str(len(nodes)), '--junitxml', str(output / (name + '.xml'))] if selection is not None else []
                result=subprocess.run([*command,*nodes,'-q','-p','no:cacheprovider',*options,
                    '--basetemp',str(temp)],cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            text=log.read_text(encoding='utf-8')
            summary=next((line for line in reversed(text.splitlines()) if 'passed' in line or 'failed' in line or 'error' in line), 'No pytest summary')
            results.append({'module':name,'exit_code':result.returncode,'summary':summary,'log':str(log)})
            if selection is not None:
                results[-1].update(profile='smoke', selected_tests=selection[name])
            print(f'{name}: {summary}',flush=True)
            with psycopg.connect(admin,autocommit=True) as c:
                c.execute('DROP DATABASE hm_test WITH (FORCE)')
            (output/'results.json').write_text(json.dumps(results,indent=2)+'\n',encoding='utf-8')
        print(f'Results: {output / "results.json"}',flush=True)
        if args.coverage:
            (ROOT / 'data/pilot-coverage-latest.json').write_text(
                json.dumps({'results': str(output / 'results.json')}) + '\n', encoding='utf-8')
        return int(any(r['exit_code'] for r in results))
    finally:
        cluster.close()  # Stops only the pg_ctl cluster started by this runner.


if __name__=='__main__':
    raise SystemExit(main())
