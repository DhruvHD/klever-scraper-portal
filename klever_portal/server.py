"""
Klever Scraper Portal - local server

Setup (once):   pip install flask requests beautifulsoup4 scrapy
Start:          python server.py
Open:           http://127.0.0.1:5000

Put scan.py (Kafaratplus) and scan2.py (Tireex) in this same folder.
CSV results are saved in the "output" folder.
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from flask import Flask, jsonify, request, send_from_directory

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "output")
BAK = os.path.join(ROOT, "script_backups")
os.makedirs(OUT, exist_ok=True)
os.makedirs(BAK, exist_ok=True)

SCRIPTS = {"kafarat": "scan.py", "tireex": "scan2.py"}
app = Flask(__name__)
S = {"proc": None, "log": [], "script": None, "started": None, "ended": None, "code": None}


def guard():
    # Custom header forces a CORS preflight, so other websites cannot call these endpoints.
    if request.headers.get("X-Klever") != "1":
        return jsonify(error="Forbidden"), 403


def running():
    p = S["proc"]
    return p is not None and p.poll() is None


def pump(p):
    for line in p.stdout:
        S["log"].append(line.rstrip())
    p.wait()
    S["code"] = p.returncode
    S["ended"] = time.time()


def build_cmd(key, o):
    path = os.path.join(ROOT, SCRIPTS[key])
    if key == "kafarat":
        return [sys.executable, "-u", path]
    cmd = [sys.executable, "-m", "scrapy", "runspider", path]
    if o.get("lang") == "ar":
        cmd += ["-a", "lang=ar"]
    try:
        end = int(o.get("end") or 0)
    except ValueError:
        end = 0
    if end > 0:
        cmd += ["-a", f"end={end}"]
    cat = (o.get("category") or "").strip()
    if cat.startswith("https://tireex.com/"):
        cmd += ["-a", f"category={cat}"]
    if o.get("details") is False:
        cmd += ["-a", "details=0"]
    if o.get("resume"):
        cmd += ["-s", "JOBDIR=crawl_state"]
    return cmd


@app.get("/")
def index():
    return send_from_directory(ROOT, "index.html")


@app.get("/api/status")
def status():
    files = {}
    for k, name in SCRIPTS.items():
        p = os.path.join(ROOT, name)
        files[k] = {"name": name, "exists": os.path.exists(p),
                    "size": os.path.getsize(p) if os.path.exists(p) else 0,
                    "modified": os.path.getmtime(p) if os.path.exists(p) else 0}
    since = int(request.args.get("since", 0))
    return jsonify(running=running(), script=S["script"], code=S["code"],
                   started=S["started"], ended=S["ended"],
                   total=len(S["log"]), log=S["log"][since:], files=files)


@app.post("/api/run/<key>")
def run(key):
    bad = guard()
    if bad:
        return bad
    if key not in SCRIPTS:
        return jsonify(error="Unknown script"), 404
    if running():
        return jsonify(error="A scraper is already running"), 409
    if not os.path.exists(os.path.join(ROOT, SCRIPTS[key])):
        return jsonify(error=f"{SCRIPTS[key]} not found in the portal folder"), 404
    cmd = build_cmd(key, request.get_json(silent=True) or {})
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    S.update(log=["$ " + " ".join(cmd)], script=key, started=time.time(), ended=None, code=None)
    S["proc"] = subprocess.Popen(cmd, cwd=OUT, env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace")
    threading.Thread(target=pump, args=(S["proc"],), daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/stop")
def stop():
    bad = guard()
    if bad:
        return bad
    if running():
        S["proc"].terminate()
    return jsonify(ok=True)


@app.post("/api/upload/<key>")
def upload(key):
    bad = guard()
    if bad:
        return bad
    if key not in SCRIPTS:
        return jsonify(error="Unknown script"), 404
    if running():
        return jsonify(error="Stop the running scraper before updating files"), 409
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".py"):
        return jsonify(error="Please choose a .py file"), 400
    src = f.read().decode("utf-8-sig", errors="replace")
    try:
        compile(src, f.filename, "exec")
    except SyntaxError as e:
        return jsonify(error=f"Syntax error on line {e.lineno}: {e.msg}"), 400
    dest = os.path.join(ROOT, SCRIPTS[key])
    if os.path.exists(dest):
        shutil.copy2(dest, os.path.join(BAK, f"{SCRIPTS[key]}.{time.strftime('%Y%m%d_%H%M%S')}.bak"))
    with open(dest, "w", encoding="utf-8", newline="\n") as out:
        out.write(src)
    return jsonify(ok=True, name=SCRIPTS[key], size=len(src.encode()))


@app.get("/api/outputs")
def outputs():
    rows = []
    for n in os.listdir(OUT):
        if n.lower().endswith(".csv"):
            p = os.path.join(OUT, n)
            rows.append({"name": n, "size": os.path.getsize(p), "modified": os.path.getmtime(p)})
    rows.sort(key=lambda r: -r["modified"])
    return jsonify(rows)


@app.get("/api/csv/<path:name>")
def csv_file(name):
    if not re.fullmatch(r"[\w\-. ]+\.csv", name):
        return jsonify(error="Invalid name"), 400
    return send_from_directory(OUT, name, as_attachment=request.args.get("dl") == "1")


if __name__ == "__main__":
    print("Klever Scraper Portal -> http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, threaded=True)
