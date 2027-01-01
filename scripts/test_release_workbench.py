import argparse
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import approved_final as final
import capabilities
import release_workbench as w
import clip_lib as lib

class TestWorkbench(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.root=Path(self.t.name).resolve()
        self.addCleanup(self.t.cleanup)
        lib.write_json(self.root/"project.json",{"project":"Test","platform":"youtube-shorts","scenes":[]})
    def test_map_complete(self):
        self.assertEqual(capabilities.problems(),[])
    def test_snapshot_no_approval(self):
        x=w.snapshot(self.root)
        self.assertFalse(x["release"]["approved"])
        self.assertEqual(x["release"]["packages"][0]["status"],"no_verified_final")
        self.assertEqual(x["decided"],0)
        self.assertIn("youtube-pack",[m["id"] for m in x["items"]])
        self.assertIn("pilatus-fal",[m["id"] for m in x["items"]])
    def test_continuity_and_decisions(self):
        lib.write_json(self.root/"clip-memory/script/shotlist.json",{"shots":[{"dir":"l2r"},{"states":{"prop":"intact"},"hit":3}],"joints":[{"after":"S01"}]})
        lib.log_decision(self.root,"capability","youtube-pack","take","publish on YouTube",source="test")
        x=w.snapshot(self.root)
        self.assertEqual(x["continuity"],{"shots":2,"joints":1,"dir":1,"states":1,"hit":1})
        self.assertEqual(x["decided"],1)
    def test_record_decision_validates(self):
        for cid,choice,reason in (("unknown","take","valid reason"),("youtube-pack","go","valid reason"),("youtube-pack","take","x")):
            with self.assertRaises(ValueError):w.record_decision(self.root,cid,choice,reason)
        self.assertTrue(w.record_decision(self.root,"youtube-pack","skip","no video for YouTube")["ok"])
        self.assertEqual(capabilities.decisions(self.root)["youtube-pack"]["choice"],"skip")
        self.assertEqual(w.snapshot(self.root)["decided"],1)
    def test_local_studio_decision_http(self):
        import threading
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        from http.server import ThreadingHTTPServer
        import clip_studio
        server=ThreadingHTTPServer(("127.0.0.1",0),clip_studio.Handler)
        th=threading.Thread(target=server.serve_forever,daemon=True)
        def post(origin,project):
            data=json.dumps({"project":str(project),"id":"youtube-pack","choice":"take","reason":"User explicitly selected this package"}).encode()
            req=Request(url+"/api/capabilities/decision",data=data,headers={"Content-Type":"application/json","Origin":origin})
            return json.load(urlopen(req,timeout=5))
        url="http://127.0.0.1:"+str(server.server_port)
        with patch.object(clip_studio,"PROJECT_DIR",str(self.root)):
            th.start()
            try:
                with self.assertRaises(HTTPError) as bad:post("https://evil.invalid",self.root)
                self.assertEqual(bad.exception.code,403)
                with self.assertRaises(HTTPError) as stale:post(url,self.root/"other")
                self.assertEqual(stale.exception.code,409)
                self.assertTrue(post(url,self.root)["ok"])
                state=json.load(urlopen(url+"/api/state",timeout=5))
                self.assertEqual(state["workbench"]["decided"],1)
                self.assertEqual(capabilities.decisions(self.root)["youtube-pack"]["choice"],"take")
            finally:
                server.shutdown();server.server_close();th.join(5)
    def test_unapproved_blocks_pack(self):
        with self.assertRaisesRegex(ValueError,"No verified"):
            w.pack_youtube(argparse.Namespace(project=str(self.root)))
    def test_path_escape(self):
        with self.assertRaises(ValueError):w.child(self.root,"../outside")
    def test_synthetic_pack_and_no_overwrite(self):
        ff=lib.load_config().get("ffmpeg")
        if not ff or not Path(ff).is_file(): self.skipTest("ffmpeg missing")
        out=self.root/"output";out.mkdir()
        vid=out/"test.mp4"
        subprocess.run([ff,"-v","error","-f","lavfi","-i","color=blue:s=90x160:r=24","-t","1","-c:v","libx264","-pix_fmt","yuv420p","-threads","1",str(vid)],check=True)
        sha=final.file_sha256(vid)
        lib.write_json(self.root/"APPROVED-FINAL.json",{"status":"approved_for_release","output":"output/test.mp4","sha256":sha,"version":"test","accepted_at":"2026-12-30","duration_seconds":1.0})
        desc=self.root/"description.txt";desc.write_text("Synthetic test",encoding="utf-8")
        args=argparse.Namespace(project=str(self.root),mode="shorts",thumb_at=0,fit=None,title="test",description_file=str(desc),tags=[],cover=None)
        info=w.pack_youtube(args)
        self.assertEqual(info["status"],"prepared_not_published")
        self.assertEqual(final.file_sha256(vid),sha)
        self.assertEqual(info["cover_status"],"candidate_frame_requires_review")
        with self.assertRaisesRegex(ValueError,"already exists"):w.pack_youtube(args)
        self.assertEqual(w.snapshot(self.root)["release"]["packages"][0]["status"],"prepared_not_published")
        package=self.root/info["dir"]/info["files"]["cover"]
        package.write_bytes(b"invalid")
        self.assertEqual(w.snapshot(self.root)["release"]["packages"][0]["status"],"stale_or_incomplete")
    def test_synthetic_long_custom_cover(self):
        ff=lib.load_config().get("ffmpeg")
        if not ff or not Path(ff).is_file() or not shutil.which("ffprobe"):self.skipTest("ffmpeg/ffprobe missing")
        out=self.root/"output";out.mkdir()
        vid=out/"test.mp4"
        subprocess.run([ff,"-v","error","-f","lavfi","-i","color=blue:s=90x160:r=24","-t","0.5","-c:v","libx264","-pix_fmt","yuv420p","-threads","1",str(vid)],check=True)
        sha=final.file_sha256(vid)
        lib.write_json(self.root/"APPROVED-FINAL.json",{"status":"approved_for_release","output":"output/test.mp4","sha256":sha,"version":"test","accepted_at":"2026-12-30","duration_seconds":0.5})
        desc=self.root/"description.txt";desc.write_text("Synthetic test",encoding="utf-8")
        cover=self.root/"selected.jpg"
        subprocess.run([ff,"-v","error","-f","lavfi","-i","color=red:s=1280x720","-frames:v","1","-threads","1",str(cover)],check=True)
        args=argparse.Namespace(project=str(self.root),mode="long",thumb_at=0,fit="blur",title="test",description_file=str(desc),tags=[],cover=str(cover))
        info=w.pack_youtube(args)
        self.assertEqual(info["status"],"prepared_not_published")
        self.assertEqual(info["cover_status"],"selected_jpeg_format_verified")
        self.assertEqual(final.file_sha256(vid),sha)
        self.assertEqual((self.root/info["dir"]/info["files"]["cover"]).read_bytes(),cover.read_bytes())
if __name__=="__main__":unittest.main(verbosity=2)
