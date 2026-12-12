from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(Path(__file__).parent))
    with ThreadingHTTPServer(("127.0.0.1", 8400), handler) as server:
        print("Open http://127.0.0.1:8400/")
        server.serve_forever()


if __name__ == "__main__":
    main()
