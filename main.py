"""Телеграм-бот (Aiogram): оркестрация диалога.

Функции:
- Классификация интентов (plan/product/finance/modify) и маршрутизация;
- Ветка плана: QA из текста или консультация (продукты топ-3 → лучший, финвитрина);
- Ветка продуктов: атрибуты/сравнения по каталогу;
- Ветка финансов: кодогенерация/исполнение по CSV;
- Логирование, хранение FSM-состояния, загрузка/правки файлов.
"""

import asyncio
import logging
import os
import re
import hashlib
import json
from datetime import datetime
from uuid import uuid4
from typing import List

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, StateFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    FSInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)

from core.settings import settings
from tools.plan_consult import question_about_plan, modify_plan_file, modify_json_file, answer_consultation_question
from tools.client_data import answer_about_client_data
from tools.products import compare_products_in_plan
from prompts.all_prompts import EXTRACT_PRODUCTS_PROMPT, _ATTR_PROMPT, PLAN_CONSULTATION_TYPE_PROMPT, FOLLOWUP_QUESTION_PROMPT, CHANGES_EXTRACT_PROMPT, ANSWER_ONLY_CLASSIFIER_PROMPT
from tools.file_loader import load_text_from_file
from utils.intent_classifier import classify_question, classify_company_question_intent
from utils.logger import _append, log_gigachat_response, log_dialog_line
from utils.text_cleaner import remove_asterisks, strip_md_headers
from prompts.all_prompts import PLAN_ANALYSIS_QUESTIONS_PROMPT
from core.llm import get_llm
import csv

os.makedirs(settings.LOG_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.FileHandler(os.path.join(settings.LOG_DIR, "py.log"), encoding="utf-8")],
    force=True,
)

from aiogram.utils.token import validate_token

token = settings.BOT_TOKEN

if not token:
    raise RuntimeError("BOT_TOKEN пуст. Проверь .env")

validate_token(token)

bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))

dp = Dispatcher(storage=MemoryStorage())
llm = get_llm()

class Form(StatesGroup):
    conversation = State()
    choose_edit_base = State()

edit_base_kb = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(text="Исходный файл", callback_data="edit_original"),
            InlineKeyboardButton(text="Текущая версия", callback_data="edit_current"),
        ]
    ]
)

MAX_TG = 4060


def split_message(text: str, limit: int = MAX_TG) -> List[str]:
    """
    Разделяет длинные сообщения на части для отправки в Telegram.
    """
    if len(text) <= limit:
        return [text]

    chunks, buf = [], ""
    for seg in re.split(r"(\n\n)", text):
        if len(buf) + len(seg) > limit:
            chunks.append(buf)
            buf = ""
        buf += seg
    if buf:
        chunks.append(buf)

    return [c[i:i + limit] for c in chunks for i in range(0, len(c), limit)]


def build_context(history: List[dict], user_message: str, turns: int = 10) -> str:
    """
    Формирует контекст диалога для LLM.
    """
    context_parts = [
        f"{'Пользователь' if m['role'] == 'user' else 'Ассистент'}: {m['content']}"
        for m in history[-turns:]
    ]
    context_parts.append(f"Пользователь: {user_message}")
    return "\n".join(context_parts)


# Убраны эвристики — вся маршрутизация решается промптами


async def save_uploaded_file(message: Message) -> str:
    """
    Сохраняет загруженный документ в папку data.
    """
    filename = message.document.file_name or "file.docx"
    os.makedirs("data", exist_ok=True)
    path = f"data/{uuid4().hex}_{filename}"
    await bot.download(message.document, destination=path)
    return path

@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    """Обрабатывает /start: очищает состояние и переводит в режим диалога.

    Сообщает пользователю, что можно отправить файл плана или задать вопрос.
    """
    await state.clear()
    await message.answer("👋 Привет! Пришлите консалт-план в DOCX или задайте вопрос.")
    await state.set_state(Form.conversation)


