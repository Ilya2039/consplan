Агент по консалт плану

Что умеет агент:
    1) Отвечать на вопросы по консалт-плану
    2) Редактировать консалт-план (DOCX/JSON)
    3) Доставать информацию по клиенту из витрины данных (CSV)
    4) Находить информацию о продуктах и их кураторах, сравнивать продукты

Проект реализован в виде Telegram-бота: вы отправляете консалт-план, дальше оркестрация определяет тематику вопроса и дергает нужный tool/агента.

Используется: GigaChat (по умолчанию модель GigaChat-2-Max; меняется в config/config.yaml).

Что находится в файлах:

bot.py — главный файл бота. Инициализация Telegram Bot API, FSM-состояния, загрузка файлов, приём сообщений, определение интентов и маршрутизация в нужных агентов. Логирует диалоги и загруженные файлы.

core/settings.py — загрузка конфигурации из .env и config/config.yaml, приоритет окружения, санитайз секретов, dataclass Settings (BOT_TOKEN, GIGACHAT_* и пути).

core/llm.py — единый синглтон-клиент GigaChat (get_llm/reset_llm), инициализация с параметрами из settings, базовая диагностика ошибок авторизации.

prompts/all_prompts.py — все системные промпты (CONSULT_PLAN_PROMPT, GENERAL_QUESTION_PROMPT, PATCH_PROMPT, _PROMPT, _REFINE_PROMPT, CLASSIFIER_PROMPT и др.).

handlers/consult_agent.py — агент по содержимому плана: ответы из текста плана (question_about_plan), правки DOCX/JSON (modify_plan_file/modify_json_file), формирование/валидация/применение PATCH к документу, логирование.

handlers/general_agent.py — общий консультант (answer_general_question) для вопросов вне плана/продуктов.

handlers/client_data_agent.py — агент по витрине клиента (CSV): читает датасет, подсказка типов колонок, генерирует и исполняет Python-код от LLM под задачу, нормализует вывод.

services/products_compare.py — продуктовые вопросы: извлечение названий, маппинг на Excel-витрину, ответы по куратору/группе/описанию, сравнение/обоснование выбора по тексту задачи в плане.

services/file_loader.py — загрузка/парсинг файлов: JSON → строка, DOCX → плоский текст, PDF → извлечение текста.

utils/intent_classifier.py — классификатор запросов (plan_question / modify_plan / product_question / general) + уточнение intent’а по компании (plan_info / external_info / none).

utils/text_cleaner.py — утилиты очистки текста (например, снятие лишних звёздочек/markdown).

utils/logger.py — лёгкий JSON-логгер (decorator @log_event), складывает события в logs/*.json (dialog.json, files.json и т.п.).

config/config.yaml — основной конфиг (модель/скоуп/таймаут GigaChat, пути к датасетам и схемам, директория логов). Можно переопределять через переменные окружения.

.env — секреты и быстрые настройки окружения (BOT_TOKEN, GIGACHAT_AUTH). Без кавычек, формат:
BOT_TOKEN=123:abcd
GIGACHAT_AUTH=base64-ключ-гигачата

config/schema_products.yaml — схема по продуктам для сервисов сравнения.

data/fake_clients_dataset.csv — тестовый датасет с синтетическими клиентскими данными (epk_id, субхолдинг, сегменты, выручка и т.д.) — для демонстрации, не прод.

data/all_products.xlsx — перечень продуктов с колонками: название, описание, куратор, группа — для сопоставления и ответов по продуктам.

logs/ — папка для JSON-логов работы бота/агентов.

(Зависимости) pyproject.toml или requirements.txt — список зависимостей проекта.