"""Render a standalone, read-only engineering quality report to stdout."""
from html import escape
import os
import re
from typing import get_args

from backend.intelligence import snapshot
from backend.models import Repository
from backend.store import make_engine


def text(value):
    return escape(str(value) if value is not None else 'Not available', quote=True)


def run_link(repo, run):
    if repo in get_args(Repository) and isinstance(run, str) and re.fullmatch(r'[0-9]{1,20}', run):
        return f'<a href="https://github.com/kartikeya27/{text(repo)}/actions/runs/{run}">{run}</a>'
    return text(run)


def table(headers, rows):
    return ('<div class="table-wrap"><table><thead><tr>' + ''.join(f'<th scope="col">{text(h)}</th>' for h in headers)
            + '</tr></thead><tbody>' + (''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in row) + '</tr>' for row in rows)
              if rows else f'<tr><td colspan="{len(headers)}">No records in this dataset.</td></tr>') + '</tbody></table></div>')


def render(data):
    obs, reg, risk = data['observations'], data['regression'], data['risk']
    total = sum(obs[k] for k in ('passed', 'failed', 'skipped'))
    executed = obs['passed'] + obs['failed']
    rate = f'{100 * obs["passed"] / executed:.2f}%' if executed else 'Not available'
    metrics = [('Historical observations', total), ('Historical pass rate (excluding skips)', rate),
               ('Classified historical failures', sum(data['classifications'].values())),
               ('New regression candidates', reg['new_regression_candidates']),
               ('Recovered infrastructure signatures', reg['recovered_infrastructure_signatures']),
               ('Potential flaky tests', data['flaky_count'])]
    cards = ''.join(f'<article><span>{text(k)}</span><strong>{text(v)}</strong></article>' for k,v in metrics)
    outcomes = table(['Passed','Failed','Skipped'], [[text(obs[k]) for k in ('passed','failed','skipped')]])
    categories = table(['Observed failure signature','Count'], [[text(k),text(v)] for k,v in sorted(data['classifications'].items(), key=lambda p:(-p[1],p[0]))])
    baseline = table(['Metric','Count'], [[text(k.replace('_',' ')),text(v)] for k,v in reg.items()])
    priorities = table(['Priority','Repository','Device','Latest run','Baseline run','Reason','Policy'], [
        [text(d['priority']),text(d['repository']),text(d['environment']),run_link(d['repository'],d['latest_run_id']),
         run_link(d['repository'],d['baseline_run_id']),text(', '.join(d['reasons'])),text(d['execution_policy'])]
        for d in data['devices']])
    evidence_rows = table(['Repository','Device','Run','Artifact ID','Failed','Classifications'], [
        [text(d['repository']),text(d['environment']),run_link(d['repository'],d['run_id']),text(d['artifact_id']),
         text(d['failed']),text(', '.join(f'{k}: {v}' for k,v in sorted(d['classifications'].items())))] for d in data['recent_evidence']])
    limits = ''.join(f'<li>{text(v)}</li>' for v in data['limitations'])
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Mobile Quality Intelligence | Engineering report</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#eef2f5;color:#152c3d;font:15px/1.55 system-ui,sans-serif}} main{{max-width:1120px;margin:auto;padding:32px 24px}} header{{border-bottom:3px solid #16786e;padding-bottom:16px}} h1{{font-size:30px;margin:0}} h2{{font-size:20px;margin:26px 0 12px}} p{{margin:8px 0}} .muted{{color:#496373}} .cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:24px 0}} article{{background:white;border:1px solid #ced9df;border-radius:8px;padding:16px}} article span{{display:block;color:#496373}} strong{{font-size:28px;display:block}} .table-wrap{{overflow-x:auto;background:white;border:1px solid #ced9df;border-radius:8px}} table{{width:100%;border-collapse:collapse;text-align:left}} td,th{{padding:10px 12px;border-bottom:1px solid #dce4e8;vertical-align:top;overflow-wrap:anywhere}} th{{background:#e1ecee}} a{{color:#075e86}} aside{{border-left:4px solid #16786e;padding:8px 16px;background:white}} @media print{{body{{background:white}} main{{padding:0}} .table-wrap{{overflow:visible}} article, tr{{break-inside:avoid}} a{{color:inherit}}}}
</style></head><body><main><header><h1>Mobile Quality Intelligence</h1><p>Engineering quality report | {text(data['generated_at'])}</p><p class="muted">Internal evidence snapshot · Read-only · Not release approval</p></header>
<div class="cards">{cards}</div><aside>Historical observations and latest device comparisons are different scopes. No model inference is performed by this report. Retain the full regression suite.</aside>
<h2>Historical outcomes</h2>{outcomes}<h2>Historical failure signatures</h2>{categories}
<h2>Latest imported baseline comparisons</h2>{baseline}
<h2>Investigation priorities</h2><p>P0: {text(risk['P0'])} · P1: {text(risk['P1'])} · P2: {text(risk['P2'])} · Missing expected devices: {text(risk['missing_expected_devices'])}</p>{priorities}
<h2>Recent classified evidence</h2><p>Showing {len(data['recent_evidence'])} of {text(data['evidence_records'])} stored records (maximum 30). Workflow links may require GitHub access.</p>{evidence_rows}
<h2>Limitations</h2><ul>{limits}</ul><footer><p class="muted">Generated from persisted classified evidence. No raw logs, credentials or AI-generated text are included.</p></footer></main></body></html>'''


def main():
    if not os.environ.get('DATABASE_URL'):
        raise SystemExit('Run in the API container with DATABASE_URL configured.')
    engine = make_engine()
    try:
        print(render(snapshot(engine)))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
