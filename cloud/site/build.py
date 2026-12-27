"""Copy the sharing site and the shared viewing page into one folder.

python3 cloud/site/build.py --service https://PROJECT.supabase.co --key sb_publishable_...

The key must be the publishable one. It is visible to everyone who opens the site.
"""

import argparse
import base64
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1] / "web"
OUT = HERE / "dist"


def headers(service: str) -> dict[str, str]:
    """The rules a browser must apply to every page of the site."""
    return {
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            f"img-src 'self'; connect-src {service}; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'"
        ),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Cache-Control": "no-cache",
    }


def check(service: str, key: str) -> None:
    parts = urlsplit(service)
    local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
    if not re.fullmatch(r"https?://[a-z0-9.:-]+", service) or not (
        parts.scheme == "https" or local
    ):
        raise ValueError("The service must be an https address without a path")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
        raise ValueError("The key has unexpected characters")
    if key.startswith("sb_publishable_"):
        return
    # Older keys are signed tokens that say which role they carry.
    try:
        body = key.split(".")[1]
        role = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["role"]
    except (IndexError, KeyError, TypeError, ValueError):
        role = None
    if role != "anon":
        raise ValueError("Use the publishable key. Any other key must stay private")


def build(service: str, key: str, out: Path = OUT) -> Path:
    check(service, key)
    marker = out / "config.js"
    if out.exists():
        if any(out.iterdir()) and not marker.exists():
            raise ValueError(f"{out} has other files in it")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for source in (
        HERE / "index.html",
        HERE / "link.html",
        HERE / "cloud.js",
        WEB / "view" / "view.js",
        WEB / "view" / "view.css",
        WEB / "guide.js",
    ):
        shutil.copyfile(source, out / source.name)
    shutil.copytree(WEB / "guide", out / "guide")
    config = json.dumps({"service": service, "key": key})
    marker.write_text(f"window.yardChorus = {config};\n")
    (out / "vercel.json").write_text(
        json.dumps(
            {
                "cleanUrls": True,
                "headers": [
                    {
                        "source": "/(.*)",
                        "headers": [
                            {"key": name, "value": value}
                            for name, value in headers(service).items()
                        ],
                    }
                ],
            },
            indent=2,
        )
        + "\n"
    )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the sharing site")
    parser.add_argument("--service", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--out", type=Path, default=OUT)
    options = parser.parse_args()
    try:
        print(build(options.service, options.key, options.out))
    except ValueError as error:
        parser.error(str(error))
