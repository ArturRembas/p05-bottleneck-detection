"""Standard-library tests for the presentation contract; no provider or UI runtime."""
import ast
import copy
from pathlib import Path
import unittest
from industrial_presentation import duration, case_label, fact_rows, referenced_facts, visible_history, timeline_activity_order

ROOT=Path(__file__).resolve().parents[1]

def sample():
    p={'id':'P3','metric':'processing_duration','level':'PERFORMANCE','target':'Inspection','mean_seconds':1200,'observations':12,'population':12,'positive_count':12,'evidence_status':'available','evidence_ids':['internal-mining']}
    q={**p,'id':'Q3','metric':'queue_waiting_time','mean_seconds':0,'positive_count':0}
    n={**p,'id':'Q5','metric':'queue_waiting_time','mean_seconds':None,'positive_count':None,'evidence_status':'unavailable'}
    f={**q,'id':'F9','metric':None,'level':'L2','rank':None,'group':None,'status':'no_positive_signal'}
    return {'analysis_id':'a','result_revision':'r','statements':[{'text':'Example.','fact_ids':['P3','Q3','Q5','F9','METHOD']}], 'facts':[p,q,n,f,{'id':'METHOD','meaning':'Method','evidence_ids':[]},{**p,'id':'P1'}]}

class PresentationTests(unittest.TestCase):
    def test_duration_zero_and_null(self):
        self.assertEqual(duration(None),'Not available')
        self.assertEqual(duration(0),'0 s')
        self.assertEqual(duration(165),'2 min 45 s')
        self.assertEqual(duration(1200),'20 min')

    def test_referenced_facts_only(self):
        self.assertEqual([f['id'] for f in referenced_facts(sample())],['P3','Q3','Q5','F9','METHOD'])

    def test_evidence_categories_distinct(self):
        r=fact_rows(sample())
        self.assertEqual([x['Evidence type'] for x in r],['Processing duration','Queue waiting','Queue waiting','L2 · Queue candidate'])

    def test_measurement_table_null_not_zero(self):
        r=fact_rows(sample())
        self.assertEqual([x['Mean duration'] for x in r],['20 min','0 s','Not available','0 s'])
        self.assertIsNone(r[2]['Positive'])
        self.assertEqual(r[1]['Positive'],0)

    def test_no_mutation(self):
        a=sample(); original=copy.deepcopy(a)
        fact_rows(a); referenced_facts(a)
        self.assertEqual(a,original)

    def test_history_bound_to_exact_revision(self):
        a=sample(); b={**a,'result_revision':'old'}; c={**a,'analysis_id':'other'}
        h=[{'question':'A','answer':a},{'question':'B','answer':b},{'question':'C','answer':c}]
        self.assertEqual(visible_history(h,a),h[:1])

    def test_case_notion_not_inferred(self):
        self.assertEqual(case_label('production order'),'Production order')
        self.assertEqual(case_label('case'),'Case')
        self.assertEqual(case_label('MO001'),'Case')

    def test_existing_http_calls_unchanged(self):
        old=ast.parse((ROOT/'live_dashboard_workspace.py').read_text())
        new=ast.parse((ROOT/'industrial_workspace.py').read_text())
        def actions(tree):
            return sorted(ast.dump(n,include_attributes=False) for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='action')
        self.assertEqual(actions(old),actions(new))
        for name in ('call','action'):
            def function(tree): return next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
            self.assertEqual(ast.dump(function(old)),ast.dump(function(new)))

    def test_existing_dashboard_fetches_unchanged(self):
        def calls(path):
            tree=ast.parse(path.read_text())
            return sorted(ast.dump(n) for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='fetch')
        self.assertEqual(calls(ROOT/'dashboard_views.py'),calls(ROOT/'industrial_views.py'))

    def test_timeline_orders_actual_intervals_without_mutation(self):
        rows = [
            {'activity':'Assembly','start':'2026-01-01T00:25:00Z'},
            {'activity':'Welding','start':'2026-01-01T00:03:00Z'},
            {'activity':'Cutting','start':'2026-01-01T00:00:00Z'},
            {'activity':'Inspection','start':'2026-01-01T00:05:00Z'},
            {'activity':'Welding','start':'2026-01-01T00:02:00Z'},
            {'activity':'Packaging','start':'2026-01-01T00:29:00Z'},
        ]
        original = copy.deepcopy(rows)
        self.assertEqual(timeline_activity_order(rows),['Cutting','Welding','Inspection','Assembly','Packaging'])
        self.assertEqual(rows,original)

    def test_timeline_empty_and_equal_start_ties(self):
        self.assertEqual(timeline_activity_order([]),[])
        rows=[{'activity':'B','start':'2026-01-01T00:00:00Z'},
              {'activity':'A','start':'2026-01-01T01:00:00+01:00'}]
        self.assertEqual(timeline_activity_order(rows),['A','B'])

    def test_compiles(self):
        for p in ('industrial_workspace.py','industrial_views.py','industrial_presentation.py'):
            compile((ROOT/p).read_text(),p,'exec')

if __name__=='__main__': unittest.main()
