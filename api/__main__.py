"""Запуск сервера: python -m api [--host 0.0.0.0] [--port 8000] [--dev]"""
import argparse

import uvicorn

from .app import create_app

parser = argparse.ArgumentParser(description="Сервер системы учёта")
parser.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 — доступ с других компьютеров сети (по умолчанию только этот компьютер)")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--dev", action="store_true",
                    help="режим разработки: вход без пароля под администратором (только на этом компьютере)")
args = parser.parse_args()
if args.dev and args.host not in ("127.0.0.1", "localhost"):
    parser.error("режим разработки (--dev) открывает программу без пароля и допускается только "
                 "с --host 127.0.0.1: так в программу не войти с других компьютеров сети")
if args.dev:
    print("ВНИМАНИЕ: режим разработки — вход без пароля под администратором.")
uvicorn.run(create_app(dev_autologin=args.dev), host=args.host, port=args.port)
