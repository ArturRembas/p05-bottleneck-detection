"""English live CSV analysis UI. All analytical results come from REST."""
import hashlib
import json
import os
from uuid import uuid4

import altair as alt
import pandas as pd
import requests
import streamlit as st
import industrial_views as dashboard_views
from industrial_presentation import duration, result_key, visible_history, select_dfg_view

st.set_page_config(page_title='P05 | Process Analytics', layout='wide', initial_sidebar_state='expanded')
# Static styling only: no user text or analytical data is interpolated into HTML.
st.markdown('''<style>
.block-container {padding-top: 2rem; padding-bottom: 2.5rem; max-width: 1440px;}
[data-testid=stSidebar] .block-container {padding-top: 1.5rem;}
[data-testid=stMetricValue] {font-size: 1.8rem;}
[data-testid=stMetricLabel] {font-weight: 500;}

/* P05 demo visual polish v1 — presentation only */

[data-testid="stAppViewContainer"] {
    background: #f8fafc;
}

[data-testid="stSidebar"] {
    background: #eef3f8;
    border-right: 1px solid #dce5ef;
}

h1, h2, h3 {
    color: #142b45;
    letter-spacing: -0.025em;
}

[data-testid="stMetric"] {
    background: #ffffff;
    border: 1px solid #e0e8f1;
    border-radius: 12px;
    padding: 14px 18px;
    box-shadow: 0 2px 8px rgba(20,43,69,0.04);
}

[data-testid="stMetricValue"] {
    color: #173c61;
    font-weight: 650;
}

[data-testid="stMetricLabel"] {
    color: #536982;
}

[data-testid="stAlert"] {
    border-radius: 10px;
}

.stButton button {
    border-radius: 9px;
    font-weight: 600;
}

button[kind="primary"]:not(:disabled) {
    background-color: #205b8d;
    border-color: #205b8d;
}

</style>''', unsafe_allow_html=True)
BASE = os.environ.get('P05_API_URL', 'http://127.0.0.1:8011').rstrip('/')
PREFIX = '/experimental/v1'
TOKEN = os.environ.get('P05_DEMO_TOKEN', '')
LEVY_SHA = 'ef2477450926aa650e83a038cc81578a048a31ee22dfb858b5eab2a7883a21e6'
LEVY_FORMAT = '%Y/%m/%d %H:%M:%S.%f'

class RequestFailed(Exception):
    pass

def call(method, path, **kwargs):
    try:
        response = requests.request(method, BASE+path, headers={'Authorization': 'Bearer '+TOKEN},
                                    timeout=(5, 120), **kwargs)
    except requests.RequestException as exc:
        raise RequestFailed('Backend unavailable or request outcome uncertain. Check the server before retrying.') from exc
    if response.status_code != 200:
        try:
            code = response.json().get('code', 'REQUEST_FAILED')
        except (ValueError, AttributeError):
            code = 'REQUEST_FAILED'
        raise RequestFailed(f'HTTP {response.status_code} · {code}')
    try:
        return response.json()
    except ValueError as exc:
        raise RequestFailed('Invalid response from backend.') from exc

def action(method, path, **kwargs):
    try:
        with st.spinner('Processing request…'):
            return call(method, path, **kwargs)
    except RequestFailed as exc:
        st.error(str(exc))
        return None

def reset(*keys):
    if 'profile' in keys:
        st.session_state.pop('industrial-ai-history', None)
        st.session_state.pop('industrial-page', None)
        for slot in ('performance','cases','case detail'):
            st.session_state.pop('dashboard-'+slot,None)
    for key in keys:
        st.session_state.pop(key, None)

def label(target):
    return (target['source_activity']+' → '+target['target_activity']
            if target['target_type']=='transition' else target['activity'])

def identity(target):
    return ((target['source_activity'], target['target_activity'])
            if target['target_type']=='transition' else (target['activity'],))

