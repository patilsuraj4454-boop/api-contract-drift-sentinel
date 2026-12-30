"""Web server: dashboard + JSON API for OpenAPI contract drift checks."""
import json, os, logging
logging.basicConfig(level=logging.INFO,format="%(message)s")
log=logging.getLogger(__name__)
MAX_BODY=int(os.environ.get("MAX_BODY_BYTES","1048576"))
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def run(handler, port=None):
    port=int(port or os.environ.get("PORT","8000")); host=os.environ.get("HOST","0.0.0.0")
    print(json.dumps({"event":"startup","host":host,"port":port}),flush=True)
    ThreadingHTTPServer((host,port),handler).serve_forever()
class Base(BaseHTTPRequestHandler):
    def log_message(self,fmt,*a): log.info(json.dumps({"event":"request","method":self.command,"path":self.path}))
    def send_json(self,obj,code=200):
        b=json.dumps(obj,default=str).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def body(self):
        n=int(self.headers.get("Content-Length") or 0)
        if n<0 or n>MAX_BODY: raise ValueError("request body too large")
        raw=self.rfile.read(n) if n else b"{}"
        data=json.loads(raw or b"{}")
        if not isinstance(data,dict): raise ValueError("JSON object required")
        return data
    def dashboard(self):
        p=ROOT/"dashboard.html"; b=p.read_bytes(); self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)

from contract_drift import compare, gen_tests, ml_analyse
def spec(v):
    if isinstance(v,str): return json.loads(v)
    if isinstance(v,dict): return v
    raise ValueError("spec must be a JSON object or JSON string")
class Handler(Base):
    def do_GET(self):
        if self.path in ("/","/dashboard.html"): return self.dashboard()
        if self.path in ("/health","/api/health"): return self.send_json({"status":"ok","service":"api-contract-drift-sentinel"})
        if self.path=="/api/sample":
            return self.send_json({"old":json.loads((ROOT/"samples/old.json").read_text()),"new":json.loads((ROOT/"samples/new.json").read_text())})
        return self.send_json({"error":"not found"},404)
    def do_POST(self):
        try:
            data=self.body()
            if self.path=="/api/compare":
                old=spec(data.get("old",data.get("old_spec"))); new=spec(data.get("new",data.get("new_spec")))
                result=compare(old,new); result["ml"]=ml_analyse(old,new,result)
                return self.send_json(result)
            if self.path=="/api/ml/risk":
                old=spec(data.get("old",data.get("old_spec"))); new=spec(data.get("new",data.get("new_spec")))
                return self.send_json(ml_analyse(old,new,compare(old,new)))
            if self.path=="/api/tests":
                return self.send_json({"tests":gen_tests(spec(data.get("spec",data.get("new"))))})
            return self.send_json({"error":"not found"},404)
        except (ValueError,KeyError,TypeError) as e: return self.send_json({"error":str(e)},400)
        except Exception: log.exception(json.dumps({"event":"error","path":self.path})); return self.send_json({"error":"internal error"},500)
if __name__=="__main__": run(Handler)
