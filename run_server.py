"""Production server (Waitress). Start with:  python run_server.py

Listens on all network cards so other computers in the hospital can connect:
  http://<this-server's-IP>:8000
Set HMS_HOST / HMS_PORT / HMS_THREADS in .env to change. For HTTPS, put Caddy in front (docs/INSTALL.md).
"""
import os

from waitress import serve

from hms import create_app
from hms.config import load_env_file

load_env_file()
from hms import multi  # noqa: E402

# Several hospitals (platform switched on with `python manage.py platform-init`): one separate database each.
app = multi.Dispatcher() if multi.enabled() else create_app()

if __name__ == "__main__":
    host = os.environ.get("HMS_HOST", "0.0.0.0")
    port = int(os.environ.get("HMS_PORT", "8000"))
    threads = int(os.environ.get("HMS_THREADS", "16"))
    print(f"Hospital Management System running on http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}  (Ctrl+C to stop)")
    if multi.enabled():
        print("Multi-hospital platform: console at /platform, each hospital at /h/<code>/ or its own address.")
    extra = {}
    if os.environ.get("HMS_TRUSTED_PROXY"):  # only when HTTPS (Caddy) is in front
        extra = {"trusted_proxy": os.environ["HMS_TRUSTED_PROXY"], "trusted_proxy_headers": {"x-forwarded-for", "x-forwarded-proto"}}
    serve(app, host=host, port=port, threads=threads, **extra)