@dp.message(F.document, StateFilter(Form.conversation))
async def handle_plan_file(message: Message, state: FSMContext):
    """Принимает DOCX/JSON, сохраняет в data/, извлекает текст плана и кладёт в FSM.

    Дополнительно генерирует 6 вопросов для обсуждения плана и отвечает пользователю.
    """
    filename = message.document.file_name.lower()
    if not (filename.endswith(".docx") or filename.endswith(".json")):
        await message.answer("Поддерживаются только DOCX и JSON.")
        return

    try:
        path = await save_uploaded_file(message)
        plan_text = load_text_from_file(path)
    except Exception:
        await message.answer("Не удалось прочитать файл.")
        logging.exception("File load")
        return

    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "event": "upload_docx" if filename.endswith(".docx") else "upload_json",
            "file": path,
            "md5": hashlib.md5(open(path, "rb").read()).hexdigest(),
            "text": plan_text[:50_000],
        },
        "files.json",
    )

    await state.update_data(
        plan_text=plan_text,
        original_path=path,
        current_path=path,
        chat_history=[],
    )
    await message.answer("✅ Файл принят. Теперь задавайте инструкции или вопросы.")

    # Генерируем вопросы для обсуждения плана
    try:
        await message.answer("⏳ Анализирую план и формирую вопросы для обсуждения...")
        prompt = PLAN_ANALYSIS_QUESTIONS_PROMPT.format(plan_text=plan_text[:15000])  # Ограничиваем размер для стабильности
        questions = llm.invoke(prompt).content.strip()
        log_gigachat_response(questions, context="plan_analysis_questions")
        try:
            log_dialog_line("bot", questions, context="questions/suggested")
        except Exception:
            pass
        
        # подавляем печать промпта в терминал
        
        await message.answer("📋 Я сформировал следующие вопросы, которые мы могли бы обсудить:\n\n" + questions)
    except Exception:
        logging.exception("Failed to generate plan analysis questions")
        await message.answer("✅ Файл принят. Теперь задавайте инструкции или вопросы.")


