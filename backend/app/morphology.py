"""Общий словарь словоформ для локальной работы с русским текстом."""

from functools import lru_cache


@lru_cache(maxsize=1)
def analyzer():
    import pymorphy3

    return pymorphy3.MorphAnalyzer()
