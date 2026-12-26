"""Local, inspectable reports; completion and quality stay separate."""
import html
import json
from pathlib import Path
from statistics import mean

from eval.quality.metrics import aggregate

AI_KEYS = ("answer_relevancy", "faithfulness", "contextual_precision", "contextual_recall", "task_completion")
RAG_KEYS = ("precision_at_k", "recall_at_k", "ndcg_at_k", "hard_violation_rate")


def summarize(captures, judged, rag, planned, errors):
    ai = aggregate([row["scores"] for row in judged], AI_KEYS, planned=planned,
                   thresholds={"answer_relevancy": .7, "faithfulness": .7,
                               "contextual_precision": .6, "contextual_recall": .6, "task_completion": .7})
    modes = {mode: sum(c["output"]["mode"] == mode for c in captures)
             for mode in sorted({c["output"]["mode"] for c in captures})}
    isolated = [row["metrics"] for row in rag if row["mode"] == "reference"]
    actual = [row["metrics"] for row in rag if row["mode"] == "actual"]
    summary = {"planned_cases": planned, "captured_cases": len(captures), "judged_cases": len(judged),
               "complete": len(captures) == planned and len(judged) == planned and not errors,
               "ai": ai, "rag_reference": aggregate(isolated, RAG_KEYS, planned=planned),
               "rag_actual": aggregate(actual, RAG_KEYS, planned=planned), "output_modes": modes,
               "extraction_exact_rate": sum(c["extraction"]["exact"] for c in captures) / len(captures) if captures else None,
               "blocked_drafts": sum(bool(c["output"].get("blocked")) for c in captures),
               "no_match_correct_reference": sum(row["no_match_correct"] for row in isolated) / len(isolated) if isolated else None,
               "hard_violations_reference": sum(row["hard_violation_count"] for row in isolated),
               "hard_violations_actual": sum(row["hard_violation_count"] for row in actual),
               "stale_evidence_reference": sum(row["stale_evidence_count"] for row in isolated),
               "errors": errors,
               "limitations": ["Custom batched verdict rubric, not stock DeepEval metrics or human-calibrated quality.",
                               "Initial fixtures are synthetic; eligibility labels are not semantic relevance labels.",
                               "No nDCG or semantic-quality claim without independent ranking labels and descriptive inventory.",
                               "One snapshot per selected case, not a sequential multi-turn interaction benchmark."]}
    summary["ai_by_output_mode"] = {
        mode: aggregate([row["scores"] for row in judged if any(c["id"] == row["id"] and c["output"]["mode"] == mode for c in captures)],
                        AI_KEYS, planned=count) for mode, count in modes.items()}
    summary["no_match_reference"] = {"cases": sum(not r["expected_ids"] for r in isolated),
                                    "accuracy": mean(r["no_match_correct"] for r in isolated if not r["expected_ids"])
                                    if any(not r["expected_ids"] for r in isolated) else None}
    summary["no_match_actual"] = {"cases": sum(not r["expected_ids"] for r in actual),
                                 "accuracy": mean(r["no_match_correct"] for r in actual if not r["expected_ids"])
                                 if any(not r["expected_ids"] for r in actual) else None}
    return summary


