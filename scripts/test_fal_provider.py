import json, os, sys, tempfile, time, unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch, Mock
import fal_provider as f
class TestFal(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name).resolve()
        (self.root/"clip-memory").mkdir(); (self.root/"refs").mkdir(); (self.root/"clips").mkdir(); (self.root/".gates").mkdir()
        (self.root/"refs"/"cat.png").write_bytes(b"reference")
        self.p=self.root/"project.json"
        self.cfg={"project":"test","video":{"provider":"fal","model":"happywan/video","resolution":"720p","duration":20,"aspect_ratio":"9:16"},"canon":{"must":["Correct character"]},"scenes":[{"id":"S01","motion":"Scene 1","video_refs":["refs/cat.png"]}]}
        f.write(self.p,self.cfg)
        self.r,self.jobs=f.request_plan(self.p,["S01"])
    def tearDown(self): self.t.cleanup()
    def gates(self):
        for n in ("script-ok.json","prompts-ok.json"):f.write(self.root/".gates"/n,{"at":int(time.time())})
    def quote(self, usd="1.00", balance="2.00"):
        q={"provider":"fal","created_at":f.now(),"jobs":self.jobs,"fingerprint":f.digest(self.jobs),"live":True,"verdict":"READY_FOR_APPROVAL","usd":usd,"pricing":"account","balance":{"balance_usd":balance},"items_usd":[usd]}
        f.write(f.quote_path(self.root),q); return q
    def test_plan(self):
        q=f.plan(self.root,self.jobs,False);self.assertFalse(q["live"]);self.assertEqual(Decimal(q["usd"]),Decimal("1.00"));self.assertEqual(q["verdict"],"ESTIMATE")
    def test_wrong_provider(self):
        self.cfg["video"]["provider"]="api";f.write(self.p,self.cfg)
        with self.assertRaises(ValueError):f.request_plan(self.p,["S01"])
    def test_reference_outside(self):
        self.cfg["scenes"][0]["video_refs"]=["../not-allowed.png"];f.write(self.p,self.cfg)
        with self.assertRaises(ValueError):f.request_plan(self.p,["S01"])
    def test_no_video_ref(self):
        self.cfg["scenes"][0]["video_inputs"]=["foo.mp4"];f.write(self.p,self.cfg)
        with self.assertRaises(ValueError):f.request_plan(self.p,["S01"])
    def test_no_approval(self):
        self.gates();self.quote()
        with self.assertRaises((RuntimeError,FileNotFoundError)):f.validate_approval(self.root,self.jobs)
    def test_missing_native_gate(self):
        q=self.quote();f.approve(self.root,self.jobs,q["fingerprint"],"1.00","test approval")
        with self.assertRaises(RuntimeError):f.validate_approval(self.root,self.jobs)
    def test_cap(self):
        q=self.quote()
        for v in (".99","2.01"):
            with self.assertRaises(RuntimeError):f.approve(self.root,self.jobs,q["fingerprint"],v,"test approval")
    def test_offline_cannot_approve(self):
        q=f.plan(self.root,self.jobs,False)
        with self.assertRaises(RuntimeError):f.approve(self.root,self.jobs,q["fingerprint"],"1","test")
    def test_ref_change(self):
        q=self.quote();self.gates();f.approve(self.root,self.jobs,q["fingerprint"],"1.00","test")
        (self.root/"refs"/"cat.png").write_bytes(b"changed");_,j=f.request_plan(self.p,["S01"])
        with self.assertRaises(RuntimeError):f.validate_approval(self.root,j)
    def test_stale(self):
        q=self.quote();q["created_at"]="2020-01-01T00:00:00+00:00";f.write(f.quote_path(self.root),q)
        with self.assertRaises(RuntimeError):f.approve(self.root,self.jobs,q["fingerprint"],"1","test")
    def test_duplicate(self):
        f.append(f.ledger_path(self.root),{"event":"submitted","scene":"S01","request_id":"mock"})
        with self.assertRaises(RuntimeError):f.unresolved(self.root,["S01"])
    def test_existing_clip(self):
        (self.root/"clips"/"S01.mp4").write_bytes(b"video")
        with self.assertRaises(ValueError):f.request_plan(self.p,["S01"])
    def test_balance_api(self):
        reader=Mock(return_value={"username":"mock","credits":{"current_balance":1.75,"currency":"USD"}})
        r=f.fetch_balance("fake-readonly",reader);self.assertEqual(r["balance_usd"],"1.75")
        self.assertEqual(reader.call_args.args[0],f.BASE+"/account/billing?expand=credits")
    def test_balance_missing(self):
        with self.assertRaises(RuntimeError):f.fetch_balance("fake",Mock(return_value={"credits":{}}))
    def test_live_quote_exact(self):
        q={"currency":"USD","status":"complete","pricing":"account","confidence":"exact","cost_total":"1.00","items":[{"cost_total":"1.00","error":None}]}
        reader=Mock(return_value=q); amount,items=f.live_total(self.jobs,"fake",reader)
        self.assertEqual(amount,Decimal("1.00"));self.assertEqual(items,["1.00"])
        args=reader.call_args.args;self.assertEqual(args[2]["items"][0]["input"]["duration"],20);self.assertEqual(args[2]["items"][0]["input"]["reference_image_urls"],["https://example.com/reference.png"])
        q["status"]="partial"
        with self.assertRaises(RuntimeError):f.live_total(self.jobs,"fake",Mock(return_value=q))
    def test_shoot_block_insufficient(self):
        q=self.quote();self.gates();f.approve(self.root,self.jobs,q["fingerprint"],"1","test")
        with patch.object(f.lib,"user_dir",return_value=self.root/"user"),patch.object(f,"read_key",return_value="fake"),patch.object(f,"live_total",return_value=(Decimal("1"),["1"])),patch.object(f,"refresh_balance",return_value={"balance_usd":"0.5"}),patch.object(f,"json_http") as http:
            with self.assertRaises(RuntimeError):f.shoot(self.root,self.jobs)
            http.assert_not_called()
    def test_shoot_mock(self):
        q=self.quote();self.gates();f.approve(self.root,self.jobs,q["fingerprint"],"1","explicit test")
        # Actual pipeline control flow, isolated simulated API; no network, no real keys, no actual charges.
        fake=Mock();fake.upload_file.return_value="https://v3.fal.media/mock.png"
        with patch.dict(sys.modules,{"fal_client":fake}),patch.dict(os.environ,{},clear=False),patch.object(f.lib,"user_dir",return_value=self.root/"user"),patch.object(f,"read_key",return_value="fake"),patch.object(f,"live_total",return_value=(Decimal("1"),["1"])),patch.object(f,"refresh_balance",side_effect=[{"balance_usd":"2"},{"balance_usd":"2"},{"balance_usd":"1"}]),patch.object(f,"json_http",return_value={"request_id":"mock-request"}) as http,patch.object(f,"wait_result",return_value={"video":{"url":"https://v3.fal.media/mock.mp4"}}),patch.object(f,"download",side_effect=lambda u,d:d.write_bytes(b"video")),patch.object(f,"verify_video",return_value=None):
            f.shoot(self.root,self.jobs)
        self.assertFalse(f.approval_path(self.root).exists());self.assertTrue((self.root/"clips"/"S01.mp4").exists())
        self.assertEqual(http.call_count,1);self.assertEqual(http.call_args.args[0],f.QUEUE+"/"+f.MODEL);self.assertTrue(http.call_args.args[2]["audio"])
        self.assertEqual([x["event"] for x in f.led(self.root)],["intent","submitted","downloaded","batch_balance"])
        self.assertEqual(f.led(self.root)[-1]["account_delta_usd"],"1")
if __name__=="__main__":unittest.main(verbosity=2)