def graph_dot(dfg, l1, l2):
    q = lambda value: json.dumps(str(value), ensure_ascii=False)
    nodes = {a['activity']: f'n{i}' for i,a in enumerate(dfg['activities'])}
    hot = {identity(t['target']) for t in l1 if t['rank']==1}
    queues = {identity(t['target']) for t in l2 if t['rank']==1}
    lines = ['digraph G {', 'rankdir=LR;', 'graph [bgcolor="transparent", nodesep=0.38, ranksep=0.55, pad=0.2];',
             'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=12, margin="0.16,0.12", color="#94a3b8", fillcolor="#f1f5f9", fontcolor="#172033"];',
             'edge [fontname="Helvetica", color="#64748b", fontcolor="#64748b"];']
    for a in dfg['activities']:
        name = a['activity']
        style = ',fillcolor="#fff0cc",color="#b45309",penwidth=2' if (name,) in queues else ''
        lines.append(f'{nodes[name]} [label={q(name+chr(10)+str(a["count"])+" events")}{style}];')
    for e in dfg['transitions']:
        a,b = e['source_activity'],e['target_activity']
        style = ',color="#b91c1c",penwidth=3' if (a,b) in hot else ''
        lines.append(f'{nodes[a]} -> {nodes[b]} [label={q(e["count"])}{style}];')
    return '\n'.join(lines+['}'])

st.sidebar.title('P05')
st.sidebar.caption('Manufacturing process analytics')
st.sidebar.caption('Local research prototype · Live REST integration')
if not TOKEN:
    st.error('Local demo credential is missing. Start the workspace with the documented command.')
    st.stop()
file = st.sidebar.file_uploader('Event log', type=['csv'], help='UTF-8 CSV with a comma delimiter and header.')
if file is None:
    reset('source_digest','profile','review','approval','grant','summary','results','ai_mapping','ai_answer')
    st.title('Analysis workspace')
    st.info('Upload a CSV event log to start an analysis.')
    st.stop()
raw = file.getvalue()
digest = hashlib.sha256(raw).hexdigest()
if st.session_state.get('source_digest') != digest:
    reset('profile','review','approval','grant','summary','results','ai_mapping','ai_answer')
    st.session_state.source_digest = digest
if st.sidebar.button('Register dataset', disabled='profile' in st.session_state):
    p = action('POST','/api/v1/datasets/upload',files={'file':(file.name,raw,'text/csv')})
    if p is not None:
        if p['input_sha256'] != digest:
            st.error('Source identity mismatch.')
        else:
            st.session_state.profile = p
profile = st.session_state.get('profile')
if profile is None:
    st.title('Start an analysis')
    st.info('Register the dataset to retrieve its structural profile.')
    st.stop()
st.sidebar.caption('Dataset registered')
with st.sidebar.expander('Dataset reference'):
    st.text(profile['dataset_id'])
    st.text('SHA-256: '+digest)
if st.sidebar.button('New analysis / reset workspace'):
    reset('profile','review','approval','grant','summary','results','ai_mapping','ai_answer')
    st.rerun()
base = PREFIX+'/datasets/'+profile['dataset_id']

