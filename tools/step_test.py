"""Extract the real quiz admission step body from the workflow and run it under bash -e."""
import re,subprocess,tempfile,os,sys
src=open('/tmp/q1/.github/workflows/lordchrist-quiz-series-04-poster.yml').read()
import yaml
wf=yaml.safe_load(src)
job=wf['jobs']['scheduled-admission']
step=[s for s in job['steps'] if s.get('id')=='admission'][0]
body=step['run']
print("Extracted step body: %d lines" % len(body.splitlines()))
# Replace the two network module calls with stubs so we can drive exit codes
stub='''python() {
  case "$*" in
    *"validate-series"*) return 0 ;;
    *"telegram_publication_freshness admission"*) echo '{"requires_writer": false, "eligible": false, "reason": "publication_not_due"}'; return ${ADM_RC:-0} ;;
    *) return 0 ;;
  esac
}
gh() { echo "deadbeef"; }
export -f python gh 2>/dev/null
'''
for rc in (0,3,5):
    with tempfile.NamedTemporaryFile('w',suffix='.sh',delete=False) as fh:
        fh.write(stub+f'ADM_RC={rc}\n'+body+'\n')
        p=fh.name
    env={**os.environ,"GITHUB_REPOSITORY":"o/r",'GITHUB_OUTPUT':'/tmp/aud/out.txt','GITHUB_STEP_SUMMARY':'/tmp/aud/sum.txt','GITHUB_SHA':'deadbeef','GH_TOKEN':'x','MAX_PUBLICATION_LAG_MINUTES':'120'}
    r=subprocess.run(['bash',p],capture_output=True,text=True,env=env)
    print(f"  admission exit {rc} -> step exits {r.returncode:2}  {'ABORTED' if r.returncode not in (0,) else 'handled'}  stderr={r.stderr.strip()[:60]}")

# Now prove the PROPOSED fix handles all three
FIX = '''          set -uo pipefail
          decision="$(python -m video_channel_manager.telegram_publication_freshness admission --release x --ledger y --max-lag-minutes 120)"
          rc=$?
          set -e
          case "$rc" in
            0) ;;
            3) echo "::notice::benign no-op"; echo "requires_writer=false" >> "$GITHUB_OUTPUT"; exit 0 ;;
            5) echo "::error::queue blocked; reconcile"; exit 1 ;;
            *) exit "$rc" ;;
          esac
'''
print()
print("PROPOSED FIX under the same harness:")
for rc in (0,3,5,7):
    with tempfile.NamedTemporaryFile('w',suffix='.sh',delete=False) as fh:
        fh.write(stub+f'ADM_RC={rc}\n'+FIX)
        p=fh.name
    open('/tmp/aud/out.txt','w').close()
    r=subprocess.run(['bash',p],capture_output=True,text=True,env={**os.environ,'GITHUB_OUTPUT':'/tmp/aud/out.txt','GITHUB_REPOSITORY':'o/r'})
    out=open('/tmp/aud/out.txt').read().strip()
    print(f"  admission exit {rc} -> step exits {r.returncode}  output={out!r}  {'ok' if (rc==0 and r.returncode==0) or (rc==3 and r.returncode==0) or (rc in (5,7) and r.returncode==1) else 'CHECK'}")
