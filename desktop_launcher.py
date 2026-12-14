from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def _user_data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Kete"
    elif sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local) / "Kete"
    else:
        base = Path.home() / ".local" / "share" / "kete"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _configure_environment(data_dir: Path) -> None:
    os.environ.setdefault("KETE_DATA_DIR", str(data_dir))
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{data_dir / 'kete.db'}")
    os.environ.setdefault("KETE_DISABLE_SCHEDULER", "1")
    # Ensure certifi CA bundle is used by requests / httpx / litellm in frozen apps.
    try:
        import certifi

        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
        os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
    except Exception:
        pass


def _kete_already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=1.2) as resp:
            return resp.status == 200
    except Exception:
        return False


def _pick_port(preferred: int = 4317) -> int:
    for port in (preferred, *range(4318, 4340)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_and_open(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status < 500:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)
    webbrowser.open(url)


def _open_folder(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _run_self_test(data_dir: Path) -> None:
    import tempfile
    from app.enrichment.crime import BUNDLED_CSV
    from app.paths import STATIC

    assert (STATIC / "index.html").is_file(), f"Missing static index.html at {STATIC}"
    assert BUNDLED_CSV.is_file(), f"Missing bundled crime CSV at {BUNDLED_CSV}"

    from app.main import app as _fastapi_app  # noqa: F401
    from browserforge.headers import HeaderGenerator
    from scrapling.fetchers import Fetcher  # noqa: F401
    from tableauhyperapi import Connection, HyperProcess, Telemetry

    headers = HeaderGenerator().generate()
    assert isinstance(headers, dict) and headers, "browserforge HeaderGenerator returned empty headers"

    hyper_bin = None
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "tableauhyperapi" / "bin" / "hyper"
        if candidate.is_dir():
            hyper_bin = str(candidate)

    with tempfile.TemporaryDirectory(dir=data_dir) as tmp:
        with HyperProcess(
            telemetry=Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
            hyper_path=hyper_bin,
            parameters={"log_dir": tmp},
        ) as hyper:
            with Connection(endpoint=hyper.endpoint) as conn:
                val = conn.execute_scalar_query("SELECT 1")
                assert val == 1, f"Unexpected Hyper query result: {val}"
    print("Kete self-test PASSED (FastAPI + static + crime CSV + Scrapling/browserforge + HyperProcess SQL).")


def main() -> None:
    data_dir = _user_data_dir()
    os.chdir(data_dir)
    _configure_environment(data_dir)

    if "--self-test" in sys.argv:
        _run_self_test(data_dir)
        return

    log_file = data_dir / "kete.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )

    preferred_port = int(os.environ.get("KETE_PORT", "4317"))
    if _kete_already_running(preferred_port):
        webbrowser.open(f"http://127.0.0.1:{preferred_port}")
        return

    port = _pick_port(preferred_port)
    url = f"http://127.0.0.1:{port}"

    import uvicorn
    from app.main import app as fastapi_app

    config = uvicorn.Config(
        fastapi_app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()
    if os.environ.get("KETE_NO_BROWSER") != "1":
        threading.Thread(target=_wait_and_open, args=(url,), daemon=True).start()

    if sys.platform == "darwin":
        try:
            import rumps

            class KeteMenuApp(rumps.App):
                def __init__(self) -> None:
                    super().__init__("Kete", quit_button=None)
                    self.menu = [
                        rumps.MenuItem("Open Kete", callback=self._open),
                        rumps.MenuItem("Open Data Folder", callback=self._open_data),
                        None,
                        rumps.MenuItem("Quit Kete", callback=self._quit),
                    ]

                def _open(self, _sender) -> None:
                    webbrowser.open(url)

                def _open_data(self, _sender) -> None:
                    _open_folder(data_dir)

                def _quit(self, _sender) -> None:
                    server.should_exit = True
                    rumps.quit_application()

            KeteMenuApp().run()
            return
        except Exception:
            logging.exception("Menu bar UI unavailable; falling back to headless wait.")

    if sys.platform == "win32":
        try:
            import pystray
            from PIL import Image, ImageDraw

            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle([4, 4, 60, 60], radius=14, fill=(13, 147, 115, 255))
            draw.line([(14, 30), (32, 15), (50, 30)], fill=(255, 255, 255, 255), width=5)
            draw.line([(19, 28), (19, 48), (45, 48), (45, 28)], fill=(255, 255, 255, 255), width=5)

            def _on_open(icon, _item):
                webbrowser.open(url)

            def _on_data(icon, _item):
                _open_folder(data_dir)

            def _on_quit(icon, _item):
                server.should_exit = True
                icon.stop()

            tray = pystray.Icon(
                "Kete",
                img,
                "Kete — NZ Rentals",
                menu=pystray.Menu(
                    pystray.MenuItem("Open Kete", _on_open, default=True),
                    pystray.MenuItem("Open Data Folder", _on_data),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Quit Kete", _on_quit),
                ),
            )
            tray.run()
            return
        except Exception:
            logging.exception("System tray UI unavailable; falling back to headless wait.")

    try:
        server_thread.join()
    except KeyboardInterrupt:
        server.should_exit = True


if __name__ == "__main__":
    main()
