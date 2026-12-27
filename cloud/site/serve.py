"""Serve the built sharing site on this computer only, with its real page rules.

python3 cloud/site/serve.py --port 8790
"""

import argparse
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

OUT = Path(__file__).resolve().parent / "dist"


class Site(SimpleHTTPRequestHandler):
    def translate_path(self, path: str) -> str:
        found = Path(super().translate_path(path))
        page = found.with_name(found.name + ".html")
        return str(page if not found.exists() and page.exists() else found)

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self) -> None:
        for name, value in self.server.rules:
            self.send_header(name, value)
        super().end_headers()

    def log_message(self, *args) -> None:
        pass


def serve(folder: Path = OUT, port: int = 8790) -> ThreadingHTTPServer:
    rules = json.loads((folder / "vercel.json").read_text())["headers"][0]["headers"]
    server = ThreadingHTTPServer(
        ("127.0.0.1", port), partial(Site, directory=str(folder))
    )
    server.rules = [(rule["key"], rule["value"]) for rule in rules]
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the built sharing site locally")
    parser.add_argument("--folder", type=Path, default=OUT)
    parser.add_argument("--port", type=int, default=8790)
    options = parser.parse_args()
    if not (options.folder / "vercel.json").exists():
        parser.error("Run build.py first")
    site = serve(options.folder, options.port)
    print(f"http://127.0.0.1:{site.server_port}")
    try:
        site.serve_forever()
    except KeyboardInterrupt:
        pass
