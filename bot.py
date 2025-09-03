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
from handlers.consult_agent import question_about_plan, modify_plan_file, modify_json_file
from handlers.general_agent import answer_general_question
from handlers.client_data_agent import answer_about_client_data
from services.products_compare import compare_products_in_plan
from services.file_loader import load_text_from_file
from utils.intent_classifier import classify_question, classify_company_question_intent
from utils.logger import _append
from utils.text_cleaner import remove_asterisks

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

from aiogram.utils.token import validate_token

token = settings.BOT_TOKEN
print("BOT_TOKEN preview:", repr(token[:8] + "..." if token else token))  # отладка

if not token:
    raise RuntimeError("BOT_TOKEN пуст. Проверь .env")

# валидация формата (упадёт раньше, чем Bot(...))
validate_token(token)

bot = Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))

dp = Dispatcher(storage=MemoryStorage())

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
    await state.clear()
    await message.answer("👋 Привет! Пришлите консалт-план в DOCX или задайте вопрос.")
    await state.set_state(Form.conversation)


@dp.message(F.document, StateFilter(Form.conversation))
async def handle_plan_file(message: Message, state: FSMContext):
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


@dp.message(StateFilter(Form.conversation))
async def handle_user_message(message: Message, state: FSMContext):
    text = message.text.strip()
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

    # 🔍 Подробный вывод классификации в консоль
    print("\n=== Классификация запроса ===")
    print(f"Текст: {text}")
    print(f"Intent (основная категория): {intent}")
    print(f"Company intent (уточнение): {company_intent}")
    print("=============================\n")

    await message.answer("⏳")

    try:
        if intent == "plan_question":
            print("➡ Агент: Вопрос по плану")
            if company_intent == "external_info":
                print("   ↳ Подтип: Внешняя информация (данные клиента)")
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
                print("   ↳ Подтип: Вопрос к содержимому плана")
                if not plan_text:
                    raise ValueError("Сначала загрузите файл плана.")
                answer = question_about_plan(plan_text, build_context(history, text))

        elif intent == "modify_plan":
            print("➡ Агент: Модификация плана")
            if not current_path:
                raise ValueError("Нет активного файла для редактирования.")

            if current_path.lower().endswith(".json"):
                new_path, _, err = modify_json_file(current_path, text)
                if err:
                    raise ValueError(err)
                await message.answer_document(FSInputFile(new_path))
                await state.update_data(current_path=new_path)
                await message.answer("📝 JSON-файл обновлён.")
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
            print("➡ Агент: Вопрос по продуктам")
            try:
                answer = compare_products_in_plan(
                    current_path, text, "data/all_products.xlsx", verbose=True
                )
            except ValueError:
                answer = question_about_plan(plan_text, build_context(history, text))

        else:
            print("➡ Агент: Общий вопрос")
            answer = answer_general_question(build_context(history, text))

    except Exception:
        logging.exception("dialog turn")
        answer = "Не удалось обработать запрос. Попробуйте переформулировать."

    answer = remove_asterisks(answer)

    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "user": message.from_user.username,
            "q": text,
            "a": answer[:2000],
        },
        "dialog.json",
    )

    history.extend([
        {"role": "user", "content": text},
        {"role": "assistant", "content": answer},
    ])
    await state.update_data(chat_history=history)

    for chunk in split_message(answer):
        await message.answer(chunk, parse_mode="HTML")


@dp.callback_query(StateFilter(Form.choose_edit_base))
async def process_edit_base(callback: CallbackQuery, state: FSMContext):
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
    original_path = (await state.get_data()).get("original_path")
    if not original_path:
        await message.answer("Пока нет загруженного плана.")
        return
    await state.update_data(current_path=original_path)
    await message.answer_document(FSInputFile(original_path))
    await message.answer("↩️ Вернулся к исходному файлу.")

async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())