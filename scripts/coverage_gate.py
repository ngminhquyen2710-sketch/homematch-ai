"""Combine only named, complete test evidence; preserve original coverage data."""
import argparse
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from coverage import Coverage

ROOT = Path(__file__).resolve().parents[1]


def integration_evidence(paths, required):
    modules, directories = set(), []
    for path in paths:
        path = Path(path)
        rows = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(rows, dict) and 'results' in rows:
            path = Path(rows['results'])
            rows = json.loads(path.read_text(encoding='utf-8'))
        for row in rows:
            name = row['module']
            if row.get('profile', 'full') != 'full':
                raise ValueError('Smoke evidence cannot certify full integration coverage: ' + name)
            if name in modules or row['exit_code'] != 0:
                raise ValueError('Duplicate or unsuccessful integration module: ' + name)
            modules.add(name)
        directory = path.parent / 'coverage'
        if not list(directory.glob('.coverage.*')):
            raise ValueError('Missing isolated coverage: ' + str(directory))
        directories.append(str(directory))
    if modules != required:
        raise ValueError('Integration module set incomplete or stale: ' + str(sorted(modules ^ required)))
    return directories


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--unit-directory', type=Path, default=ROOT / 'data/unit-coverage')
    parser.add_argument('--unit-results', type=Path, default=ROOT / 'data/unit-results.xml')
    parser.add_argument('--integration-results', type=Path, action='append')
    parser.add_argument('--output', type=Path, default=ROOT / 'data/product-coverage')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    result = {'run_valid': False, 'error': None, 'coverage': {}, 'minimum_overall': 60, 'minimum_src': 60}
    try:
        suites = ET.parse(args.unit_results).getroot()
        if any(int(suite.get(key, '0')) for suite in suites.iter('testsuite') for key in ('failures', 'errors')):
            raise ValueError('Unit test evidence contains failures/errors')
        if not list(suites.iter('testcase')) or not list(args.unit_directory.glob('.coverage.*')):
            raise ValueError('Missing unit cases or parallel coverage')
        classnames = {case.get('classname', '') for case in suites.iter('testcase')}
        missing_units = [path.name for path in (ROOT / 'tests/unit').glob('test_*.py')
                         if not any(name == 'tests.unit.' + path.stem
                                    or name.startswith('tests.unit.' + path.stem + '.') for name in classnames)]
        if missing_units:
            raise ValueError('Unit module evidence incomplete: ' + str(sorted(missing_units)))
        paths = args.integration_results or [ROOT / 'data/pilot-coverage-latest.json']
        required = {path.name for path in (ROOT / 'tests/integration').glob('test_*.py')}
        directories = integration_evidence(paths, required)
        coverage = Coverage(data_file=str(args.output / '.coverage'), config_file=str(ROOT / '.coveragerc'))
        coverage.combine(data_paths=[str(args.unit_directory), *directories], keep=True)
        coverage.save()
        coverage.json_report(outfile=str(args.output / 'coverage.json'))
        coverage.xml_report(outfile=str(args.output / 'coverage.xml'))
        output = io.StringIO()
        result['coverage']['overall'] = coverage.report(file=output)
        for tree in ('src', 'sale_ai', 'ai_ops'):
            result['coverage'][tree] = coverage.report(include=[tree + '/*'], file=io.StringIO())
        (args.output / 'coverage.txt').write_text(output.getvalue(), encoding='utf-8')
        result.update(run_valid=True, integration_modules=len(required),
                      unit_results=str(args.unit_results), integration_results=[str(path) for path in paths])
        result['passed'] = result['coverage']['overall'] >= 60 and result['coverage']['src'] >= 60
        code = 0 if result['passed'] else 1
    except Exception as exc:
        result['error'] = str(exc)
        code = 2
    (args.output / 'gate.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
