import argparse
import ctypes
import os
from pathlib import Path
import socket
from threading import Thread
import webbrowser

from alembic import command
from alembic.config import Config
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}"


class DesktopServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            Thread(target=webbrowser.open, args=(URL,), daemon=True).start()


def run(no_browser: bool) -> None:
    # Reserve the local port before touching the database so a second launch
    # cannot run migrations or start another set of monitoring workers.
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, PORT))
        except OSError as exc:
            raise RuntimeError(
                f"Printer Watcher could not open {URL}. Check if it is already running."
            ) from exc

        data_dir = Path(os.environ["LOCALAPPDATA"]).resolve() / "Printer Watcher"
        data_dir.mkdir(parents=True, exist_ok=True)
        os.chdir(data_dir)
        os.environ["DATA_DIR"] = str(data_dir)
        os.environ["DATABASE_URL"] = (
            f"sqlite:///{(data_dir / 'printer-watcher.db').as_posix()}"
        )

        from app.main import app

        migrations = Config()
        migrations.set_main_option(
            "script_location",
            str(Path(__file__).resolve().with_name("migrations")).replace("%", "%%"),
        )
        command.upgrade(migrations, "head")
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST])

        print(
            f"Printer Watcher is available at {URL}. Press Ctrl+C to stop.", flush=True
        )
        server_class = uvicorn.Server if no_browser else DesktopServer
        server = server_class(
            uvicorn.Config(
                app, host=HOST, port=PORT, proxy_headers=False, lifespan="on"
            )
        )
        server.run(sockets=[listener])
        if not server.started:
            raise RuntimeError(
                "Printer Watcher could not start. Check the console for details."
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Printer Watcher on this PC.")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the browser automatically.",
    )
    args = parser.parse_args()
    try:
        run(args.no_browser)
    except Exception as exc:
        if not args.no_browser:
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Printer Watcher", 0x10)
        raise