@dp.message(StateFilter(Form.conversation))
async def handle_user_message(message: Message, state: FSMContext):
    """Главный обработчик входящих сообщений.

    Делает классификацию интента → маршрутизацию (план/продукты/финвитрина/правки),
    печатает тему в терминал, формирует ответ, добавляет follow-up в конце и
    сохраняет значимые правки в changes/changes.txt.
    """
    text = message.text.strip()
    # Логируем вопрос пользователя
    try:
        log_dialog_line("user", text, context="user_question")
    except Exception:
        pass
    if text.lower() == "/undo":
        await undo_to_original(message, state)
        return

    data = await state.get_data()
    plan_text = data.get("plan_text")
    original_path = data.get("original_path")
    current_path = data.get("current_path")
    history = data.get("chat_history", [])

    intent = classify_question(text)
    company_intent = classify_company_question_intent(text)

    # 🔍 Короткий вывод: сразу после вопроса — тема
    topic_map = {
        "plan_question": "План/консалтинг",
        "product_question": "Продукты",
        "finance_question": "Финвитрина",
        "modify_plan": "Правки плана",
    }
    topic_human = topic_map.get(intent, intent)
    print(f"Пользователь: {text}", flush=True)
    print(f"Тема: {topic_human}", flush=True)
    logging.info("Пользователь: %s", text)
    logging.info("Тема: %s", topic_human)
    # Логи — только в файл
    logging.info("ROUTE: intent=%s company_intent=%s", intent, company_intent)

    await message.answer("⏳")

    # Классификация: это ответ на наш вопрос без нового вопроса?
    answer = None
    try:
        hist_for_cls = build_context(history, text)
        cls_raw = (
            llm.invoke(
                ANSWER_ONLY_CLASSIFIER_PROMPT.format(
                    history=hist_for_cls,
                    user_message=text,
                )
            )
            .content.strip()
            .lower()
        )
        if cls_raw.startswith("answer_only"):
            # Формируем благодарность + новый уточняющий вопрос в ОДНОМ сообщении
            # Сохраним пару (наш прошлый вопрос -> ответ КМ) в changes/changes.txt
            try:
                last_followup = data.get("last_followup_question")
                os.makedirs("changes", exist_ok=True)
                with open(os.path.join("changes", "changes.txt"), "a", encoding="utf-8") as cf:
                    cf.write(
                        f"[{datetime.now().isoformat(timespec='seconds')}]\n"
                        f"Вопрос агента: {last_followup or '-'}\n"
                        f"Ответ КМ: {text}\n\n"
                    )
                try:
                    log_dialog_line("bot", f"Q: {last_followup or '-'} | A: {text}", context="changes/saved")
                except Exception:
                    pass
            except Exception:
                logging.exception("changes pair save failed")

            followup = (
                llm.invoke(
                    FOLLOWUP_QUESTION_PROMPT.format(
                        plan_text=plan_text or "",
                        history=hist_for_cls,
                        question=text,
                    )
                ).content.strip()
            )
            followup = remove_asterisks(strip_md_headers(followup))
            answer = f"Спасибо, учёл.\n\nВопрос к вам: {followup}"
            try:
                await state.update_data(last_followup_question=followup)
            except Exception:
                pass
    except Exception:
        pass

    try:
        if answer is not None:
            raise StopIteration  # пропускаем основную маршрутизацию
        # 1) Финансовая ветка по результату LLM-классификатора
        if intent == "finance_question":
            logging.info("ROUTE -> finance")
            epk_id = None
            if original_path and original_path.lower().endswith(".json"):
                try:
                    with open(original_path, encoding="utf-8") as f:
                        json_data = json.load(f)
                        epk_id = json_data.get("epk_id")
                except Exception:
                    pass
            if not epk_id:
                raise ValueError("Не найден epk_id в JSON-файле.")
            answer = answer_about_client_data(text, "data/fake_clients_dataset.csv", epk_id)

        elif intent == "plan_question":
            logging.info("ROUTE -> plan")
            # Для плана: покажем тип (обычный/обобщенный) через промпт
            plan_type = "ordinary"
            try:
                plan_type = (
                    llm.invoke(PLAN_CONSULTATION_TYPE_PROMPT.format(question=text))
                    .content.strip().lower()
                )
                if plan_type not in {"ordinary", "generalized"}:
                    plan_type = "ordinary"
            except Exception:
                plan_type = "ordinary"
            print(f"Тип: {'Обычный' if plan_type == 'ordinary' else 'Обобщенный'}\n", flush=True)
            logging.info("plan_type=%s", plan_type)
            
            # Обобщённый вопрос → консультационный пайплайн (с продуктами)
            if plan_type == "generalized":
                logging.info("ROUTE -> plan.consultation")
                if not plan_text:
                    raise ValueError("Сначала загрузите файл плана.")
                
                # Получаем epk_id для доступа к витрине
                epk_id = None
                if original_path and original_path.lower().endswith(".json"):
                    try:
                        with open(original_path, encoding="utf-8") as f:
                            json_data = json.load(f)
                            epk_id = json_data.get("epk_id")
                    except Exception:
                        pass
                
                answer_obj = answer_consultation_question(
                    plan_text,
                    build_context(history, text),
                    epk_id=epk_id,
                    csv_path="data/fake_clients_dataset.csv",
                    excluded_products=data.get("excluded_products", []),
                )
                # Извлечём строку ответа и зафиксируем выбранный продукт
                if isinstance(answer_obj, dict):
                    answer = answer_obj.get("answer", "")
                    sel = (answer_obj.get("selected_product") or "").strip()
                    if sel:
                        ex = list({*data.get("excluded_products", []), sel})
                        await state.update_data(excluded_products=ex)
                else:
                    answer = str(answer_obj)
                # Если консультация вернула набор сообщений, отправим по отдельности
                try:
                    if isinstance(answer, dict) and isinstance(answer.get("messages"), list):
                        msgs = [str(m) for m in answer["messages"] if str(m).strip()]
                        for m in msgs:
                            for chunk in split_message(m):
                                await message.answer(chunk, parse_mode="HTML")
                        return
                except Exception:
                    pass
            elif company_intent == "external_info":
                logging.info("ROUTE -> plan.external_info")
                epk_id = None
                if original_path and original_path.lower().endswith(".json"):
                    try:
                        with open(original_path, encoding="utf-8") as f:
                            json_data = json.load(f)
                            epk_id = json_data.get("epk_id")
                            logging.info(f"📦 EPK_ID from JSON: {epk_id}")
                    except Exception:
                        logging.warning("Не удалось извлечь epk_id из JSON-файла")

                if not epk_id:
                    raise ValueError("Не найден epk_id в JSON-файле.")

                answer = answer_about_client_data(
                    text,
                    "data/fake_clients_dataset.csv",
                    epk_id,
                )
            else:
                logging.info("ROUTE -> plan.qa")
                if not plan_text:
                    raise ValueError("Сначала загрузите файл плана.")
                answer = question_about_plan(plan_text, build_context(history, text))
                # Если по плану нет явного факта — делаем консультационный ответ (никогда не отдаём "Информация отсутствует")
                try:
                    alow = answer.strip().lower() if isinstance(answer, str) else ""
                    if (not alow) or ("информац" in alow and "отсутств" in alow) or len(alow) < 5:
                        logging.info("ROUTE -> plan.consultation_fallback")
                        answer_obj = answer_consultation_question(
                            plan_text,
                            build_context(history, text),
                            epk_id=None,
                            csv_path=None,
                            excluded_products=data.get("excluded_products", []),
                        )
                        if isinstance(answer_obj, dict):
                            answer = answer_obj.get("answer", "")
                            sel = (answer_obj.get("selected_product") or "").strip()
                            if sel:
                                ex = list({*data.get("excluded_products", []), sel})
                                await state.update_data(excluded_products=ex)
                        else:
                            answer = str(answer_obj)
                except Exception:
                    pass
                else:
                    # Длина регулируется промптом; не режем кодом
                    pass

        elif intent == "modify_plan":
            logging.info("ROUTE -> modify_plan")
            if not current_path:
                raise ValueError("Нет активного файла для редактирования.")

            if current_path.lower().endswith(".json"):
                new_path, _, err = modify_json_file(current_path, text)
                if err:
                    raise ValueError(err)
                await message.answer_document(FSInputFile(new_path))
                await state.update_data(current_path=new_path)
                await message.answer("📝 JSON-файл обновлён.")
                # CSV-лог поправок к плану
                try:
                    epk_id_val = None
                    try:
                        with open(current_path, encoding="utf-8") as f:
                            epk_id_val = (json.load(f) or {}).get("epk_id")
                    except Exception:
                        pass
                    plan_id = uuid4().hex
                    os.makedirs("data", exist_ok=True)
                    csv_path = os.path.join("data", "plan_corrections.csv")
                    need_header = not os.path.exists(csv_path)
                    with open(csv_path, "a", encoding="utf-8", newline="") as cf:
                        writer = csv.writer(cf)
                        if need_header:
                            writer.writerow(["ts", "epk_id", "plan_id", "note"])
                        writer.writerow([datetime.now().isoformat(timespec="seconds"), epk_id_val or "", plan_id, text])
                except Exception:
                    logging.exception("csv plan correction log failed")
                return

            if current_path != original_path:
                await state.update_data(pending_instruction=text)
                await message.answer(
                    "Исходный или текущий файл редактировать?",
                    reply_markup=edit_base_kb,
                )
                await state.set_state(Form.choose_edit_base)
                return

            new_path, _, err = modify_plan_file(current_path, text)
            if err:
                raise ValueError(err)
            await message.answer_document(FSInputFile(new_path))
            await state.update_data(current_path=new_path)
            answer = "Изменения применены."

        elif intent == "product_question":
            logging.info("ROUTE -> products")
            # Доп. фильтр: в продуктовую ветку только если есть название продукта
            # и вопрос про куратора/описание
            try:
                raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=text)).content.strip()
                import json as _json
                names = []
                try:
                    arr = _json.loads(raw_names)
                    if isinstance(arr, list):
                        names = [str(x).strip() for x in arr if str(x).strip()]
                except Exception:
                    pass
                attr = llm.invoke(_ATTR_PROMPT.format(question=text)).content.strip().lower()
                is_simple_attr = attr in {"curator", "describe"}
                if names and is_simple_attr:
                    answer = compare_products_in_plan(
                        current_path, text, "data/all_products.xlsx", verbose=True
                    )
                else:
                    # Отправляем в плановую ветку: решаем подветку промптом (qa|consultation)
                    try:
                        sub = (
                            llm.invoke(PLAN_CONSULTATION_TYPE_PROMPT.format(question=text))
                            .content.strip().lower()
                        )
                    except Exception:
                        sub = "qa"
                    if sub == "consultation":
                        answer_obj = answer_consultation_question(
                            plan_text, build_context(history, text), epk_id=None, csv_path=None,
                            excluded_products=data.get("excluded_products", [])
                        )
                        if isinstance(answer_obj, dict):
                            answer = answer_obj.get("answer", "")
                            sel = (answer_obj.get("selected_product") or "").strip()
                            if sel:
                                ex = list({*data.get("excluded_products", []), sel})
                                await state.update_data(excluded_products=ex)
                        else:
                            answer = str(answer_obj)
                    else:
                        answer = question_about_plan(plan_text, build_context(history, text))
            except Exception:
                answer = question_about_plan(plan_text, build_context(history, text))

        else:
            # Жёстко: никаких общих вопросов — перенаправляем в план
            logging.info("ROUTE -> fallback_to_plan")
            if not plan_text:
                raise ValueError("Сначала загрузите файл плана.")
            answer = question_about_plan(plan_text, build_context(history, text))

    except StopIteration:
        pass
    except Exception:
        logging.exception("dialog turn")
        answer = "Не удалось обработать запрос. Попробуйте переформулировать."

    if isinstance(answer, str):
        answer = remove_asterisks(answer)
        answer = strip_md_headers(answer)

    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "user": message.from_user.username,
            "q": text,
            "a": answer[:2000],
        },
        "dialog.json",
    )

    # Сразу после ответа добавим уточняющий вопрос В ТО ЖЕ сообщение (если это не чистый ответ-наше-вопрос)
    try:
        if answer and not answer.strip().lower().startswith("спасибо, учёл") and plan_text:
            history_text = build_context(history, text)
            followup = (
                llm.invoke(
                    FOLLOWUP_QUESTION_PROMPT.format(
                        plan_text=plan_text,
                        history=history_text,
                        question=text,
                    )
                ).content.strip()
            )
            if followup:
                followup = remove_asterisks(strip_md_headers(followup))
                answer = f"{answer}\n\nВопрос к вам: {followup}"
                try:
                    log_dialog_line("bot", followup, context="followup_question")
                except Exception:
                    pass
                try:
                    await state.update_data(last_followup_question=followup)
                except Exception:
                    pass
    except Exception:
        logging.exception("followup generation failed")

    history.extend([
        {"role": "user", "content": text},
        {"role": "assistant", "content": answer},
    ])
    await state.update_data(chat_history=history)

    for chunk in split_message(answer):
        await message.answer(chunk, parse_mode="HTML")
    try:
        log_dialog_line("bot", answer, context="final_answer")
    except Exception:
        pass

    # Сохранить замечания/новую инфу КМ в changes/changes.txt
    try:
        os.makedirs("changes", exist_ok=True)
        history_text = build_context(history, text)
        changes_note = (
            llm.invoke(
                CHANGES_EXTRACT_PROMPT.format(
                    plan_text=plan_text or "",
                    history=history_text,
                    user_message=text,
                )
            ).content.strip()
        )
        if changes_note:
            with open(os.path.join("changes", "changes.txt"), "a", encoding="utf-8") as cf:
                cf.write(f"[{datetime.now().isoformat(timespec='seconds')}] {changes_note}\n")
            try:
                log_dialog_line("bot", changes_note, context="changes/saved")
            except Exception:
                pass
    except Exception:
        logging.exception("changes note save failed")