if 'summary' not in st.session_state:
    st.title('Configure event log')
    stages = ['Mapping', 'Review', 'Authorize', 'Execute']
    current = 3 if 'grant' in st.session_state else 2 if 'approval' in st.session_state else 1 if 'review' in st.session_state else 0
    st.caption('   /   '.join(('✓ ' if i < current else '● ' if i == current else '○ ')+name for i,name in enumerate(stages)))
    st.caption(file.name+' · CSV · UTF-8 · comma-delimited')
    review = st.session_state.get('review')
    if review is None:
        columns = [a.split(':',1)[1] for a in profile['attributes'] if a.startswith('csv_column:')]
        if not columns:
            st.error('No CSV attributes available.'); st.stop()
        keys = [('case_id','Case ID'),('activity','Activity'),('timestamp','Observation timestamp'),
                ('activity_instance_id','Activity instance ID'),('resource_id','Resource ID'),
                ('start_timestamp','Service start'),('queue_entry','Queue entry'),('event_id','Event ID')]
        suggestion=st.session_state.get('ai_mapping')
        with st.expander('AI-assisted mapping',expanded=True):
            if digest == LEVY_SHA:
                st.caption('Verified Levy 2014 source · only original column names are sent; no records or identifiers from rows.')
            else:
                st.caption('External model · column names only · verified synthetic source')
            consent=st.checkbox('Allow Gemini to process this dataset’s column names.',key='map-consent-'+profile['dataset_id'])
            if st.button('Suggest mapping',disabled=not consent):
                proposal=action('POST',PREFIX+'/ai/datasets/'+profile['dataset_id']+'/mapping-suggestion',json={
                    'dataset':{'dataset_id':profile['dataset_id'],'input_sha256':digest},'allow_external_provider':True})
                if proposal is not None:
                    if proposal['dataset_id']!=profile['dataset_id'] or proposal['input_sha256']!=digest:
                        st.error('Proposal source identity mismatch.')
                    else:
                        st.session_state.ai_mapping=proposal|{'widget_revision':uuid4().hex}
                        st.rerun()
            if suggestion is not None:
                st.success('AI suggestion received · '+suggestion['model'])
                if st.checkbox('Show original AI proposal',key='original-'+suggestion['widget_revision']):
                    st.dataframe(pd.DataFrame([
                        {'Canonical field': name, 'Suggested column': suggestion['fields'][key] or 'Not mapped'}
                        for key,name in keys
                    ]), hide_index=True)
                st.caption('Review all assignments and declare timestamp semantics before submitting.')
                if st.button('Discard AI suggestion'):
                    reset('ai_mapping'); st.rerun()
        form_id='mapping-'+profile['dataset_id']+('-'+suggestion['widget_revision'] if suggestion else '-manual')
        with st.form(form_id):
            selected = {}
            with st.expander('Field assignments · review or edit', expanded=True):
                mapping_cols = st.columns(2)
                for i,(key,name) in enumerate(keys):
                    options = [None]+columns
                    selected[key] = mapping_cols[i%2].selectbox(name+(' *' if i<3 else ''),options,
                        index=options.index(suggestion['fields'][key]) if suggestion and suggestion['fields'][key] in options else (options.index(key) if not suggestion and key in columns else 0),
                        key=form_id+'-'+key,
                        format_func=lambda x: 'Not mapped' if x is None else x)
            st.caption('Human-declared semantics · verify against the source documentation')
            left, right = st.columns(2)
            notion = left.text_input('Case notion','production order')
            semantics = right.selectbox('Observation timestamp semantics',['completion','start','unknown'],index=None,
                                    placeholder='Select semantics')
            role = left.selectbox('Resource role',[None,'machine','operator','station','pool'],
                                format_func=lambda x:x or 'Not declared')
            timezone = right.text_input('Source timezone (only for offset-free timestamps)','')
            timestamp_format = left.selectbox('Timestamp format', ['iso8601', LEVY_FORMAT], index=1 if digest==LEVY_SHA else 0)
            time_assumption_accepted = True
            if digest == LEVY_SHA:
                st.warning('Levy timestamps have no UTC offset. The source timezone is not established by the supplied documentation. Use a documented timezone or explicitly declare UTC as an exploratory fixed-offset assumption. Recorded intervals are not necessarily productive machine time.')
                time_assumption_accepted = st.checkbox('I acknowledge the declared timezone and the limitations of recorded intervals.')
            submitted = st.form_submit_button('Review mapping')
        if submitted:
            fields = {k:v for k,v in selected.items() if v is not None}
            if not all(k in fields for k in ('case_id','activity','timestamp')) or not semantics or not notion.strip():
                st.error('Complete the required fields and timestamp semantics.')
            elif digest == LEVY_SHA and (not timezone.strip() or not time_assumption_accepted):
                st.error('Declare and acknowledge the source timezone before review.')
            elif len(set(fields.values())) != len(fields):
                st.error('Assign each selected column only once.')
            else:
                transformations = {'timestamp_format':timestamp_format,'identifier_policy':'preserve_string',
                    'null_policy':'empty_or_blank','ordering':'timestamp_then_source_event_index',
                    'csv':{'encoding':'utf-8','delimiter':',','quotechar':'"','header':True}}
                if role and 'resource_id' in fields: transformations['resource_role']=role
                mapping = {'schema_version':'0.1.0','mapping_id':'mapping-'+uuid4().hex,
                    'mapping_version':1,'input_sha256':digest,'source_format':'csv','case_notion':notion.strip(),
                    'timestamp_semantics':semantics,'source_timezone':timezone.strip() or None,
                    'field_mapping':{k:{'scope':'csv_column','name':v} for k,v in fields.items()},
                    'transformations':transformations,'approval':{'status':'proposed'}}
                r=action('POST',base+'/mapping/documents',json={'dataset':{
                    'dataset_id':profile['dataset_id'],'input_sha256':digest},'mapping':mapping})
                if r is not None:
                    st.session_state.review=r
                    st.rerun()
        st.stop()
    st.subheader('Mapping review')
    st.dataframe(pd.DataFrame([{'Canonical field':k,'Source column':v['name']}
                              for k,v in review['mapping']['field_mapping'].items()]),hide_index=True)
    st.caption('Case notion: '+review['mapping']['case_notion']+' · Timestamp semantics: '+review['mapping']['timestamp_semantics'])
    st.caption('Resource role: '+str(review['mapping']['transformations'].get('resource_role') or 'Not declared'))
    st.caption('Timestamp format: '+review['mapping']['transformations']['timestamp_format']+' · Source timezone: '+str(review['mapping'].get('source_timezone') or 'Not declared'))
    with st.expander('Exact mapping revision and diagnostics'):
        st.code(review['revision_fingerprint']); st.json(review['mapping']); st.json(review['diagnostics'])
    issues=review['diagnostics']['issues']
    for issue in issues:
        (st.error if issue['severity']=='error' else st.warning)(issue['message'])
    if st.button('Edit mapping / create new proposal'):
        reset('review','approval','grant'); st.rerun()
    if 'approval' not in st.session_state:
        if st.button('Confirm this mapping',disabled=any(i['severity']=='error' for i in issues),key='confirm-'+review['revision_fingerprint']):
            a=action('POST',base+'/mapping/confirm',json={k:review[k] for k in ('revision','mapping_document_ref','revision_fingerprint')}|{'confirmed':True})
            if a is not None: st.session_state.approval=a; st.rerun()
        st.stop()
    st.success('Mapping confirmed')
    a=st.session_state.approval
    if 'grant' not in st.session_state:
        if st.button('Authorize ingestion',key='authorize-'+a['approval_ref']):
            g=action('POST',base+'/ingestion-authorizations',json={'revision':a['revision'],'approval_ref':a['approval_ref'],'authorized':True})
            if g is not None: st.session_state.grant=g; st.rerun()
        st.stop()
    st.success('Ingestion authorized')
    if st.button('Run analysis',type='primary'):
        g=st.session_state.grant
        s=action('POST',PREFIX+'/analyses',json={k:g[k] for k in ('revision','approval_ref','ingestion_authorization_ref')})
        if s is not None:
            st.session_state.summary=s; st.rerun()
    st.stop()

