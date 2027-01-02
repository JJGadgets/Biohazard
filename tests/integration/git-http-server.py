#!/usr/bin/env python3
"""Serve one bare git repo over loopback HTTP for the Flux reconcile test.

Adapted from k8s-ir tests/cluster-template/gitops.py (the Sources.git handler):
the flux CLI only accepts ssh/http/https source URLs, so the seeded repo is
served with git http-backend over http:// on 127.0.0.1 only. Prints the bound
port as the first stdout line, then serves until killed.
"""

import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class GitHandler(BaseHTTPRequestHandler):
    """Answer git smart-HTTP requests for /repo.git only."""

    def log_message(self, *args):  # keep the test output clean
        pass

    def git(self):  # run git http-backend with CGI variables
        path, _, query = self.path.partition("?")  # split path and query
        if path not in ("/repo.git/info/refs", "/repo.git/git-upload-pack"):  # only these two
            return self.send_error(404)  # anything else is a failure
        length = self.headers.get("Content-Length", "0")  # body size or zero
        env = dict(os.environ, GIT_PROJECT_ROOT=str(self.server.root), GIT_HTTP_EXPORT_ALL="1",
                   PATH_INFO=path, QUERY_STRING=query, REQUEST_METHOD=self.command,
                   CONTENT_TYPE=self.headers.get("Content-Type", ""), CONTENT_LENGTH=length)
        data = subprocess.check_output(["git", "http-backend"], env=env, input=self.rfile.read(int(length)))
        head, body = data.split(b"\r\n\r\n", 1)  # CGI headers and body
        self.send_response(200)  # always OK once http-backend answered
        self.send_header("Content-Type", next(s.split(": ", 1)[1] for s in head.decode().splitlines() if s.startswith("Content-Type:")))
        self.end_headers()
        self.wfile.write(body)  # stream the git response

    def do_POST(self):  # git-upload-pack pushes refs here
        self.git()

    def do_GET(self):  # info/refs and clone negotiation
        if self.path.startswith("/repo.git/"):  # only the seeded repo
            return self.git()
        return self.send_error(404)  # anything else is a failure

    do_HEAD = do_GET  # clients may probe with HEAD


def main():  # bind loopback, publish the port, serve
    root = os.path.abspath(sys.argv[1])  # directory that contains repo.git
    server = ThreadingHTTPServer(("127.0.0.1", 0), GitHandler)  # loopback only, free port
    server.root = root  # http-backend sees this path
    print(server.server_address[1], flush=True)  # first stdout line is the bound port
    server.serve_forever()  # serve until the test stops us


if __name__ == "__main__":  # standard entrypoint
    main()
