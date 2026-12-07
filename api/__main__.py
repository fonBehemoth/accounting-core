"""Запуск сервера: python -m api [--host 0.0.0.0] [--port 8000]"""
import argparse

import uvicorn

from .app import create_app

parser = argparse.ArgumentParser(description="Сервер системы учёта")
parser.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 — доступ с других компьютеров сети (по умолчанию только этот компьютер)")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()
uvicorn.run(create_app(), host=args.host, port=args.port)
