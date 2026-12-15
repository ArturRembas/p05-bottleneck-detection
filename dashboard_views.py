"""Read-only Streamlit presentation of revision-bound REST queries."""
import altair as alt
import pandas as pd
import streamlit as st


def fetch(action, summary, endpoint, slot, **params):
    ref = (summary['analysis_id'], summary['result_revision'])
    key = 'dashboard-' + slot
    signature = (ref, endpoint, params)
    cached = st.session_state.get(key)
    if cached and cached[0] == signature:
        return cached[1]
    st.session_state.pop(key, None)
    if st.button('Load ' + slot.replace('-', ' '), key=key+'-load'):
        result = action('GET', '/experimental/v1/analyses/'+ref[0]+endpoint,
                        params={'result_revision':ref[1], **params})
        if result is not None:
            scope = result['scope']['result']
            if (scope['analysis_id'],scope['result_revision']) != ref:
                st.error('Result revision mismatch.')
                return None
            st.session_state[key] = (signature, result)
            return result
    return None


def outcome(label, state):
    a = state['assessment']
    st.caption(f"{label} · {state['execution_status']} · Evidence: {a['evidence_status']}")
    if state['failure_code']:
        st.warning(f"{label}: {state['failure_code']}")
    for limitation in a['limitations']:
        st.caption(limitation)


def performance(action, summary):
    st.subheader('Activity performance')
    data = fetch(action, summary, '/activity-performance', 'performance')
    if data is None:
        return
    units = st.radio('Performance time unit', ['Minutes','Seconds'], horizontal=True, key='dashboard-performance-unit')
    scale = 60 if units == 'Minutes' else 1
    metric = 'Mean (min)' if scale == 60 else 'Mean (s)'
    rows = []
    for name, key in [('Processing','processing'),('Queue waiting','waiting')]:
        series = data[key]
        outcome(name, series['outcome'])
        p = series['provenance']
        if p is not None and any(p[k] != summary[k] for k in ('canonical_log_sha256','mapping_revision_fingerprint')):
            st.error('Performance provenance mismatch.')
            return
        for row in series['activities']:
            stats = row['statistics']
            support = row['support']
            rows.append({'Activity':row['activity'], 'Metric':name,
                         metric:stats['mean_seconds']/scale if stats is not None else None,
                         'Eligible':support['coverage']['eligible_count'],
                         'Population':support['coverage']['denominator'],
                         'Evidence':support['evidence_status'],
                         'Positive':stats['positive_count'] if stats is not None else None,
                         'Zero':stats['zero_count'] if stats is not None else None,
                         'Limitations':'; '.join(support['limitations'])})
    if rows:
        table = pd.DataFrame(rows)
        available = table[table[metric].notna()]
        if not available.empty:
            chart = alt.Chart(available).mark_bar().encode(
                x=alt.X(metric+':Q',scale=alt.Scale(zero=True)),
                y=alt.Y('Activity:N',title=None),yOffset='Metric:N',
                color=alt.Color('Metric:N',scale=alt.Scale(domain=['Processing','Queue waiting'],range=['#475569','#d97706'])),
                tooltip=['Activity','Metric',metric,'Eligible','Population','Evidence'])
            st.altair_chart(chart,use_container_width=True)
        else:
            st.info('No measured durations are available.')
        st.dataframe(table,hide_index=True)
        st.caption('Null means unavailable; zero means observed zero. Missing values are excluded from the chart.')
    else:
        st.info('No activity timing rows are available.')
    with st.expander('Statistics and provenance'):
        st.json(data)


def page_controls(label, key, page_size=20):
    a,b = st.columns(2)
    offset = a.number_input(label+' offset',min_value=0,value=0,step=page_size,key=key+'-offset')
    limit = b.selectbox(label+' page size',[10,20,50,100,200],index=1,key=key+'-limit')
    return int(offset),int(limit)


def page_caption(label,p):
    st.caption(f"{label} · Offset {p['offset']} · Total {p['total']} · Next offset: {p['next_offset'] if p['next_offset'] is not None else 'End'}")


def cases(action, summary):
    st.subheader('Case details')
    offset,limit = page_controls('Case','dashboard-cases')
    data = fetch(action,summary,'/cases','cases',offset=offset,limit=limit)
    if data is None:
        return
    st.caption('Case notion: '+data['scope']['case_notion'])
    outcome('Observed case span', data['span_outcome'])
    page_caption('Cases',data['page'])
    if not data['cases']:
        st.info('No cases on this page.')
        return
    st.dataframe(pd.DataFrame(data['cases']).rename(columns={'case_id':'Case ID','event_count':'Events','first_timestamp':'First observation (UTC)','last_timestamp':'Last observation (UTC)','observed_span_seconds':'Observed span (s)'}),hide_index=True)
    case_id = st.selectbox('Select case',[r['case_id'] for r in data['cases']],key='dashboard-selected-case')
    eo,el=page_controls('Event','dashboard-events')
    io,il=page_controls('Interval','dashboard-intervals')
    detail = fetch(action,summary,'/cases/detail','case detail',case_id=case_id,event_offset=eo,event_limit=el,interval_offset=io,interval_limit=il)
    if detail is None:
        return
    if detail['case']['case_id']!=case_id:
        st.error('Case identity mismatch.')
        return
    col1,col2=st.columns(2)
    col1.metric('Observed events',detail['case']['event_count'])
    span=detail['case']['observed_span_seconds']
    col2.metric('Observed span (s)',f'{span:g}' if span is not None else 'Not available')
    st.caption('Observed span is not necessarily production lead time.')
    st.subheader('Event observations')
    page_caption('Events',detail['event_page'])
    st.dataframe(pd.DataFrame(detail['events']),hide_index=True)
    st.subheader('Eligible timing intervals')
    outcome('Processing',detail['processing_outcome'])
    outcome('Queue waiting',detail['waiting_outcome'])
    page_caption('Intervals',detail['interval_page'])
    if detail['intervals']:
        st.dataframe(pd.DataFrame(detail['intervals']).rename(columns={'metric':'Metric','activity':'Activity','source_event_indices':'Source indices','start':'Start (UTC)','end':'End (UTC)','duration_seconds':'Duration (s)','duration_microseconds':'Duration (µs)'}),hide_index=True)
    else:
        st.info('No eligible intervals on this page.')
    st.caption('Source indices may refer to observations on another page. Missing intervals do not mean zero duration.')
    with st.expander('Traceability'):
        st.json({'scope':detail['scope'],'canonical_evidence_id':detail['canonical_evidence_id']})
