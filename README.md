# ЭкоНива · детекция охоты у КРС

Командный учебный проект. По измерениям активности и жвачки детектор рассчитывает индивидуальную норму, выявляет признаки охоты и формирует окно осеменения. Локальный стенд связывает Mosquitto, потоковый детектор, PostgreSQL и FastAPI.

## Запуск

В корне репозитория создайте `.env` по шаблону и задайте пароли `MQTT_SENSOR_PASSWORD`, `MQTT_DETECTOR_PASSWORD` и нужных ролей `API_*_PASSWORD`.

```bash
cp -n .env.example .env
docker compose up -d --build --wait
```

Compose запускает брокер, PostgreSQL, применяет SQL и поднимает API. Swagger UI доступен по адресу `http://127.0.0.1:8000/docs`. Если порт занят, задайте нужный `MQTT_PORT`, `POSTGRES_PORT` или `API_PORT` в `.env`.

Чтобы запустить симулятор и детектор, установите зависимости Python 3.9+:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m ekoniva mqtt-demo
```

В демо C-001 выдаёт один алерт в **10:00 UTC** с окном **12:00–20:00**. Измерения и алерт сохраняются в PostgreSQL, выгрузка последнего запуска — в `runs/`. Для запуска алгоритма на синтетических данных без брокера есть `python3 -m ekoniva local`.

## Проверка

```bash
python -m unittest discover -s tests -v
RUN_DB_TESTS=1 RUN_MQTT_TESTS=1 python -m unittest discover -s tests -v
```

Вторая команда использует запущенные Mosquitto и PostgreSQL. Чтобы остановить стенд с сохранением тома базы, выполните `docker compose down`.

[Документация проекта](docs/README.md)
