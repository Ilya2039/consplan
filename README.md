Агент по консалтинговому плану — REST API

Что умеет
- Отвечает на вопросы по консалт‑плану: короткое QA и «консультация» с продуктовыми рекомендациями.
- Обрабатывает продуктовые вопросы (curator/describe/group) по Excel‑каталогу.
- Отвечает на вопросы по финвитрине (CSV) через автогенерацию и выполнение pandas‑кода.
- Маршрутизация — ТОЛЬКО промптами (без хардкода). Для «пустых» ответов — фоллбеки.
- Логи: терминал + logs/logs.txt (промпты/решения/финальные ответы/код).

Точки входа
- FastAPI, одна ручка: POST /ask
- Возвращает: { answer, topic, plan_type?, selected_product?, excluded_products? }

Установка и запуск
1) Python 3.10+; установить зависимости:
   - pip install -r requirements.txt
2) Запуск со старым GigaChat (токен API):
   - export GIGACHAT_AUTH="YOUR_TOKEN"
   - uvicorn rest_main:app --host 0.0.0.0 --port 8000
3) Запуск с новым «durable» GigaChat (IFT):
   - export NEW_GIGA=1
   - export GIGACHAT_HOST="gigachat.devices.sberbank.ru"
   - export GIGACHAT_PORT="443"
   - # опционально: export GIGACHAT_ENDPOINT="/api/v1"
   - uvicorn rest_main:app --host 0.0.0.0 --port 8000

