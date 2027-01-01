"""Regression for the plan freshness check in Controls.publish, without importing a car stack."""
import ast
import itertools
from pathlib import Path
import sys
from types import SimpleNamespace

def check(path):
  tree = ast.parse(Path(path).read_text(encoding="utf-8"))
  methods = [n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name == 'publish']
  publish, = [m for m in methods if any(isinstance(c,ast.Call) and isinstance(c.func,ast.Name)
                                      and c.func.id == 'signal_stop_object_requested' for c in ast.walk(m))]
  expr, = [kw.value for c in ast.walk(publish) if isinstance(c,ast.Call) and isinstance(c.func,ast.Name)
           and c.func.id == 'signal_stop_object_requested' for kw in c.keywords if kw.arg == 'inputs_ready']
  code = compile(ast.Expression(expr), str(path), "eval")
  assigned = [n for n in publish.body if isinstance(n,ast.Assign) and n.lineno < expr.lineno and
              any(isinstance(t,ast.Name) and t.id == 't_since_plan' for t in n.targets)]
  count = 0
  for plan,radar,ok in itertools.product((-1,0,1,19,20,21,45),(-1,0,1,19,20,21,45),(True,False)):
    sm = SimpleNamespace(frame=100,recv_frame={'longitudinalPlan':100-plan,'radarState':100-radar},
                         all_checks=lambda names: ok and set(names)=={'longitudinalPlan','radarState'})
    ns={'self':SimpleNamespace(sm=sm),'DT_CTRL':0.01,'__builtins__':{}}
    for a in assigned:
      ns['t_since_plan']=eval(compile(ast.Expression(a.value),str(path),'eval'),ns)
    got=eval(code,ns)
    assert got == (ok and 0 <= plan <= 20 and 0 <= radar <= 20), (plan,radar,ok,got)
    count+=1
  print('PASS: %d plan and radar age combinations' % count)

if __name__=='__main__':
  check(sys.argv[1])