import argparse
import json
import os
import socket
import sys
import threading

import uvicorn

from .desktop_api import create_app


def main():
    parser = argparse.ArgumentParser(description='FluxSort local desktop engine')
    parser.add_argument('--preview-origin', help='Explicit loopback origin for Flutter web development')
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    token = os.environ.get('FLUXSORT_TOKEN', '')
    if len(token) < 32:
        parser.error('FLUXSORT_TOKEN must be a random per-launch token of at least 32 characters.')
    app = create_app(token, config_dir=os.environ.get('FLUXSORT_CONFIG_DIR'),
                     preview_origin=args.preview_origin)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(('127.0.0.1', args.port))

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            if self.started:
                print(json.dumps({'port': listener.getsockname()[1], 'version': '3.0.0'}), flush=True)

    server = DesktopServer(uvicorn.Config(app, host='127.0.0.1', log_level='warning',
                                          access_log=False, ws='none'))

    def parent_lifetime():
        while sys.stdin.buffer.read(1):
            pass
        server.should_exit = True

    threading.Thread(target=parent_lifetime, daemon=True).start()
    try:
        server.run(sockets=[listener])
    finally:
        listener.close()


if __name__ == '__main__':
    main()
