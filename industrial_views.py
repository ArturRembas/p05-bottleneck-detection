"""Presentation only. All queries and analytical data originate in the REST service."""
import json
import altair as alt
import pandas as pd
import streamlit as st
from industrial_presentation import duration, case_label, fact_rows, referenced_facts, fact_label, timeline_activity_order
from dashboard_views import fetch, outcome, page_caption

COLORS = {'Processing': '#2563eb', 'Queue waiting': '#d97706'}


def performance(action, summary):
    st.header('Activity performance')
    st.caption('Independent mining statistics · service duration and queue waiting are different measures')
    data = fetch(action, summary, '/activity-performance', 'performance')
    if data is None:
        st.info('Load the committed activity timing results.')
        return
    units = st.radio('Time unit', ['Minutes','Seconds'], horizontal=True, key='industrial-performance-unit')
    scale = 60 if units == 'Minutes' else 1
    metric = 'Mean (min)' if scale == 60 else 'Mean (s)'
    for key in ('processing','waiting'):
        p = data[key]['provenance']
        if p is not None and any(p[k] != summary[k] for k in ('canonical_log_sha256','mapping_revision_fingerprint')):
            st.error('Performance provenance mismatch.'); return
    for col,(name,key,description) in zip(st.columns(2), [
        ('Processing','processing','Service start → completion'),
        ('Queue waiting','waiting','Queue entry → service start'),
    ]):
        with col:
            with st.container(border=True):
                st.subheader(name)
                st.caption(description)
                series = data[key]
                outcome(name, series['outcome'])
                rows=[]
                for row in series['activities']:
                    stats=row['statistics']; support=row['support']
                    rows.append({'Activity':row['activity'], metric:stats['mean_seconds']/scale if stats is not None else None,
                        'Eligible':support['coverage']['eligible_count'], 'Population':support['coverage']['denominator'],
                        'Evidence':support['evidence_status'], 'Positive':stats['positive_count'] if stats is not None else None,
                        'Zero':stats['zero_count'] if stats is not None else None, 'Limitations':'; '.join(support['limitations'])})
                if not rows:
                    st.info('No activity timing rows are available.'); continue
                table=pd.DataFrame(rows)
                available=table[table[metric].notna()]
                if not available.empty:
                    chart=alt.Chart(available).mark_bar(color=COLORS[name],cornerRadiusEnd=3).encode(
                        x=alt.X(metric+':Q',scale=alt.Scale(zero=True),axis=alt.Axis(tickCount=6)),
                        y=alt.Y('Activity:N',sort='-x',title=None,axis=alt.Axis(labelOverlap=False,labelLimit=200,labelFontSize=12)),
                        tooltip=['Activity',metric,'Eligible','Population','Evidence','Positive','Zero']).properties(height=max(190,32*len(available)))
                    st.altair_chart(chart,use_container_width=True)
                else:
                    st.info('No measured durations are available.')
                st.dataframe(table[['Activity',metric,'Eligible','Population','Evidence']],hide_index=True)
                with st.expander('Support and limitations'):
                    st.dataframe(table,hide_index=True)
    st.caption('Separate axes · Null is unavailable; zero is observed zero. Missing values are excluded from charts, not converted to zero.')
    with st.expander('Statistics and provenance'):
        st.json(data)
    st.download_button('Export activity performance',json.dumps(data,indent=2),'activity-performance.json','application/json')


def page_controls(label, key, page_size=20):
    a,b=st.columns(2)
    offset=a.number_input(label+' offset',min_value=0,value=0,step=page_size,key=key+'-offset')
    limit=b.selectbox(label+' page size',[10,20,50,100,200],index=1,key=key+'-limit')
    return int(offset),int(limit)


