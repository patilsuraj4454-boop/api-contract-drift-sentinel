import json,threading,unittest,urllib.request
from http.server import ThreadingHTTPServer
import app
class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv=ThreadingHTTPServer(("127.0.0.1",0),app.Handler); cls.port=cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()
    def get(self,p): return urllib.request.urlopen(f"http://127.0.0.1:{self.port}{p}").read().decode()
    def post(self,p,obj):
        req=urllib.request.Request(f"http://127.0.0.1:{self.port}{p}",data=json.dumps(obj).encode(),headers={"Content-Type":"application/json"})
        return json.loads(urllib.request.urlopen(req).read())
    def test_health_dashboard(self):
        self.assertEqual(json.loads(self.get("/api/health"))["status"],"ok"); self.assertIn("<html",self.get("/").lower())
    def test_compare_real_specs(self):
        sample=json.loads(self.get("/api/sample")); r=self.post("/api/compare",sample)
        self.assertEqual(r["summary"]["breaking"],3)
        r2=self.post("/api/compare",{"old":json.dumps(sample["old"]),"new":sample["old"]})
        self.assertEqual(r2["summary"]["total"],0)
    def test_gen_tests(self):
        sample=json.loads(self.get("/api/sample")); self.assertIn("unittest",self.post("/api/tests",{"spec":sample["new"]})["tests"])
if __name__=="__main__": unittest.main()