Где какой GigaChat
- Старый режим (без NEW_GIGA): langchain_gigachat.GigaChat + ваш тестовый/корп. токен (переменная GIGACHAT_AUTH).
- Новый режим (NEW_GIGA=1): core/new_giga/* — «durable» клиент через внутренний шлюз (IFT). Хост/порт/эндпоинт берутся из переменных окружения. Контекст инициализируется на старте FastAPI.

Структура проекта (главные файлы)
- rest_main.py — REST API: /ask, оркестрация веток, печать темы/подтипа/решений по продуктам, учёт chat_history и excluded_products, ранний кейс «принятие плана» → 6 вопросов.
- core/settings.py — конфиг‑лоадер из .env и config/config.yaml; экспорт settings (пути к данным/логам, модель, температура).
- core/llm.py — синглтон клиента GigaChat; тумблер NEW_GIGA.
- core/new_giga/config.py, context.py, gigachat_durable.py — «durable» GigaChat (ретраи/лимиты/семафоры).
- prompts/all_prompts.py — лоадер YAML; все промпты в config/prompts.yaml.
- tools/plan_consult.py — «план»: QA (CONSULT_PLAN_PROMPT) и консультация с продуктовой врезкой (top‑5 → include → pick → CONSULTATION_PROMPT).
- tools/client_data.py — «финвитрина»: генерация/рефайн кода pandas и выполнение.
- tools/file_loader.py — чтение JSON/DOCX/PDF → текст.
- utils/intent_classifier.py — классификация: intent (plan/product/finance/modify) и подтип плана (ordinary/generalized).
- utils/product_catalog.py — резолв колонок Excel, fuzzy‑поиск названий.
- utils/logger.py — лог в logs/logs.txt (user/bot + контексты), JSON‑трассинг.
- utils/text_cleaner.py — чистка markdown‑мусора из ответов.

Описание каждого файла (по порядку)
- rest_main.py
  - FastAPI-приложение и ручка POST /ask.
  - Чтение плана из original_path (JSON/DOCX/PDF) → сбор контекста (история, исключения продуктов).
  - Классификация intent и подтипа плана (prompts из YAML, без хардкода).
  - Ветки: plan (QA/consultation), product (curator/describe/group), finance (генерация/выполнение кода).
  - Ранний кейс: при пустом вопросе и новом плане — генерация 6 уточняющих вопросов.
- core/settings.py
  - Объединение .env и config/config.yaml с приоритетом ENV. Экспорт объекта settings.
- core/llm.py
  - Синглтон клиента GigaChat: NEW_GIGA=1 → durable‑режим; иначе стандартный клиент по токену.
- core/new_giga/config.py
  - Pydantic‑настройки durable‑клиента (хост/порт/эндпоинт/SSL/лимиты).
- core/new_giga/context.py
  - Контекст приложения: создание одного durable‑клиента, семафоры/лимитеры, lifecycle FastAPI.
- core/new_giga/gigachat_durable.py
  - RetryGigaChat с ретраями/таймаутом и rate‑лимитом.
- prompts/all_prompts.py
  - Лоадер YAML, экспортирует ключи как переменные модуля.
- config/prompts.yaml
  - Все промпты: классификация, QA, консультация, топ‑5/включение/выбор продукта, финвитрина (кодоген), follow‑up, 6 вопросов по плану.
- config/config.yaml
  - Дефолтные пути/параметры (перекрываются ENV).
- tools/plan_consult.py
  - QA по плану (CONSULT_PLAN_PROMPT) и консультация с продуктовой врезкой (top‑5 → include → best → CONSULTATION_PROMPT).
- tools/client_data.py
  - Вопросы к CSV‑витрине: генерация/рефайн pandas‑кода, выполнение, возврат результата.
- tools/file_loader.py
  - Чтение JSON/DOCX/PDF → текст.
- utils/intent_classifier.py
  - Классификация intent и подтипа плана (только промпты).
- utils/product_catalog.py
  - Разрешение колонок Excel и fuzzy‑поиск названий/описаний.
- utils/logger.py
  - Логи в logs/logs.txt (user/bot + контексты) и тех. логи.
- utils/text_cleaner.py
  - Санитайз markdown‑мусора из ответов.

Данные (локальные файлы; в Git игнорируются)
- data/all_products.xlsx — каталог продуктов
  - колонки: «НАИМЕНОВАНИЕ ПРОДУКТА ДЛЯ КОНСАЛТ. ПЛАНА», «Описание продукта», (опц.) «КУРАТОР»
- data/fake_clients_dataset.csv — витрина клиента
  - обязательна колонка epk_id
- Переопределяется через ENV/конфиг: PRODUCTS_XLSX, DATASET_CSV

Оркестрация (как решается маршрут)
1) CLASSIFIER_PROMPT → intent ∈ {plan_question | product_question | finance_question | modify_plan}
2) Для plan_question: PLAN_CONSULTATION_TYPE_PROMPT → sub ∈ {ordinary | generalized}
3) План:
   - ordinary → CONSULT_PLAN_PROMPT (строгое QA, ≤50 слов, «Согласно плану…»)
   - generalized → pipeline продуктов: top‑5 названий → include yes/no → выбрать один → CONSULTATION_PROMPT (≤80 слов, деловой тон, KPI)
4) Продукты: извлекаем название + атрибут (curator/describe/group), читаем Excel и отвечаем
5) Финвитрина: генерируем/рефайним pandas‑код и выполняем
6) Ранний кейс: если пришёл план без истории и пустой вопрос → генерим 6 уточняющих вопросов к плану

Логи (терминал и logs/logs.txt)
- Терминал: тема/тип маршрута, «Продукт (include): yes|no», «Продукт выбран: …», «Final prompt product: …», предпросмотр финального промпта (без текста плана), промпты/код финвитрины.
- logs/logs.txt (ключевые контексты): user_question, products_top5/products_top5_raw/products_block5, decision/products_include, products_best, final/prompt_*, client_data/prompt, client_data/code_gen, client_data/code_refine, final_answer.

Примеры curl
- Принять план и получить 6 уточняющих вопросов:
```bash
curl -sS -X POST http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"","original_path":"ConsultingPlan.json"}'
```
- Короткий вопрос по плану:
```bash
curl -sS -X POST http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"Сколько этапов указано в плане?","original_path":"ConsultingPlan.json"}'
```
- Обобщённый вопрос (с продуктовой врезкой):
```bash
curl -sS -X POST http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"Как улучшить логистику без закупки техники?","original_path":"ConsultingPlan.json","excluded_products":["TRUCKER"]}'
```
- Продуктовый вопрос:
```bash
curl -sS -X POST http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"Кто куратор продукта «Оборотный кредит»?"}'
```
- Финвитрина (требуется epk_id в JSON‑плане):
```bash
curl -sS -X POST http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"EBITDA LTM и динамика за год?","original_path":"ConsultingPlan.json"}'
```

Примечания
- logs/ и data/ игнорируются в Git (см. .gitignore). Положите свои файлы локально.
- Если удалили data — восстановите:
  - data/all_products.xlsx
  - data/fake_clients_dataset.csv

Разработка
- Промпты редактируются только в config/prompts.yaml.
- Переключение клиента GigaChat: через переменную NEW_GIGA (0 — стандартный токен; 1 — IFT/durable).
- Ошибки/трассы — в терминале и logs/py.log; диалог/контексты — в logs/logs.txt. 