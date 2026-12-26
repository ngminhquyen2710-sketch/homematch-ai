"""Provider-free labeled retrieval/evidence evaluation, separate from extraction."""
import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from src.models.search_contract import SearchCriteria, assess, validate_explanation_claim


def evaluate(dataset_path, results_dir):
    dataset_path=Path(dataset_path)
    raw=dataset_path.read_bytes()
    data=json.loads(raw)
    if not data['cases'] or any(case.get('source_type')!='synthetic' for case in data['cases']):
        raise ValueError('This provider-free baseline accepts explicitly synthetic labels only')
    details=[]
    for case in data['cases']:
        criteria=SearchCriteria.model_validate(case['criteria'])
        scored=[(row,assess(row,criteria)) for row in data['inventory']]
        selected=sorted([(row,result) for row,result in scored if result['eligible']],key=lambda pair:(-pair[1]['soft_score'],pair[0]['id']))
        ids={row['id'] for row,_ in selected}
        expected=set(case['expected_ids'])
        evidence_valid=all(item['passed'] is True and item['property_version']==row['version']
                           for row,result in selected for item in result['hard'])
        exact=ids==expected
        rank_valid='expected_first' not in case or bool(selected) and selected[0][0]['id']==case['expected_first']
        details.append({'id':case['id'],'expected_ids':sorted(expected),'actual_ids':sorted(ids),
                        'exact_retrieval':exact,'source_evidence_valid':evidence_valid,'rank_valid':rank_valid,
                        'precision':len(ids&expected)/len(ids) if ids else float(not expected),
                        'recall':len(ids&expected)/len(expected) if expected else float(not ids),
                        'no_match_correct':bool(ids)==bool(expected)})
    explanation=[]
    rows={row['id']:row for row in data['inventory']}
    for claim in data.get('explanation_cases',[]):
        actual=validate_explanation_claim(rows[claim['property_id']],SearchCriteria(),claim)
        explanation.append({'id':claim['id'],'expected_valid':claim['expected_valid'],'actual_valid':actual,'correct':actual==claim['expected_valid']})
    root=Path(__file__).resolve().parents[2]
    revision=subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True,check=True).stdout.strip()
    report={'created_at':datetime.now(UTC).isoformat(),'revision':revision,
            'dirty_worktree':bool(subprocess.run(['git','status','--porcelain'],cwd=root,capture_output=True,text=True,check=True).stdout.strip()),
            'dataset_sha256':hashlib.sha256(raw).hexdigest(),'model':'none; deterministic search contract v1',
            'contract_source_sha256':hashlib.sha256((root/'src/models/search_contract.py').read_bytes()).hexdigest(),
            'provenance':data['provenance'],'metric_scope':data['scope'],
            'extraction_evaluated':False,'generated_explanation_evaluated':False,'live_provider_evaluated':False,
            'structured_explanation_evidence_cases':explanation,'structured_explanation_evidence_accuracy':sum(item['correct'] for item in explanation)/len(explanation) if explanation else None,
            'cases':len(details),'exact_retrieval_accuracy':sum(item['exact_retrieval'] for item in details)/len(details),
            'source_evidence_accuracy':sum(item['source_evidence_valid'] for item in details)/len(details),
            'details':details}
    results_dir=Path(results_dir)
    results_dir.mkdir(parents=True,exist_ok=True)
    (results_dir/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (results_dir/'report.md').write_text(
        '# Synthetic search contract baseline\n\n'+data['provenance']+'\n\n'+data['scope']+'\n\n'
        +f"Cases: {len(details)}. Exact retrieval: {report['exact_retrieval_accuracy']:.0%}. Source evidence: {report['source_evidence_accuracy']:.0%}.\n\n"
        +f"Structured explanation evidence cases: {len(explanation)}. Correct claim validation: {report['structured_explanation_evidence_accuracy']:.0%}.\n\n"
        +'Extraction, generated explanations and live providers were not evaluated. H2/H3 remain separate gates.\n\n'
        +f"Revision: `{revision}`. Dataset SHA-256: `{report['dataset_sha256']}`.\n",encoding='utf-8')
    if not all(item['correct'] for item in explanation) or not all(item['exact_retrieval'] and item['source_evidence_valid'] and item['rank_valid'] for item in details):
        raise AssertionError('Synthetic retrieval/evidence baseline failed; see report')
    return report
