import locale


def main():
    """Централизованная настройка окружения"""

    locale.setlocale(locale.LC_TIME, 'ru_RU.UTF-8')  # Для работы datetime с русскими названиями месяцев
