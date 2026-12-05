"""Start the app:  python -m ifitroutes [--port 8765] [--no-browser]"""
import argparse

from .server import serve


def main():
    ap = argparse.ArgumentParser(prog="ifitroutes", description="Race courses for an iFIT treadmill.")
    ap.add_argument("port_pos", nargs="?", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--port", type=int, default=8765, help="port to listen on (default 8765)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the app in a browser")
    a = ap.parse_args()
    # a bare port number is the old form and never opened a browser
    serve(a.port_pos or a.port, open_browser=not a.no_browser and a.port_pos is None)


if __name__ == "__main__":
    main()