@dp.callback_query(StateFilter(Form.choose_edit_base))
async def process_edit_base(callback: CallbackQuery, state: FSMContext):
    """Применяет изменения к исходному или текущему файлу плана.

    Вызывается кнопками; отправляет обновлённый файл и возвращает в диалог.
    """
    await callback.answer()
    data = await state.get_data()
    target_path = data["original_path"] if callback.data == "edit_original" else data["current_path"]

    new_path, _, err = modify_plan_file(target_path, data["pending_instruction"])
    if err:
        await callback.message.answer("Не удалось применить изменения.")
        await state.set_state(Form.conversation)
        return

    await callback.message.answer_document(FSInputFile(new_path))
    await state.update_data(current_path=new_path)
    await state.set_state(Form.conversation)
    await callback.message.answer("✅ Готово. Продолжаем!")


@dp.message(Command("undo"), StateFilter(Form.conversation))
async def undo_to_original(message: Message, state: FSMContext):
    """Возвращает текущий путь плана к исходному файлу и присылает его пользователю."""
    original_path = (await state.get_data()).get("original_path")
    if not original_path:
        await message.answer("Пока нет загруженного плана.")
        return
    await state.update_data(current_path=original_path)
    await message.answer_document(FSInputFile(original_path))
    await message.answer("↩️ Вернулся к исходному файлу.")

async def main():
    """Точка входа: печатает в терминал запуск и username бота, стартует polling."""
    me = await bot.get_me()
    print(f"🚀 Бот запущен: @{me.username}", flush=True)
    logging.info("Bot started: @%s", me.username)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main()) 