import glob
import json
import os
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXAMS_DIR = os.path.join(BASE_DIR, "exams")

def normalize_output(s: str) -> str:
    lines = [line.rstrip() for line in s.replace("\r\n", "\n").split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)

def compile_code(code: str, lang: str, workdir: str):
    is_cpp = lang.lower().startswith("c++") or lang.lower() == "cpp"
    src = os.path.join(workdir, "sol.cpp" if is_cpp else "sol.c")
    exe = os.path.join(workdir, "sol.exe" if os.name == "nt" else "sol")
    with open(src, "w", encoding="utf-8") as f:
        f.write(code)
    cmd = (
        ["g++", "-O2", "-std=c++17", src, "-o", exe]
        if is_cpp
        else ["gcc", "-O2", "-std=c11", src, "-lm", "-o", exe]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        return None, proc.stderr.strip() or "Compile Error"
    return exe, None

def grade_problem(exam_id: str, problem_id: str, code: str, lang: str = "c", max_score: float = 2.0, time_limit: float = 1.0):
    p_dir = os.path.join(EXAMS_DIR, exam_id, problem_id)
    inp_files = sorted(glob.glob(os.path.join(p_dir, "*.inp")))
    if not inp_files:
        return {
            "exam": exam_id, "problem": problem_id, "score": 0.0, "max_score": max_score,
            "passed": 0, "total": 0, "status": "NO_TESTS", "status_label": "NO_TESTS", "details": []
        }

    with tempfile.TemporaryDirectory() as tmp:
        exe, ce = compile_code(code, lang, tmp)
        if ce is not None:
            return {
                "exam": exam_id, "problem": problem_id, "score": 0.0, "max_score": max_score,
                "passed": 0, "total": len(inp_files), "status": "CE", "status_label": "CE",
                "compile_error": ce, "details": []
            }

        passed = 0
        has_wa = has_tle = has_re = False
        details = []

        for inp_path in inp_files:
            out_path = inp_path[:-4] + ".out"
            with open(inp_path, "r", encoding="utf-8") as f:
                inp_data = f.read()
            expected = open(out_path, "r", encoding="utf-8").read() if os.path.exists(out_path) else ""

            t0 = time.perf_counter()
            try:
                res = subprocess.run([exe], input=inp_data, text=True, capture_output=True, timeout=time_limit)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                if res.returncode != 0:
                    verdict = "RE"; has_re = True
                elif normalize_output(res.stdout) == normalize_output(expected):
                    verdict = "AC"; passed += 1
                else:
                    verdict = "WA"; has_wa = True
            except subprocess.TimeoutExpired:
                elapsed_ms = int(time_limit * 1000)
                verdict = "TLE"; has_tle = True

            details.append({"test": os.path.basename(inp_path), "verdict": verdict, "time_ms": elapsed_ms})

        score = round(max_score * passed / len(inp_files), 2)
        if passed == len(inp_files):
            status, status_label = "AC", f"AC ({passed}/{len(inp_files)})"
        elif has_wa:
            status, status_label = "WA", f"WA ({passed}/{len(inp_files)})"
        elif has_tle:
            status, status_label = "TLE", f"TLE ({passed}/{len(inp_files)})"
        else:
            status, status_label = "RE", f"RE ({passed}/{len(inp_files)})"

        return {
            "exam": exam_id, "problem": problem_id, "score": score, "max_score": max_score,
            "passed": passed, "total": len(inp_files), "status": status, "status_label": status_label, "details": details
        }

class JudgeHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS, GET")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def do_GET(self):
        if self.path in ("/", "/health"):
            self._send_json(200, {"status": "ok", "engine": "local_judge_v6"})
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/grade":
            self._send_json(404, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            data = json.loads(raw)
        except Exception:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        exam_id = data.get("exam", "exam_01")
        if "submissions" in data and isinstance(data["submissions"], list):
            results = []
            total_score = max_total = 0.0
            for item in data["submissions"]:
                res = grade_problem(exam_id, item.get("problem", "b1"), item.get("code", ""), item.get("lang", "c"), float(item.get("max_score", 2.0)))
                results.append(res)
                total_score += res["score"]
                max_total += float(item.get("max_score", 2.0))
            self._send_json(200, {"exam": exam_id, "total_score": round(total_score, 2), "max_score": round(max_total, 2), "results": results})
        else:
            res = grade_problem(exam_id, data.get("problem", "b1"), data.get("code", ""), data.get("lang", "c"), float(data.get("max_score", 2.0)))
            self._send_json(200, res)

    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    host = "0.0.0.0"
    port = int(os.environ.get("PORT", "8765"))
    print(f"Judge running at http://{host}:{port}")
    server = ThreadingHTTPServer((host, port), JudgeHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")