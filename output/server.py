"""Serve the latest snapshot. Refresh daily while running and catch up on wake."""
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import os,sys,threading,time,subprocess
os.chdir(Path(__file__).resolve().parent)
def update():
    while True:
        age=time.time()-Path('index.html').stat().st_mtime
        if age>=86400:
            try:
                subprocess.run([sys.executable,'refresh.py'],timeout=360,check=True)
            except subprocess.SubprocessError as e:
                print('Keeping previous snapshot',e,flush=True)
        time.sleep(900)
if __name__=='__main__':
    server=ThreadingHTTPServer(('0.0.0.0',3000),SimpleHTTPRequestHandler)
    threading.Thread(target=update,daemon=True).start()
    server.serve_forever()