s=st.session_state.summary
st.title('Process intelligence')
st.caption('Live analysis · '+file.name+' · '+s['execution_status'].replace('_',' '))
if digest == LEVY_SHA:
    st.caption('Levy 2014 · reported intervals · source timezone declaration: '+str(st.session_state.review['mapping'].get('source_timezone'))+' (not established by source documentation) · no explicit queue-entry timestamps')
if s['revision']['input_sha256'] != digest or s['revision']['dataset_id'] != profile['dataset_id']:
    st.error('Analysis source identity mismatch.'); st.stop()
if 'results' not in st.session_state:
    path=PREFIX+'/analyses/'+s['analysis_id']; params={'result_revision':s['result_revision']}
    b=action('GET',path+'/bottlenecks',params=params)
    f=action('GET',path+'/dfg',params=params)
    if b is None or f is None:
        if st.button('Retry result retrieval'): st.rerun()
        st.stop()
    if any(x['analysis_id']!=s['analysis_id'] or x['result_revision']!=s['result_revision'] for x in (b,f)):
        st.error('Result revision mismatch.'); st.stop()
    for result in (b['detection'], f['dfg']):
        if result is not None and any(result['provenance'][k] != s[k] for k in ('canonical_log_sha256','mapping_revision_fingerprint')):
            st.error('Analytical provenance mismatch.'); st.stop()
    st.session_state.results=(b,f)
