"""Read authorized local rlogs; output only diagnostic summaries, no live I/O."""
import argparse
import json
import pathlib
import capnp
from continuity_review import review, load_curve

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--schema-dir',required=True,type=pathlib.Path)
    p.add_argument('--curve-source',required=True,type=pathlib.Path)
    p.add_argument('rlogs',nargs='+',type=pathlib.Path)
    a=p.parse_args()
    root=a.schema_dir.resolve(); schema=capnp.load(str(root/'log.capnp'),imports=[str(root)])
    curve=load_curve(a.curve_source)
    for f in a.rlogs:
        print(json.dumps({'file':f.name,'summary':review(f,schema,curve)}))
