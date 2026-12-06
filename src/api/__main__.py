import argparse
import os

import uvicorn


def main():
    ap = argparse.ArgumentParser(description="What Made Me Sick — local web UI and API")
    ap.add_argument("--db", help="path to the .rl diary (default: mysick.rl)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    if a.db:
        os.environ["MYSICK_DB"] = a.db
    uvicorn.run("src.api.app:app", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
