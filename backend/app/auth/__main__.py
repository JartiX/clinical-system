"""Создание первого администратора из защищённой консоли."""

import argparse
import getpass
import warnings

from fastapi import HTTPException

from ..db import SessionLocal
from .accounts import bootstrap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("login", help="Логин администратора")
    args = parser.parse_args()
    warnings.simplefilter("error", getpass.GetPassWarning)
    try:
        password = getpass.getpass("Пароль (12–256 символов): ")
        if password != getpass.getpass("Повторите пароль: "):
            raise SystemExit("Пароли не совпадают")
        with SessionLocal.begin() as db:
            bootstrap(db, args.login, password)
    except getpass.GetPassWarning:
        raise SystemExit(
            "Для скрытого ввода пароля нужен интерактивный терминал"
        ) from None
    except HTTPException as exc:
        raise SystemExit(exc.detail) from None
    print("Администратор создан")


if __name__ == "__main__":
    main()
