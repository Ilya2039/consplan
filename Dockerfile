# syntax=docker/dockerfile:1

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Опционально: компилятор для сборки некоторых колёс (обычно не нужен, но безопасно)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Сначала зависимости, затем код — для кэширования слоёв
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Копируем исходники
COPY . .

# Гарантируем наличие каталогов для логов/заметок
RUN mkdir -p logs changes

# Значения по умолчанию (секреты задаются через -e или в оркестраторе)
ENV LOG_DIR=logs

# Запуск бота
CMD ["python", "main.py"]