def cases(action,summary):
    st.header('Case explorer')
    st.caption('Inspect committed observations and eligible intervals · no analytical re-execution')
    with st.expander('Case pagination'):
        offset,limit=page_controls('Case','industrial-cases')
    data=fetch(action,summary,'/cases','cases',offset=offset,limit=limit)
    if data is None:
        st.info('Load the case inventory.'); return
    name=case_label(data['scope']['case_notion'])
    st.caption('Confirmed case notion: '+data['scope']['case_notion'])
    outcome('Observed case span',data['span_outcome'])
    page_caption(name+'s',data['page'])
    if not data['cases']:
        st.info('No cases on this page.'); return
    st.dataframe(pd.DataFrame(data['cases']).rename(columns={'case_id':name+' ID','event_count':'Events','first_timestamp':'First observation (UTC)','last_timestamp':'Last observation (UTC)','observed_span_seconds':'Observed span (s)'}),hide_index=True)
    case_id=st.selectbox('Select '+name.lower(),[r['case_id'] for r in data['cases']],key='industrial-selected-case')
    with st.expander('Detail pagination'):
        eo,el=page_controls('Event','industrial-events')
        io,il=page_controls('Interval','industrial-intervals')
    detail=fetch(action,summary,'/cases/detail','case detail',case_id=case_id,event_offset=eo,event_limit=el,interval_offset=io,interval_limit=il)
    if detail is None: return
    if detail['case']['case_id']!=case_id:
        st.error('Case identity mismatch.'); return
    st.subheader(name+' detail')
    st.text(case_id)
    col1,col2=st.columns(2)
    col1.metric('Observed events',detail['case']['event_count'])
    col2.metric('Observed span',duration(detail['case']['observed_span_seconds']))
    st.caption('Observed span is not necessarily production lead time.')
    st.subheader('Eligible timing intervals')
    outcome('Processing',detail['processing_outcome']); outcome('Queue waiting',detail['waiting_outcome'])
    page_caption('Intervals',detail['interval_page'])
    if detail['intervals']:
        df=pd.DataFrame(detail['intervals'])
        chart_df=df.assign(Metric=df['metric'].map({'processing_duration':'Processing','queue_waiting_time':'Queue waiting'}))
        # Use actual endpoints, never reconstruct duration or join missing observations.
        chart_df['Start UTC']=pd.to_datetime(chart_df['start'],utc=True)
        chart_df['End UTC']=pd.to_datetime(chart_df['end'],utc=True)
        order=timeline_activity_order(detail['intervals'])
        same_day=chart_df['Start UTC'].min().date()==chart_df['End UTC'].max().date()
        time_axis=alt.Axis(format='%H:%M:%S' if same_day else '%m-%d %H:%M:%S',tickCount=6,labelOverlap='greedy')
        time_title='Time (UTC) · '+str(chart_df['Start UTC'].min().date()) if same_day else 'Time (UTC)'
        base=alt.Chart(chart_df).encode(y=alt.Y('activity:N',title='Activity',sort=order,axis=alt.Axis(labelOverlap=False,labelLimit=200,labelFontSize=12)),
            color=alt.Color('Metric:N',scale=alt.Scale(domain=list(COLORS),range=list(COLORS.values()))),
            tooltip=['activity','Metric','start','end',alt.Tooltip('duration_seconds:Q',title='Duration (s)')])
        bars=base.transform_filter(alt.datum.duration_microseconds>0).mark_bar(size=15).encode(x=alt.X('Start UTC:T',scale=alt.Scale(type='utc'),axis=time_axis,title=time_title),x2='End UTC')
        zeros=base.transform_filter(alt.datum.duration_microseconds==0).mark_tick(thickness=2,size=20).encode(x=alt.X('Start UTC:T',scale=alt.Scale(type='utc'),axis=time_axis,title=time_title))
        st.altair_chart((bars+zeros).properties(height=max(200,36*len(order))),use_container_width=True)
        st.caption('Current interval page only · activities ordered by earliest displayed interval. Ticks indicate eligible zero-duration intervals. Overlapping intervals may share a lane.')
        st.dataframe(df.rename(columns={'metric':'Metric','activity':'Activity','source_event_indices':'Source indices','start':'Start (UTC)','end':'End (UTC)','duration_seconds':'Duration (s)','duration_microseconds':'Duration (µs)'}),hide_index=True)
    else:
        st.info('No eligible intervals on this page.')
    st.caption('Missing intervals do not mean zero duration. Source indices can refer to observations on another page.')
    st.subheader('Event observations')
    page_caption('Events',detail['event_page'])
    st.dataframe(pd.DataFrame(detail['events']).rename(columns={'source_event_index':'Source index','activity':'Activity','timestamp':'Observation (UTC)','lifecycle':'Lifecycle'}),hide_index=True)
    with st.expander('Traceability'):
        st.json({'scope':detail['scope'],'canonical_evidence_id':detail['canonical_evidence_id']})
    st.download_button('Export displayed case detail',json.dumps(detail,indent=2),'case-detail.json','application/json')


def answer(entry,index,expanded):
    a=entry['answer']
    # Model and user text remain plain text (never HTML/Markdown interpretation).
    with st.expander('Latest exchange' if expanded else f'Previous exchange {index}',expanded=expanded):
        with st.chat_message('user'):
            st.text(entry['question'])
        with st.chat_message('assistant'):
            st.caption('AI interpretation · '+a['model']+' · '+a['prompt_version'])
            for item in a['statements']:
                st.text(item['text'])
                st.caption('Evidence: '+', '.join(item['fact_ids']))
        st.subheader('Referenced evidence')
        rows=fact_rows(a)
        if rows:
            st.dataframe(pd.DataFrame(rows),hide_index=True)
        facts=referenced_facts(a)
        for fact in facts:
            if 'target' not in fact:
                st.caption(fact['id']+' · '+fact_label(fact))
                st.text(fact.get('meaning',fact.get('execution','')))
                if 'evidence_status' in fact: st.caption('Evidence: '+fact['evidence_status'])
            for limit in fact.get('limitations',[]):
                st.caption(fact['id']+' · '+limit)
        with st.container():
            # Avoid nested expanders on older Streamlit releases. Detailed references are opt-in.
            if st.checkbox('Show source references',key=f'industrial-evidence-{index}'):
                for fact in facts:
                    st.text(fact['id']+' · '+', '.join(fact.get('evidence_ids',[])))
                    if 'zero_count' in fact: st.text('Observed zero: '+str(fact['zero_count']))
        st.caption('Evidence references are validated. Generated interpretation requires analyst review.')
        st.download_button('Export AI explanation',json.dumps(a,indent=2),'ai-explanation.json','application/json',key=f'industrial-answer-export-{index}')
