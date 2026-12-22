"""Command line: gdp build | tokens | ask | web | mcp | test-set"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

from . import config


def main():
    os.environ.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
    p = argparse.ArgumentParser(prog="gdp", description="Governed data platform")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="load the raw files, run every check and publish")
    b.add_argument("--raw", type=Path, help="folder of raw CSV files (default: data/raw, created if missing)")
    sub.add_parser("tokens", help="issue a new access token to each sample user")
    a = sub.add_parser("ask", help="ask a question as one of the sample users")
    a.add_argument("question")
    a.add_argument("--user", default="ana")
    w = sub.add_parser("web", help="open the question page")
    w.add_argument("--port", type=int, default=8501)
    m = sub.add_parser("mcp", help="run the MCP server")
    m.add_argument("--stdio", action="store_true", help="talk over stdin and stdout, as the user in GDP_TOKEN")
    m.add_argument("--port", type=int, default=8765)
    t = sub.add_parser("test-set", help="score the 60 questions")
    t.add_argument("--verbose", action="store_true")
    args = p.parse_args()

    if args.cmd == "build":
        from .errors import BuildFailed
        from .publish import build
        raw = args.raw or config.RAW
        if args.raw is None and not raw.exists():
            from .generate import generate
            print("Creating sample retail data")
            generate(raw)
        try:
            release, changed = build(raw)
        except BuildFailed as e:
            sys.exit(f"Not published. The previous release keeps serving.\n{e}")
        print(f"Published release {release}" if changed else f"Nothing changed. Release {release} is current")
    elif args.cmd == "tokens":
        from . import identity
        from .policy import Policy
        policy = Policy()
        print("These replace any earlier tokens and are shown only once.")
        for name, token in identity.issue(policy).items():
            print(f"{name:6} {policy.users[name]['role']:17} {token}")
    elif args.cmd == "ask":
        from .ask import ask, show
        from .planner import default_planner
        from .service import QueryService
        s = QueryService()
        answer = ask(s, default_planner(), s.policy.user(args.user), args.question, "cli")
        print(answer.text)
        if r := answer.result:
            units = {d["name"]: d["unit"] for d in r.definitions}
            if len(r.rows) > 1:
                for row in r.rows:
                    print("  " + "  ".join(show(v, units[c]) if c in units else str(v) for c, v in zip(r.columns, row)))
            print("\n".join(f"- {n}" for n in r.notes + [f"{d['label']}: {d['description']}" for d in r.definitions]))
    elif args.cmd == "web":
        sys.exit(subprocess.call(
            [sys.executable, "-m", "streamlit", "run", str(Path(__file__).with_name("web.py")), "--server.address",
             "127.0.0.1", "--server.port", str(args.port), "--browser.gatherUsageStats", "false"],
            env={**os.environ, "PYTHONPATH": str(config.ROOT)}))
    elif args.cmd == "mcp":
        from .mcp_server import run
        run(args.stdio, args.port)
    elif args.cmd == "test-set":
        from .test_set import main as score
        sys.exit(score(args.verbose))


if __name__ == "__main__":
    main()