b,f=st.session_state.results
st.sidebar.download_button('Export detection results',json.dumps(b,indent=2),'detection.json','application/json')
det=b['detection']; dfg=f['dfg']
ranked={level:[t for t in det[level]['targets'] if t['rank'] is not None] if det is not None else [] for level in ('l1','l2')}
sections = ['Process overview','Performance','Bottleneck detection','Case details','AI assistant','Data quality & audit']
page = st.sidebar.radio('Workspace',sections,key='industrial-page')
st.sidebar.divider()
st.sidebar.caption('Analysis committed · Read-only results')
if page == 'Process overview':
    for col,n,v in zip(st.columns(3),['Cases','Events','Activities'],[s['case_count'],s['event_count'],len(dfg['activities']) if dfg is not None else 'Not available']):
        with col:
            with st.container(border=True): st.metric(n,v)
    st.subheader('Detection snapshot')
    for col,level,name in zip(st.columns(3),('l1','l2','l3'),('L1 · Delay hotspots','L2 · Queue candidates','L3 · Capacity assessment')):
        with col:
            with st.container(border=True):
                st.caption(name)
                if level=='l3':
                    st.metric('Capacity constraint','Not assessed')
                    st.caption('No capacity conclusion')
                    continue
                if det is None:
                    st.metric('Detection result','Not available'); continue
                leaders=[t for t in ranked[level] if t['rank']==1]
                if len(leaders)==1: st.metric(label(leaders[0]['target']),duration(leaders[0]['statistics']['mean_seconds']))
                elif leaders: st.metric('Rank 1 targets',len(leaders)); st.caption('Ties or separate ranking groups')
                else: st.metric('Ranked targets',0); st.caption(det[level]['source_assessment']['evidence_status'].replace('_',' '))
                st.caption('Observed event interval, not queue waiting' if level=='l1' else 'Queue entry to service start')
    st.subheader('Observed process flow')
    if dfg is None: st.warning('DFG not available: '+f['execution_status'])
    else:
        complex_graph = len(dfg['activities']) > 15 or len(dfg['transitions']) > 25
        modes = {'frequent':'Frequent transitions between activities', 'hotspots':'Rank-1 delay hotspots',
                 'neighbourhood':'Activity neighbourhood', 'self_loops':'Repeated activity (self-loops)',
                 'full':'Full DFG'}
        mode = st.selectbox('Graph view', list(modes), index=0 if complex_graph else list(modes).index("full"),
                            format_func=modes.get, key='dfg-mode-'+s['analysis_id'])
        hot_edges = {identity(t['target']) for t in ranked['l1'] if t['rank']==1}
        activity = None
        if mode == 'neighbourhood':
            names = [a['activity'] for a in sorted(dfg['activities'], key=lambda a: (-a['count'],a['activity']))]
            if names:
                activity = st.selectbox('Focus activity', names, key='dfg-focus-'+s['analysis_id'])
        limit = 12
        if mode != 'full':
            limit = st.select_slider('Maximum visible transitions', options=[5,8,12,16,20,30,40], value=12,
                                     key='dfg-limit-'+s['analysis_id'])
        visible = select_dfg_view(dfg, mode, limit, hot_edges, activity)
        if mode == 'frequent':
            st.caption('Self-loops are excluded from this view only. Inspect them in Repeated activity (self-loops).')
        elif mode == 'self_loops':
            st.caption('Consecutive observations of the same activity. These do not establish rework.')
        total_edges = len(dfg['transitions'])
        visible_edges = len(visible['transitions'])
        shown_count = sum(e['count'] for e in visible['transitions'])
        total_count = sum(e['count'] for e in dfg['transitions'])
        st.caption(f'Displaying {len(visible["activities"])} / {len(dfg["activities"])} activities and '
                   f'{visible_edges} / {total_edges} distinct transitions · '
                   f'{shown_count:,} / {total_count:,} observed transition occurrences.')
        if mode != 'full':
            st.caption('Visual filter only. Original counts and ranks are preserved; hidden edges are not replaced with shortcuts. '
                       'The displayed subgraph may be disconnected and is not a complete process variant.')
            shown_hot = sum((e['source_activity'],e['target_activity']) in hot_edges for e in visible['transitions'])
            if hot_edges:
                st.caption(f'Rank-1 L1 targets shown: {shown_hot} / {len(hot_edges)}. Use Rank-1 delay hotspots to inspect them.')
        elif complex_graph:
            st.warning('The complete DFG is dense. Use a filtered view for exploration.')
        with st.container(border=True):
            if visible['activities']:
                dot = graph_dot(visible,ranked['l1'],ranked['l2'])
                if mode == 'self_loops':
                    st.dataframe(pd.DataFrame([{'Activity':e['source_activity'], 'Observed consecutive repetitions':e['count']} for e in visible['transitions']]),hide_index=True)
                else:
                    st.graphviz_chart(dot)
                st.caption('Edges: original observed frequency · Red: rank 1 L1 · Amber: rank 1 L2 (within each comparable group)')
                st.download_button('Export displayed graph (DOT)',dot,'observed-flow.dot','text/vnd.graphviz')
            else:
                st.info('No matching activities or transitions in this view.')
        with st.expander('All transition frequencies (unfiltered)'):
            st.dataframe(pd.DataFrame(dfg['transitions'],columns=['source_activity','target_activity','count']).rename(columns={'source_activity':'From','target_activity':'To','count':'Frequency'}),hide_index=True)
        st.download_button('Export complete DFG',json.dumps(f,indent=2),'dfg.json','application/json')
    st.info('Observed delays and queue evidence indicate candidates, not proven production capacity constraints.')
