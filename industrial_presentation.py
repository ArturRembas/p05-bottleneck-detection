"""Pure presentation helpers; no analytical computation or network access."""

from datetime import datetime


METRIC_LABELS = {
    'processing_duration': 'Processing duration',
    'queue_waiting_time': 'Queue waiting',
}
LEVEL_LABELS = {'L1': 'L1 · Observed interval', 'L2': 'L2 · Queue candidate', 'L3': 'L3 · Capacity'}


def duration(seconds):
    if seconds is None:
        return 'Not available'
    minutes, remainder = divmod(seconds, 60)
    if not minutes:
        return f'{remainder:.6g} s'
    return f'{int(minutes)} min' + (f' {remainder:.6g} s' if remainder else '')


def result_key(result):
    return result['analysis_id'], result['result_revision']


def visible_history(history, summary):
    """Never display answers from a different result revision."""
    return [entry for entry in history if result_key(entry['answer']) == result_key(summary)]


def referenced_facts(answer):
    ids = {fid for statement in answer['statements'] for fid in statement['fact_ids']}
    return [fact for fact in answer['facts'] if fact['id'] in ids]


def fact_label(fact):
    return METRIC_LABELS.get(fact.get('metric'), LEVEL_LABELS.get(fact.get('level'), 'Method'))


def fact_rows(answer):
    """Only referenced measurement facts; render null separately from actual zero."""
    return [{
        'Ref': f['id'], 'Evidence type': fact_label(f), 'Target': f['target'],
        'Mean duration': duration(f['mean_seconds']),
        'Eligible': f['observations'], 'Population': f['population'],
        'Positive': f['positive_count'], 'Rank': f.get('rank'),
        'Group': f.get('group'), 'Evidence': f['evidence_status'],
        'Status': f.get('status', '—'),
    } for f in referenced_facts(answer) if 'target' in f]


def case_label(notion):
    # Do not infer the meaning from opaque IDs or a filename.
    return 'Production order' if notion == 'production order' else 'Case'


def timeline_activity_order(intervals):
    """Display order from earliest actual start in this interval page only."""
    first = {}
    for interval in intervals:
        activity = interval['activity']
        start = datetime.fromisoformat(interval['start'])
        if activity not in first or start < first[activity]:
            first[activity] = start
    return sorted(first, key=lambda activity: (first[activity], activity))


def select_dfg_view(dfg, mode='full', limit=12, hot_edges=(), activity=None):
    """Select existing nodes/edges for display only; never bridge hidden activities.

    Original frequencies and node counts are retained. The full view also retains
    isolated activities. All filters use a deterministic frequency tie-break.
    """
    if mode == 'full':
        return dfg
    if mode not in ('frequent', 'self_loops', 'hotspots', 'neighbourhood'):
        raise ValueError('Unknown DFG view')
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError('Invalid edge limit')
    edges = dfg['transitions']
    if mode == 'frequent':
        edges = [e for e in edges if e['source_activity'] != e['target_activity']]
    elif mode == 'self_loops':
        edges = [e for e in edges if e['source_activity'] == e['target_activity']]
    elif mode == 'hotspots':
        hot = set(hot_edges)
        edges = [e for e in edges if (e['source_activity'], e['target_activity']) in hot]
    elif mode == 'neighbourhood':
        edges = [e for e in edges if activity in (e['source_activity'], e['target_activity'])]
    selected = sorted(edges, key=lambda e: (-e['count'], e['source_activity'], e['target_activity']))[:limit]
    names = {e[k] for e in selected for k in ('source_activity', 'target_activity')}
    if mode == 'neighbourhood':
        names.add(activity)
    return {**dfg, 'activities': [a for a in dfg['activities'] if a['activity'] in names],
            'transitions': selected}
