"""Build the exact upstream OCPs, without importing driving daemons."""
import hashlib, json, os, sys, pathlib, subprocess, shutil
from pathlib import Path
root=Path.cwd()
out=root/'runtime'
def run(*args,**kwargs):
    subprocess.run(args,check=True,**kwargs)
def digest(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()
def manifest(d,**meta):
    fs=[dict(name=f.name,sha256=digest(f)) for f in sorted(d.iterdir()) if f.is_file() and f.name!='manifest.json']
    (d/'manifest.json').write_text(json.dumps(dict(format=1,files=fs,**meta)))
if sys.argv[1]=='numerics':
    nd=out/'blas'
    shutil.copytree(root/'packages/numpy.libs',nd)
    manifest(nd,numpy="2.5.3",abi='scipy_dgesdd_64_',library=next(nd.glob('*openblas*')).name)
    base=root/'source/opendbc_repo/opendbc/car/torque_data'
    shutil.copytree(base/'lat_models',out/'lat_models')
    shutil.copy(base/'neural_ff_weights.json',out)
    sys.exit()
wheel=next(Path('.').glob('comma_deps_acados*whl'))
assert digest(wheel)=='3b451852e83d62815cead999ab31073db9be60307f772650336cdd4534f12b9e'
ac=next((root/'packages/acados').rglob('libacados.so')).parent.parent
print(list((ac/'lib').iterdir()),flush=True)
for f in ac.rglob('t_renderer*'): f.chmod(0o755)
folder=ac/'interfaces/acados_template'
folder.mkdir(parents=True,exist_ok=True)
link=folder/'acados_template'
if not link.exists(): link.symlink_to(ac.parent/'acados_template',target_is_directory=True)
print(list((ac/'bin').glob('*')),flush=True)
os.environ.update(ACADOS_SOURCE_DIR=str(ac),PYTHONPATH=str(root/'packages')+':'+str(root/'source'),LD_LIBRARY_PATH=str(ac/'lib'))
print(list(ac.iterdir()),flush=True)
d=out/'mpc'
d.mkdir()
for f in ('libacados.so','libhpipm.so','libblasfeo.so','libqpOASES_e.so.3.1','libqpOASES_e.so'):
    src=ac/'lib'/f
    shutil.copy(src if src.is_file() else next((ac/'lib').glob('libqpOASES_e.so*')),d/f)
for kind,name in [('lat','lateral'),('long','longitudinal')]:
    path=root/f'source/openpilot/selfdrive/controls/lib/{name}_mpc_lib/{kind}_mpc.py'
    txt=path.read_text()
    if kind=='long':
        txt=txt[:txt.index("from openpilot.cereal")]+'from openpilot.selfdrive.modeld.constants import index_function\n'+txt[txt.index("if __name__"):]
        txt=txt[:txt.index("def get_jerk_factor")]+txt[txt.index("def get_safe_obstacle_distance"):]
    txt=txt[:txt.index("class "+name.capitalize()+"Mpc")]+txt[txt.rindex('if __name__'):]
    gen=path.with_name('audit_generate.py')
    gen.write_text(txt)
    run(sys.executable,str(gen),cwd=path.parent)
    b=path.parent/'c_generated_code'
    run("make","-j2","ocp_shared_lib",cwd=b)
    shutil.copy(b/('libacados_ocp_solver_'+kind+'.so'),d)
manifest(d,acados="0.2.2.post103",abi="ocp-double-i32",architecture="x86_64",wheel_sha256=digest(wheel))
