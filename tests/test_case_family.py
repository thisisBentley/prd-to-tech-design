import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ("scripts" if (ROOT / "scripts").exists() else "tools")


class CaseFamilyTests(unittest.TestCase):
    def test_normalizes_aliases_versions_and_repairs(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); profile=root/'profile.json'; source=root/'source.txt'; out=root/'family.json'; spec=root/'spec.json'
            source.write_text('source evidence\n',encoding='utf-8')
            profile.write_text(json.dumps({'qualityTier':'GOLD_TRAJECTORY','stageOutcome':'GOLD_STAGE_FORMAL','projectOutcome':'IN_PROGRESS','allowedTrainingUses':['REVIEW_CORPUS'],'notAllowedAs':['GOLD_FORMAL_FULL_PROJECT'],'versionChain':[{'version':'v1','outcome':'FAIL'}],'reviewFindings':[{'id':'F-1','category':'SOURCE_CONFLICT'}],'repairs':[{'id':'R-1','findingIds':['F-1'],'action':'resolve'}]}),encoding='utf-8')
            spec.write_text(json.dumps({'familyId':'CASEFAM-TEST','canonicalKey':'TEST-1','title':'Test Case','aliases':[{'key':'TEST-1','role':'CANONICAL','relation':'canonical'},{'key':'TEST-OLD','role':'DERIVATIVE_REOPEN','relation':'same case family'}],'profilePath':'profile.json','sourceArtifacts':[{'path':'source.txt','kind':'CONVERSATION'}],'decisionDeltas':[{'deltaId':'D-1','category':'SOURCE_CONFLICT','before':'A','after':'B','evidenceRefs':['source.txt']}],'episodeRefs':['episode-1']}),encoding='utf-8')
            p=subprocess.run([sys.executable,str(TOOLS/'build_case_family.py'),'--spec',spec,'--out',out],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            d=json.loads(out.read_text()); self.assertEqual(d['status'],'READY_FOR_REVIEW'); self.assertEqual(len(d['findingRepairPairs']),1); self.assertEqual(len(d['aliases']),2)


if __name__=='__main__': unittest.main()