def write_report(directory, manifest, summary, judged, rag, calibration):
    directory = Path(directory)
    def save(name, data):
        (directory / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    save("manifest.json", manifest)
    save("summary.json", summary)
    save("judgments.json", judged)
    save("retrieval.json", rag)
    save("calibration.json", calibration)
    def percent(value):
        return "Not measured" if value is None else f"{value:.1%}"
    def table(section):
        names = {"precision_at_k": "Property precision@3", "recall_at_k": "Property recall@3", "ndcg_at_k": "nDCG@3",
                 "answer_relevancy": "Answer relevancy", "faithfulness": "Faithfulness", "task_completion": "Task completion",
                 "contextual_precision": "Contextual precision", "contextual_recall": "Contextual recall", "hard_violation_rate": "Hard-constraint violation rate"}
        rows = "".join(f"<tr><td>{html.escape(names.get(key, key))}</td><td>{percent(value['mean'])}</td>"
                       f"<td>{value['scored']}/{summary['planned_cases']}</td>"
                       f"<td>{percent(value['threshold_pass_rate'])}</td></tr>"
                       for key, value in section["metrics"].items())
        return "<table><thead><tr><th>Metric</th><th>Mean</th><th>Scored cases</th><th>Above reference threshold</th></tr></thead><tbody>" + rows + "</tbody></table>"
    details = "".join(f"<details><summary>{html.escape(row['id'])}</summary>"
                      f"<pre>{html.escape(json.dumps(row, ensure_ascii=False, indent=2))}</pre></details>" for row in judged)
    markup = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HomeMatch AI and RAG quality</title><style>
:root{{color-scheme:light}}body{{font:16px/1.6 system-ui,sans-serif;color:#18332a;background:#f5f7f3;margin:0}}
main{{max-width:1050px;margin:auto;padding:32px 20px}}h1{{font-size:32px;line-height:1.2}}h2{{margin-top:40px}}
.status{{padding:16px;border-left:5px solid #306e52;background:#e6eee4}}table{{width:100%;border-collapse:collapse;background:white}}
th,td{{padding:12px;text-align:left;border-bottom:1px solid #d9e2d8;overflow-wrap:anywhere}}th{{font-size:14px}}table{{table-layout:fixed}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
details{{margin:12px 0;background:white;padding:12px}}a{{color:#285c44}}@media(max-width:600px){{table{{font-size:12px}}th,td{{padding:6px}}}}
</style><main><p>HomeMatch / measurement evidence</p><h1>AI and RAG quality</h1>
<p class="status"><strong>{'Complete selected-case measurement' if summary['complete'] else 'Incomplete measurement'}</strong><br>
Captured {summary['captured_cases']}/{summary['planned_cases']}; judged {summary['judged_cases']}/{summary['planned_cases']}.
Requests {manifest['budget']['requests_used']}/{manifest['budget']['limit']}; maximum {manifest['budget']['rpm_limit']} RPM.
Completion is not a passing quality result.</p>
<p>Rubric: {html.escape(manifest['rubric_version'])}. Custom scores; thresholds are reference values pending calibration.</p>
<p>Generator: {html.escape(str(manifest.get('generator_provider', 'recorded')))} / {html.escape(str(manifest.get('generator_model', 'recorded')))}.
Selection: {html.escape(manifest['generator_selection'])}. { 'Provider experiment; does not certify production Mistral.' if manifest['generator_selection'] == 'gemini-experiment' else '' }</p>
<h2>AI answer quality</h2>{table(summary['ai'])}
<p>Exact extraction: {percent(summary['extraction_exact_rate'])}. Output modes: {html.escape(str(summary['output_modes']))}.</p>
<h2>RAG: reference criteria</h2>{table(summary['rag_reference'])}
<h2>RAG: actual extracted criteria, first strict retrieval</h2>{table(summary['rag_actual'])}
<p>Relaxed searches are saved separately in captures. Mandatory violations: reference {summary['hard_violations_reference']}, actual {summary['hard_violations_actual']}.</p>
<p>No-match correctness: reference {percent(summary.get('no_match_reference', dict(accuracy=None))['accuracy'])},
actual {percent(summary.get('no_match_actual', dict(accuracy=None))['accuracy'])}. No-match cases are separate from recall; a false positive still reduces precision.</p>
<p>Reference mapping gaps: {html.escape(str(summary.get('reference_mapping_errors', [])))}.<br>
Actual cases without a strict search: {html.escape(str(summary.get('actual_no_search_cases', [])))}.<br>
Semantic executions: {summary.get('semantic_executions', 0)}. nDCG requires independently graded relevance labels.</p>
<h2>Scope and missing coverage</h2><ul>{''.join('<li>'+html.escape(v)+'</li>' for v in summary['limitations'])}</ul>
<pre>{html.escape(json.dumps(summary['errors'], ensure_ascii=False, indent=2))}</pre>
<pre>{html.escape(json.dumps([e for e in manifest['budget']['events'] if e['status'] == 'ERROR'], ensure_ascii=False, indent=2))}</pre>
<h2>Inspect case judgments</h2>{details}<p><a href="summary.json">Summary JSON</a> · <a href="manifest.json">Run identity and request ledger</a> · <a href="captures.jsonl">Actual application captures</a> · <a href="retrieval.json">Retrieval evidence</a></p></main></html>"""
    (directory / "report.html").write_text(markup, encoding="utf-8")
