import socket
import threading
import time
import urllib.request
import webview
from app import app

HOST = "127.0.0.1"


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def start_flask(port: int) -> None:
    app.run(host=HOST, port=port, debug=False, use_reloader=False)


def wait_for_server(url: str, timeout_sec: float = 10.0) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0):
                return
        except Exception:
            time.sleep(0.15)


def main() -> None:
    port = find_free_port()
    url = f"http://{HOST}:{port}"

    server_thread = threading.Thread(target=start_flask, args=(port,), daemon=True)
    server_thread.start()
    wait_for_server(url)

    webview.create_window(
        title="Neighbourly — Cooperative Gig Services",
        url=url,
        width=1240,
        height=820,
        min_size=(900, 600),
    )
    webview.start()


if __name__ == "__main__":
    main()