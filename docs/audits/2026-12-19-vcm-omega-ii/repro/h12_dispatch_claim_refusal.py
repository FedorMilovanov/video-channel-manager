import subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0,'src')
from video_channel_manager.telegram_dispatch_claim import consume_dispatch_claim

def git(root,*a):
    return subprocess.check_output(["git","-C",str(root),*a],text=True).strip()

with tempfile.TemporaryDirectory() as td:
    td=Path(td); root=td/'state'; root.mkdir(); remote=td/'remote.git'
    git(root,'init','-q','-b','main'); git(root,'config','user.email','a@b'); git(root,'config','user.name','a')
    (root/'seed.json').write_text('{}')
    git(root,'add','-A'); git(root,'commit','-qm','init')
    subprocess.run(['git','init','-q','--bare',str(remote)],check=True)
    git(root,'remote','add','origin',str(remote))
    base=git(root,'rev-parse','HEAD')
    git(root,'push','-q','origin',f'{base}:refs/heads/state/x')
    commit=consume_dispatch_claim(root,'state/x',root/'claim.json','{"intent_id":"protected-git-v1-abc"}',base,git)
    print('winner committed claim:', commit[:10])
    root2=td/'clone2'
    subprocess.run(['git','clone','-q',str(remote),str(root2)],check=True)
    git(root2,'fetch','-q','origin','state/x'); git(root2,'checkout','-q','FETCH_HEAD')
    git(root2,'config','user.email','a@b'); git(root2,'config','user.name','a')
    base2=git(root2,'rev-parse','HEAD')
    try:
        consume_dispatch_claim(root2,'state/x',root2/'claim.json','{"intent_id":"protected-git-v1-abc"}',base2,git)
        print('SECOND PROCESS WON -> duplicate send possible')
    except ValueError as exc:
        print('second process refused:', exc)
    print('remote ref:', git(root,'ls-remote','origin','refs/heads/state/x').split()[0][:10])
