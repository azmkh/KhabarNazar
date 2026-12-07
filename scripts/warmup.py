"""Wake the deployed backend and run one check of each kind, printing how long each takes.

    backend\\.venv\\Scripts\\python.exe scripts\\warmup.py
    backend\\.venv\\Scripts\\python.exe scripts\\warmup.py --email demo.user@example.com

Uses the demo user account (asks for its password; KN_DEMO_PASSWORD is read if set). The three
checks are saved in that account's history like any other check.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
from pathlib import Path

import httpx

DEFAULT_URL = "https://azmkh--khabarnazar-web.us-east.modal.run"
ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "backend" / "tests" / "fixtures" / "urdu_headline.png"
URDU = "حکومت نے اعلان کیا ہے کہ ملک بھر میں سات دن کے لیے انٹرنیٹ سروس بند کر دی جائے گی۔"
ROMAN = "Hukoomat ne elan kiya hai ke mulk bhar mein saat din ke liye internet service band kar di jayegi."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("KN_API_URL", DEFAULT_URL))
    parser.add_argument("--email", default=os.environ.get("KN_DEMO_EMAIL"))
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for the models (default 300)")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    client = httpx.Client(timeout=300)

    started = time.perf_counter()
    print(f"Waking {base} ...")
    while True:
        try:
            health = client.get(f"{base}/health").json()
            models = health.get("models", {})
            if models.get("ready"):
                break
            loading = {name: state for name, state in models.get("models", {}).items() if state != "loaded"}
            print(f"  {time.perf_counter() - started:5.0f} s  database={health.get('database', {}).get('status')}  still loading: {', '.join(loading) or '-'}")
        except httpx.HTTPError as error:
            print(f"  {time.perf_counter() - started:5.0f} s  not answering yet ({type(error).__name__})")
        if time.perf_counter() - started > args.wait:
            sys.exit("The models did not load in time; check the Modal logs.")
        time.sleep(5)
    print(f"All models loaded after {time.perf_counter() - started:.0f} s.")
    if health.get("status") != "healthy":
        sys.exit(f"Backend is {health.get('status')}: {health.get('message', '')}")

    email = args.email or input("Demo user email: ").strip()
    password = os.environ.get("KN_DEMO_PASSWORD") or getpass.getpass("Demo user password: ")
    login = client.post(f"{base}/api/v1/auth/login", json={"email": email, "password": password})
    if login.status_code != 200:
        sys.exit(f"Sign-in failed ({login.status_code}): {login.json().get('detail')}")
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def report(name: str, response: httpx.Response, seconds: float) -> None:
        body = response.json()
        outcome = body.get("final_label") if response.status_code == 201 else body.get("detail")
        print(f"  {name:<16} {seconds:5.1f} s  {response.status_code}  {outcome}")

    print("Checks:")
    for name, text in (("Urdu text", URDU), ("Roman Urdu text", ROMAN)):
        step = time.perf_counter()
        response = client.post(f"{base}/api/v1/submissions/text", json={"text": text}, headers=headers)
        report(name, response, time.perf_counter() - step)
    step = time.perf_counter()
    with IMAGE.open("rb") as handle:
        response = client.post(f"{base}/api/v1/submissions/image", files={"file": (IMAGE.name, handle, "image/png")}, headers=headers)
    report("Image", response, time.perf_counter() - step)
    print("Warm. Ready for the demo.")


if __name__ == "__main__":
    main()