elif page == 'Performance':
    dashboard_views.performance(action,s)
elif page == 'Case details':
    dashboard_views.cases(action,s)
elif page == 'Bottleneck detection':
    st.header('Bottleneck detection')
    st.caption('Separate evidence levels · rankings are comparable only within their group')
    if det is None:
        st.warning('Detection result is not available.'); st.stop()
    units=st.radio('Time unit',['Minutes','Seconds'],horizontal=True); divisor=60 if units=='Minutes' else 1
    unit='min' if divisor==60 else 's'; metric=f'Mean ({unit})'
    bindings={(x['evidence_category'],tuple(x['target_identity'])):x for x in b['bindings']}
    for level,title in [('l1','L1 · Delay hotspots'),('l2','L2 · Queue evidence candidates')]:
        st.subheader(title)
        data=det[level]; st.caption('Execution: '+data['execution_status']+' · Evidence: '+data['source_assessment']['evidence_status'])
        rows=[]
        for t in data['targets']:
            stats=t['statistics']; support=t['support']; coverage=support['coverage']
            binding=bindings.get((t['evidence_category'],identity(t['target'])),{})
            if t['rank'] is not None and not binding.get('ranking_group_id'):
                st.error('Ranked target has no comparable group reference.'); st.stop()
            rows.append({'Target':label(t['target']),'Rank':t['rank'],'Group':binding.get('ranking_group_id'),
                         'Status':t['ranking_status'],metric:stats['mean_seconds']/divisor if stats else None,
                         'Observations':coverage['eligible_count'],'Population':coverage['denominator'],
                         'Cases':support['distinct_case_count'],'Positive':stats['positive_count'] if stats else None})
        df=pd.DataFrame(rows)
        if df.empty: st.info('No target results available.'); continue
        for number,(group,g) in enumerate(df[df['Rank'].notna()].groupby('Group',dropna=False),1):
            st.caption(f'Comparable ranking group {number}')
            with st.expander('Ranking group reference'):
                st.text(group)
            g=g.sort_values('Rank')
            chart=alt.Chart(g).mark_bar(color='#b91c1c' if level=='l1' else '#d97706',cornerRadiusEnd=3).encode(
                x=alt.X(metric+':Q',scale=alt.Scale(zero=True),axis=alt.Axis(tickCount=6)),
                y=alt.Y('Target:N',sort=alt.SortField(field='Rank',order='ascending'),title=None,axis=alt.Axis(labelOverlap=False,labelLimit=280,labelFontSize=12)),
                tooltip=['Target','Rank',metric,'Observations','Cases']).properties(height=max(100,34*len(g)))
            st.altair_chart(chart,use_container_width=True)
            st.dataframe(g.drop(columns=['Group','Status']),hide_index=True)
        if df['Rank'].isna().all(): st.info('No supported positive ranking.')
        with st.expander('All target assessments'):
            st.dataframe(df,hide_index=True)
        st.caption('Observed inter-event intervals, not queue waiting.' if level=='l1' else 'Queue-entry-to-start intervals; not proof of capacity constraints.')
    st.subheader('L3 · Capacity assessment'); st.write('Not assessed')
