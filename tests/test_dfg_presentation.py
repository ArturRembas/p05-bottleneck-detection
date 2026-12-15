import ast
import copy
from pathlib import Path
import unittest
from industrial_presentation import select_dfg_view

ROOT=Path(__file__).resolve().parents[1]

def sample():
    return {'activities':[{'activity':a,'count':12} for a in 'ABCDE'],
            'transitions':[{'source_activity':a,'target_activity':b,'count':n} for a,b,n in [('A','B',10),('B','C',3),('C','A',10),('B','B',5),('D','C',1)]],
            'provenance':{'revision':'r'}}

class DfgTests(unittest.TestCase):
    def test_full_keeps_isolated_nodes(self):
        d=sample(); self.assertEqual(select_dfg_view(d),d)
    def test_frequency_limit_and_tie(self):
        d=sample(); r=select_dfg_view(d,'frequent',2)
        self.assertEqual([(e['source_activity'],e['target_activity'],e['count']) for e in r['transitions']],[('A','B',10),('C','A',10)])
        self.assertEqual([a['activity'] for a in r['activities']],list('ABC'))
    def test_hotspot_rare_edge_kept(self):
        r=select_dfg_view(sample(),'hotspots',hot_edges={('D','C'),('X','Y')})
        self.assertEqual(r['transitions'],[sample()['transitions'][-1]])
    def test_neighbourhood_preserves_loop_and_in_out(self):
        r=select_dfg_view(sample(),'neighbourhood',activity='B')
        self.assertEqual(len(r['transitions']),3)
        self.assertEqual(set((e['source_activity'],e['target_activity']) for e in r['transitions']),{('A','B'),('B','B'),('B','C')})
    def test_isolated_and_empty(self):
        self.assertEqual(select_dfg_view(sample(),'neighbourhood',activity='E')['activities'],[{'activity':'E','count':12}])
        self.assertEqual(select_dfg_view(sample(),'hotspots')['activities'],[])
    def test_no_mutation_or_invented_edges(self):
        d=sample(); original=copy.deepcopy(d)
        for mode in ('frequent','self_loops','hotspots','neighbourhood','full'):
            r=select_dfg_view(d,mode,limit=1,hot_edges={('D','C')},activity='B')
            self.assertTrue(all(e in original['transitions'] for e in r['transitions']))
            self.assertTrue(all(a in original['activities'] for a in r['activities']))
        self.assertEqual(d,original)
    def test_invalid_mode_and_limit(self):
        for mode,limit in [('unknown',1),('frequent',0),('hotspots',True)]:
            with self.assertRaises(ValueError): select_dfg_view(sample(),mode,limit)
    def test_full_export_uses_original_response(self):
        t=ast.parse((ROOT/'industrial_workspace.py').read_text())
        calls=[n for n in ast.walk(t) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='download_button' and n.args and isinstance(n.args[0],ast.Constant) and n.args[0].value=='Export complete DFG']
        self.assertEqual(len(calls),1); self.assertEqual(ast.unparse(calls[0].args[1]),'json.dumps(f, indent=2)')

    def test_frequent_excludes_even_dominant_self_loop(self):
        d=sample(); d['transitions'][3]['count']=1000
        r=select_dfg_view(d,'frequent',4)
        self.assertEqual(len(r['transitions']),4)
        self.assertTrue(all(e['source_activity']!=e['target_activity'] for e in r['transitions']))
        self.assertEqual(d['transitions'][3]['count'],1000)

    def test_self_loop_view_preserves_original_counts(self):
        d=sample(); r=select_dfg_view(d,'self_loops')
        self.assertEqual(r['transitions'],[d['transitions'][3]])
        self.assertEqual(r['activities'],[d['activities'][1]])

    def test_self_loop_remains_available_as_hotspot(self):
        d=sample(); r=select_dfg_view(d,'hotspots',hot_edges={('B','B')})
        self.assertEqual(r['transitions'],[d['transitions'][3]])

    def test_only_self_loops_has_empty_cross_activity_view(self):
        d=sample(); d['transitions']=[d['transitions'][3]]
        r=select_dfg_view(d,'frequent')
        self.assertEqual(r['transitions'],[])
        self.assertEqual(r['activities'],[])
        self.assertEqual(select_dfg_view(d,'full'),d)
