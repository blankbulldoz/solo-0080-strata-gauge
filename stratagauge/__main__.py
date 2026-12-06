import argparse

from .web.server import make_server


def main():
    parser = argparse.ArgumentParser(description='运行层尺稀疏块卷工作台。')
    parser.add_argument('--port', type=int, default=8765, help='回环 HTTP 端口')
    parser.add_argument('--db', default='state/stratagauge.sqlite3', help='卷仓路径')
    args = parser.parse_args()
    with make_server(args.port, args.db) as server:
        print(f'层尺工作台：http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
