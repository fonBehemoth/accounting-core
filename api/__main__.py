"""Запуск сервера: python -m api [--host 0.0.0.0 --cert server.crt --key server.key] [--port 8000] [--dev]"""
import argparse

import uvicorn

from .app import create_app

LOCAL = ("127.0.0.1", "localhost")

parser = argparse.ArgumentParser(description="Сервер системы учёта")
parser.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 — доступ с других компьютеров сети (только с --cert и --key); "
                         "по умолчанию — только этот компьютер")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--cert", help="файл сертификата для HTTPS (например, из python -m tools.make_cert)")
parser.add_argument("--key", help="файл закрытого ключа сертификата")
parser.add_argument("--dev", action="store_true",
                    help="режим разработки: вход без пароля под администратором (только на этом компьютере)")
args = parser.parse_args()
if bool(args.cert) != bool(args.key):
    parser.error("для HTTPS нужны оба файла: --cert и --key")
if args.dev and args.host not in LOCAL:
    parser.error("режим разработки (--dev) открывает программу без пароля и допускается только "
                 "с --host 127.0.0.1: так в программу не войти с других компьютеров сети")
if args.host not in LOCAL and not args.cert:
    # Андрей 10.12.2026: HTTPS внутри сети клиента нужен — без него пароль идёт по сети открытым.
    parser.error("для доступа с других компьютеров сети нужен HTTPS: укажите --cert и --key "
                 "(создать сертификат: python -m tools.make_cert)")
if args.dev:
    print("ВНИМАНИЕ: режим разработки — вход без пароля под администратором.")
uvicorn.run(create_app(dev_autologin=args.dev), host=args.host, port=args.port,
            ssl_certfile=args.cert, ssl_keyfile=args.key)
