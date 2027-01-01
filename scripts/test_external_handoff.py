import io,json,sys,tempfile,unittest,zipfile,subprocess,time
from pathlib import Path
import external_handoff as e
import clip_lib as lib

class TestExternal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media=tempfile.TemporaryDirectory()
        p=Path(cls.media.name); ff=lib.load_config()["ffmpeg"]
        for name,dim in (("portrait.png","90x160"),("landscape.png","160x90")):
            subprocess.run([ff,"-v","error","-f","lavfi","-i",f"color=blue:s={dim}","-frames:v","1","-threads","1",str(p/name)],check=True,capture_output=True)
        subprocess.run([ff,"-v","error","-f","lavfi","-i","color=blue:s=90x160:r=10","-t","2","-c:v","libx264","-pix_fmt","yuv420p","-threads","1",str(p/"video.mp4")],check=True,capture_output=True)
        cls.png=(p/"portrait.png").read_bytes();cls.wrong=(p/"landscape.png").read_bytes();cls.mp4=(p/"video.mp4").read_bytes()
    @classmethod
    def tearDownClass(cls):cls.media.cleanup()
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.root=Path(self.t.name);self.addCleanup(self.t.cleanup)
        self.cfg={"project":"demo","canon":{"refs":{},"local_refs":{"cat":"refs/cat.png"},"ref_rule_short":"Same cat.","must":["No extra cats."],"must_short":"One cat.","style_short":"Photo.","neg_short":"No text."},
                  "image":{"aspect_ratio":"9:16"},"video":{"aspect_ratio":"9:16","duration":2},
                  "scenes":[{"id":"S01","scene":"Cat in snow.","motion":"Camera still.","refs":["cat"],"t":[0,2],"cut":4}]}
        self.path=self.root/"project.json"; self.save()
        ref=self.root/"refs/cat.png";ref.parent.mkdir();ref.write_bytes(self.png)
        for g in ("script-ok.json","prompts-ok.json"):lib.write_json(self.root/".gates"/g,{"at":int(time.time())})
    def save(self):lib.write_json(self.path,self.cfg)
    def export(self,kind="frame"):return e.export_packet(self.root,"S01",kind,"ChatGPT")
    def accepted_frame(self):
        self.export();e.import_result(self.root,"S01","frame",self.png)
        lib.write_json(self.root/"clip-memory/reports/frames-review.json",{"frames":{"S01":{"sha1":lib.file_sha1(self.root/"frames/S01.png"),"verdict":"accept","checks":[{"kind":k,"ok":True} for k in lib.FRAME_REVIEW_KINDS]}}})
    def test_packet_has_exact_prompt_and_reference(self):
        data,m=self.export()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.read("prompt.txt").decode(),"Cat in snow.\n\nSame cat.\n\nOne cat.\n\nPhoto.\n\nNo text.")
            self.assertEqual(z.read(m["references"][0]["file"]),self.png)
            self.assertEqual(json.loads(z.read("manifest.json"))["scene"],"S01")
    def test_return_frame_without_auto_acceptance(self):
        self.export();out=e.import_result(self.root,"S01","frame",self.png)
        self.assertEqual(out["status"],"returned_for_review")
        self.assertTrue((self.root/"frames/S01.png").is_file())
        self.assertTrue(lib.frames_review_problems(self.root,["S01"]))
        with self.assertRaises(ValueError):e.import_result(self.root,"S01","frame",self.png)
    def test_reject_wrong_ratio(self):
        self.export()
        with self.assertRaises(ValueError):e.import_result(self.root,"S01","frame",self.wrong)
        self.assertFalse((self.root/"frames/S01.png").exists())
    def test_reject_stale(self):
        self.export();self.cfg["scenes"][0]["scene"]="A different scene.";self.save()
        with self.assertRaises(ValueError):e.import_result(self.root,"S01","frame",self.png)
    def test_gate_required(self):
        (self.root/".gates/script-ok.json").unlink()
        with self.assertRaises(ValueError):self.export()
    def test_video_requires_frame_review_and_returns(self):
        self.export();e.import_result(self.root,"S01","frame",self.png)
        with self.assertRaises(ValueError):self.export("video")
        lib.write_json(self.root/"clip-memory/reports/frames-review.json",{"frames":{"S01":{"sha1":lib.file_sha1(self.root/"frames/S01.png"),"verdict":"accept","checks":[{"kind":k,"ok":True} for k in lib.FRAME_REVIEW_KINDS]}}})
        data,m=e.export_packet(self.root,"S01","video","Flow")
        self.assertTrue(any(x["role"]=="starting_frame" for x in m["references"]))
        result=e.import_result(self.root,"S01","video",self.mp4)
        self.assertEqual(result["status"],"returned_for_review")
        self.assertEqual((self.root/"clips/S01.mp4").read_bytes(),self.mp4)
    def test_source_map(self):
        lib.write_json(self.root/"clip-memory/script/shotlist.json",{"shots":[{"id":"S02","src":"S01"}]})
        m,_=e.packet(self.root,"S02","frame");self.assertEqual(m["filename"],"frames/S01.png")
    def test_reject_path(self):
        self.cfg["canon"]["local_refs"]["cat"]="../outside.png";self.save()
        with self.assertRaises(ValueError):self.export()
    def test_http_studio_entry(self):
        import clip_studio as studio
        from http.server import ThreadingHTTPServer
        import threading,urllib.request,urllib.parse,urllib.error
        studio.PROJECT_DIR=str(self.root)
        srv=ThreadingHTTPServer(("127.0.0.1",0),studio.Handler)
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        base=f"http://127.0.0.1:{srv.server_port}"
        q=urllib.parse.urlencode({"project":str(self.root),"scene":"S01","kind":"frame","provider":"ChatGPT"})
        def req(path,data=None,headers=None):
            with urllib.request.urlopen(urllib.request.Request(base+path,data=data,headers=headers or {}),timeout=10) as r:return r.read()
        html=req("/")
        self.assertIn(b"externalScene",html)
        manifest=json.loads(req("/api/external?"+q))["manifest"]
        self.assertEqual(manifest["scene"],"S01")
        with self.assertRaises(urllib.error.HTTPError) as err:req("/api/external/export?"+q,b"")
        self.assertEqual(err.exception.code,403)
        z=req("/api/external/export?"+q,b"",{"Origin":base})
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(z)))
        data=json.loads(req("/api/external/return?"+q,self.png,{"Origin":base,"Content-Type":"application/octet-stream"}))
        self.assertEqual(data["status"],"returned_for_review")
        self.assertTrue(json.loads(req("/api/external?"+q))["exists"])
    def test_no_export(self):
        with self.assertRaises(ValueError):e.import_result(self.root,"S01","frame",self.png)

if __name__=="__main__":unittest.main(verbosity=2)
