"""``python3 -m stratagauge project …``：在没有卷仓时核验和复读投影产物。"""
import argparse
import json
import sys

from ..model.errors import GaugeError
from .reader import block_report, load_projection, summary


def build_parser():
    parser = argparse.ArgumentParser(
        prog='stratagauge project',
        description='离线核验层尺段投影产物，并按目标块长复读输出块。')
    sub = parser.add_subparsers(dest='command', required=True)

    verify = sub.add_parser('verify', help='核验产物摘要与内部一致性，输出计量摘要。')
    verify.add_argument('artifact', help='段投影 JSON 文件路径。')

    read = sub.add_parser('read', help='复读指定输出块（默认最后一块）。')
    read.add_argument('artifact', help='段投影 JSON 文件路径。')
    read.add_argument('--block', type=int, default=-1,
                      help='输出块号，从所选起点重新编号；负数表示倒数，默认 -1。')
    read.add_argument('--no-hex', action='store_true', help='不输出块完整十六进制。')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        envelope = load_projection(args.artifact)
        if args.command == 'verify':
            report = summary(envelope)
        else:
            report = block_report(envelope, args.block, include_hex=not args.no_hex)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except GaugeError as exc:
        print(json.dumps({'ok': False, 'error': str(exc), 'code': exc.code},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    except OSError as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