elif page == 'Data quality & audit':
    st.subheader('Analytical coverage')
    caps=[]
    for c in s['execution_capabilities']['assessments']:
        coverage=c['coverage']; caps.append({'Capability':c['capability'],'Evidence':c['evidence_status'],'Implementation':c['implementation_status'],'Eligible':coverage['eligible_count'] if coverage else None,'Population':coverage['denominator'] if coverage else None})
    st.dataframe(pd.DataFrame(caps),hide_index=True)
    st.subheader('Execution outcomes'); st.dataframe(pd.DataFrame(s['outcomes']),hide_index=True)
    with st.expander('Limitations and traceability'):
        st.json({'analysis_id':s['analysis_id'],'result_revision':s['result_revision'],'source':s['revision'],'limitations':s['limitations'],'mapping_revision_fingerprint':s['mapping_revision_fingerprint'],'canonical_log_sha256':s['canonical_log_sha256'],'detection_provenance':det['provenance'] if det is not None else None,'evidence':b['evidence']})

elif page == 'AI assistant':
    st.header('Analysis assistant')
    if digest == LEVY_SHA:
        st.info('For Levy 2014, AI-assisted column mapping is enabled. External AI explanations are not enabled for this dataset. Consult the deterministic analysis, performance and audit views.')
        st.stop()
    st.caption('AI-generated interpretation · deterministic results are unchanged')
    st.caption('Questions are independent. Previous messages are displayed locally, not sent as conversational context.')
    questions={'overview':'Summarize the main findings','comparison':'Compare delay and queue evidence','capacity':'What evidence is missing for capacity assessment?','custom':'Ask a question'}
    history=visible_history(st.session_state.get('industrial-ai-history',[]),s)
    if history and st.button('Clear displayed conversation'):
        st.session_state.pop('industrial-ai-history',None)
        reset('ai_answer')
        st.rerun()
    with st.container(border=True):
        question=st.selectbox('Analysis question',list(questions),format_func=questions.get,key='question-mode-'+s['analysis_id'])
        question_text=None
        if question=='custom':
            question_text=st.text_input('Your question',max_chars=300,placeholder='Why is Welding a queue candidate?',key='question-text-'+s['analysis_id'],help='Ask about this synthetic analysis only. Do not enter personal, confidential or operational data. Your question is sent to Gemini.').strip()
        consent=st.checkbox('Allow Gemini to process this question and aggregate evidence from the verified synthetic analysis.',key='ai-consent-v2-'+s['analysis_id'])
        if st.button('Generate explanation',type='primary',disabled=not consent or (question=='custom' and not question_text)):
            payload={'result_revision':s['result_revision'],'question':question,'allow_external_provider':True}
            if question=='custom': payload['question_text']=question_text
            result=action('POST',PREFIX+'/ai/analyses/'+s['analysis_id']+'/explanation',json=payload)
            if result is not None:
                if result_key(result)!=result_key(s):
                    st.error('Explanation result revision mismatch.')
                else:
                    history=(history+[{'question':question_text if question=='custom' else questions[question], 'answer':result|{'question':question,'question_text':question_text}}])[-10:]
                    st.session_state['industrial-ai-history']=history
    if not history:
        st.info('Ask a question to interpret the current analysis. Evidence is shown alongside the generated answer.')
    else:
        st.caption('Current result · latest answer first · up to ten displayed exchanges')
        for i,entry in enumerate(reversed(history)):
            dashboard_views.answer(entry, i, expanded=i==0)
