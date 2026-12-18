# -*- coding: utf-8 -*-
"""
بوت Vet Sources 26 — ملفات مواد الطب البيطري، جامعة القاهرة.

طريقة الشغل بالاختصار:
  1. الطالب بيدوس Start، البوت بيوريه قايمة المواد.
  2. بيدوس على المادة، بتظهرله ملفاتها.
  3. بيدوس على الملف، الملف نفسه بيوصله في الشات.

صاحبة البوت بس (اللي رقمها في ADMIN_ID) تقدر تضيف مواد وملفات.

ملاحظة مهمة: إحنا مش بنحفظ الملفات نفسها على السيرفر. تليجرام بيدينا "رقم"
للملف (file_id) والملف بيفضل محفوظ عنده للأبد. إحنا بنحفظ الرقم في data.json
وبنطلب الملف بالرقم ده تاني كل ما حد يدوس عليه.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
from pathlib import Path

from aiohttp import web
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ============================================================================
# 1) الإعدادات
# ============================================================================

# التوكن بتاع البوت. بيتقري من Environment Variable على Render.
# عمري ما تكتبيه هنا في الكود.
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

# رقمك على تليجرام. لو عندك أكتر من أدمن، افصلي بين الأرقام بفاصلة.
ADMIN_ID = os.environ.get("ADMIN_ID", "").strip()

# البورت اللي Render بيديه للخدمة (لو مش موجود بنستخدم 10000).
PORT = int(os.environ.get("PORT", "10000"))

# لينك الخدمة. Render بيحطه لوحده في المتغير ده.
BASE_URL = (
    os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL") or ""
).strip()

WEBHOOK_PATH = "/webhook"

# سر بنتأكد بيه إن الطلبات اللي بتيجي على الويب هوك جاية من تليجرام فعلاً.
# مش محتاجة تسجليه في أي مكان، بيتحسب لوحده من التوكن.
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode("utf-8")).hexdigest()[:32]

# مكان ملف البيانات (المواد والملفات). الملف ده جنب الكود على طول.
DATA_FILE = Path(__file__).parent / "data.json"

# المواد اللي البوت بيبدأ بيها لو مفيش ملف بيانات.
DEFAULT_SUBJECTS = ["اناتومي", "هستولوجي", "زولوجي", "بايو فيزكس"]

# أرقام الأدمن في شكل أرقام جاهزة للمقارنة.
ADMIN_IDS = {int(x) for x in re.split(r"[,\s]+", ADMIN_ID) if x.strip().isdigit()}

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO
)
log = logging.getLogger("vetsources")

# ============================================================================
# 2) البيانات (data.json)
# ============================================================================

DATA = {}          # بنحمّل البيانات مرة واحدة وأول ما البوت يقوم
DATA_WAS_MISSING = False   # بنعرف منه لو الملف كان متمسوح (بعد deploy مثلاً)


def normalize(text: str) -> str:
    """تنضيف النص العربي عشان نقدر نقارن الأسماء مهما كانت طريقة كتابتها.

    يعني "أناتومي" و "اناتومى" و "اناتومي" كلهم يبقوا نفس الحاجة.
    """
    text = (text or "").strip().lower()
    for old, new in (
        ("أ", "ا"), ("إ", "ا"), ("آ", "ا"),
        ("ة", "ه"), ("ى", "ي"), ("ؤ", "و"), ("ئ", "ي"),
    ):
        text = text.replace(old, new)
    text = re.sub(r"[\u064b-\u0652]", "", text)   # نشيل التشكيل
    return re.sub(r"\s+", " ", text).strip()


def fresh_data() -> dict:
    """ملف بيانات جديد فيه المواد الأساسية وفاضي من الملفات."""
    return {"subjects": [{"name": name, "files": []} for name in DEFAULT_SUBJECTS]}


def save_data(data: dict) -> None:
    """حفظ البيانات في data.json (بنكتب في ملف مؤقت الأول عشان ميتلفش)."""
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def load_data() -> dict:
    """قراءة البيانات من data.json، ولو مش موجودة أو باظت بنبدأ من جديد."""
    global DATA_WAS_MISSING
    if not DATA_FILE.exists():
        DATA_WAS_MISSING = True
        data = fresh_data()
        save_data(data)
        return data
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        log.exception("data.json مش مقروء، بنبدأ بقايمة جديدة")
        DATA_WAS_MISSING = True
        data = fresh_data()
        save_data(data)
        return data

    # نتأكد إن شكل البيانات سليم
    data.setdefault("subjects", [])
    for subject in data["subjects"]:
        subject.setdefault("files", [])
    return data


def get_data() -> dict:
    """بترجع البيانات، ولو لسه محمّلناهاش بتحمّلها."""
    global DATA
    if not DATA:
        DATA = load_data()
    return DATA


def find_subject(data: dict, name: str) -> int:
    """بترجع ترتيب المادة في القايمة، أو -1 لو مش موجودة."""
    wanted = normalize(name)
    for index, subject in enumerate(data["subjects"]):
        if normalize(subject["name"]) == wanted:
            return index
    return -1


# ============================================================================
# 3) الكيبوردات (الزراير)
# ============================================================================

def main_keyboard(data: dict) -> InlineKeyboardMarkup:
    """زراير المواد — كل مادة زرار لوحده."""
    rows = [
        [InlineKeyboardButton(f"📚 {subject['name']}", callback_data=f"sub:{index}")]
        for index, subject in enumerate(data["subjects"])
    ]
    if not rows:
        rows = [[InlineKeyboardButton("مفيش مواد لسه", callback_data="none")]]
    return InlineKeyboardMarkup(rows)


def files_keyboard(data: dict, subject_index: int) -> InlineKeyboardMarkup:
    """زراير الملفات اللي جوه مادة واحدة + زرار رجوع."""
    files = data["subjects"][subject_index]["files"]
    rows = [
        [
            InlineKeyboardButton(
                f"📄 {item['title']}",
                callback_data=f"file:{subject_index}:{file_index}",
            )
        ]
        for file_index, item in enumerate(files)
    ]
    rows.append([InlineKeyboardButton("🔙 رجوع للمواد", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def subject_text(data: dict, subject_index: int) -> str:
    """النص اللي بيظهر فوق قايمة ملفات المادة."""
    subject = data["subjects"][subject_index]
    count = len(subject["files"])
    if count == 0:
        return f"📚 {subject['name']}\n\nلسه مفيش ملفات في المادة دي."
    return f"📚 {subject['name']}\n\nعدد الملفات: {count}\nدوسي على الملف اللي عايزاه 👇"


def delete_keyboard(data: dict) -> InlineKeyboardMarkup:
    """قايمة المواد للحذف."""
    rows = [
        [InlineKeyboardButton(f"🗑 {s['name']}", callback_data=f"del:{i}")]
        for i, s in enumerate(data["subjects"])
    ]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def delete_files_keyboard(data: dict, subject_index: int) -> InlineKeyboardMarkup:
    """قايمة ملفات المادة عشان تحذفي واحد."""
    files = data["subjects"][subject_index]["files"]
    rows = [
        [InlineKeyboardButton(f"❌ {item['title']}", callback_data=f"delf:{subject_index}:{i}")]
        for i, item in enumerate(files)
    ]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="home")])
    return InlineKeyboardMarkup(rows)


# ============================================================================
# 4) إرسال الملفات
# ============================================================================

# كل نوع ملف وليه الدالة بتاعته في تليجرام
FILE_SENDERS = {
    "document": ("send_document", "document"),
    "video": ("send_video", "video"),
    "photo": ("send_photo", "photo"),
    "audio": ("send_audio", "audio"),
}


async def send_saved_file(bot, chat_id: int, item: dict) -> None:
    """بتبعت الملف نفسه للطالب باستخدام رقمه المحفوظ."""
    method_name, param = FILE_SENDERS.get(
        item.get("kind", "document"), FILE_SENDERS["document"]
    )
    method = getattr(bot, method_name)
    await method(
        chat_id=chat_id,
        caption=item.get("title") or None,
        **{param: item["file_id"]},
    )


def extract_file(message) -> dict | None:
    """بنطلع رقم الملف ونوعه من الرسالة اللي اتبعتت."""
    if message.document:
        return {
            "file_id": message.document.file_id,
            "kind": "document",
            "file_name": message.document.file_name or "",
        }
    if message.video:
        return {
            "file_id": message.video.file_id,
            "kind": "video",
            "file_name": message.video.file_name or "",
        }
    if message.audio:
        return {
            "file_id": message.audio.file_id,
            "kind": "audio",
            "file_name": message.audio.file_name or "",
        }
    if message.photo:
        return {"file_id": message.photo[-1].file_id, "kind": "photo", "file_name": ""}
    return None


# ============================================================================
# 5) أوامر الطلبة
# ============================================================================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start — الترحيب وقايمة المواد."""
    data = get_data()
    lines = [
        "أهلاً بيكي في بوت Vet Sources 26 🐾",
        "كل ملفات المواد في مكان واحد.",
        "",
        "اختاري المادة من الزراير اللي تحت 👇",
    ]

    # لو مفيش ADMIN_ID متسجل، البوت بيقول لصاحبة البوت رقمها عشان تحطه
    if not ADMIN_IDS and update.effective_chat.type == "private":
        lines += [
            "",
            f"رقمك على تليجرام هو: {update.effective_user.id}",
            "لو إنتي صاحبة البوت: حطّي الرقم ده في متغير اسمه ADMIN_ID على Render.",
        ]

    if is_admin(update):
        lines += [
            "",
            "تنبيه صغير: بعد ما تخلصي إضافة ملفات، ابعتيلي /backup عشان يوصلك ملف فيه كل حاجة.",
        ]

    await update.message.reply_text("\n".join(lines), reply_markup=main_keyboard(data))


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/help — المساعدة."""
    lines = [
        "إزاي تستخدمي البوت:",
        "• اضغطي Start واختاري المادة، وبعدين الملف.",
        "",
        "لو إنتي صاحبة البوت، عندك كمان:",
        "/addsubject اسم المادة — تضيفي مادة جديدة",
        "/delete — تحذفي مادة أو ملف",
        "/backup — تاخدي نسخة من كل البيانات",
        "/restore — ترجّعي نسخة (ابعتي ملف النسخة نفسه)",
    ]
    await update.message.reply_text("\n".join(lines))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """أي رسالة عادية — بنوجّهها للقايمة."""
    data = get_data()
    await update.message.reply_text(
        "اختاري المادة من الزراير 👇", reply_markup=main_keyboard(data)
    )


# ============================================================================
# 6) الزراير
# ============================================================================

async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """كل ضغطة زرار بتيجي هنا."""
    query = update.callback_query
    data = get_data()
    parts = (query.data or "").split(":")
    kind = parts[0]

    # زرار مفيش وراه حاجة
    if kind == "none":
        await query.answer("لسه مفيش حاجة هنا")
        return

    # الرجوع لقايمة المواد
    if kind == "home":
        await query.answer()
        await safe_edit(query, "اختاري المادة 👇", main_keyboard(data))
        return

    # فتح مادة
    if kind == "sub":
        index = int(parts[1])
        if index >= len(data["subjects"]):
            await query.answer("القايمة اتغيرت، افتحيها من الأول", show_alert=True)
            await safe_edit(query, "اختاري المادة 👇", main_keyboard(data))
            return
        await query.answer()
        await safe_edit(query, subject_text(data, index), files_keyboard(data, index))
        return

    # إرسال ملف
    if kind == "file":
        subject_index, file_index = int(parts[1]), int(parts[2])
        try:
            item = data["subjects"][subject_index]["files"][file_index]
        except IndexError:
            await query.answer("الملف مش موجود، افتحي القايمة من الأول", show_alert=True)
            return
        await query.answer("ببعتلك الملف... 📤")
        try:
            await send_saved_file(context.bot, query.message.chat_id, item)
        except Exception:
            log.exception("الملف مش راضي يتبعت")
            await query.message.reply_text(
                "مش قادر أبعت الملف ده 😕 جرّبي تاني بعد شوية."
            )
        return

    # الحذف — للمادة
    if kind == "del":
        if not is_admin(update):
            await query.answer("الحذف لصاحبة البوت بس", show_alert=True)
            return
        index = int(parts[1])
        if index >= len(data["subjects"]):
            await query.answer("القايمة اتغيرت", show_alert=True)
            return
        await query.answer()
        await safe_edit(
            query,
            f"اختاري الملف اللي عايزة تحذفيه من «{data['subjects'][index]['name']}»:",
            delete_files_keyboard(data, index),
        )
        return

    # الحذف — للملف نفسه
    if kind == "delf":
        if not is_admin(update):
            await query.answer("الحذف لصاحبة البوت بس", show_alert=True)
            return
        subject_index, file_index = int(parts[1]), int(parts[2])
        try:
            removed = data["subjects"][subject_index]["files"].pop(file_index)
        except IndexError:
            await query.answer("الملف مش موجود", show_alert=True)
            return
        save_data(data)
        await query.answer("اتحذف ✅")
        await safe_edit(
            query,
            f"اتحذف: {removed['title']}\n\n"
            + subject_text(data, subject_index),
            files_keyboard(data, subject_index),
        )
        return

    await query.answer()


async def safe_edit(query, text: str, keyboard: InlineKeyboardMarkup) -> None:
    """تعديل الرسالة، ومنزعلش لو المحتوى هو هو."""
    try:
        await query.edit_message_text(text, reply_markup=keyboard)
    except BadRequest:
        pass


def is_admin(update: Update) -> bool:
    """هل اللي بيكلم البوت ده صاحبته؟"""
    user = update.effective_user
    return bool(user) and user.id in ADMIN_IDS


# ============================================================================
# 7) الإضافة (لصاحبة البوت بس)
# ============================================================================

async def cmd_addsubject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/addsubject اسم المادة — تضيف مادة جديدة."""
    if not is_admin(update):
        await update.message.reply_text("الأمر ده لصاحبة البوت بس.")
        return

    name = " ".join(context.args).strip()
    if not name:
        await update.message.reply_text("اكتبي اسم المادة بعد الأمر، مثال:\n/addsubject فسيولوجي")
        return

    data = get_data()
    if find_subject(data, name) != -1:
        await update.message.reply_text(f"مادة «{name}» موجودة أصلاً.")
        return

    data["subjects"].append({"name": name, "files": []})
    save_data(data)
    await update.message.reply_text(
        f"تم ✅ ضفنا مادة «{name}».\n\n"
        "دلوقتي ابعتيلي الملفات في الشات ده، وفي الكابشن اكتبي:\n"
        f"{name} | اسم الملف",
        reply_markup=main_keyboard(data),
    )


async def on_upload(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """لما حد يبعت ملف للبوت.

    لو صاحبة البوت: بنحفظ الملف في المادة اللي في الكابشن.
    لو ملف JSON: بنعتبره نسخة احتياطية وبنرجّعها.
    """
    message = update.message
    if not is_admin(update):
        await message.reply_text(
            "شكراً 🙏 الملفات بتتضاف من صاحبة البوت بس.\n"
            "إنتي تقدري تختاري المادة من /start."
        )
        return

    if message.chat.type != "private":
        await message.reply_text("ابعتيلي الملف في الشات الخاص بيا، مش في الجروب.")
        return

    item = extract_file(message)
    if not item:
        return

    # ملف نسخة احتياطية؟
    if item["kind"] == "document" and item["file_name"].lower().endswith(".json"):
        await restore_backup(message, context, item)
        return

    caption = (message.caption or "").strip()
    if not caption:
        data = get_data()
        names = "، ".join(s["name"] for s in data["subjects"])
        await message.reply_text(
            "الملف محتاج كابشن فيه اسم المادة.\n\n"
            "اكتبي في الكابشن:  اسم المادة | اسم الملف\n"
            f"مثال: اناتومي | محاضرة 1\n\nالمواد الموجودة: {names}"
        )
        return

    # الكابشن ممكن يكون "المادة | اسم الملف" أو اسم المادة بس
    if "|" in caption:
        subject_name, _, title = caption.partition("|")
        subject_name, title = subject_name.strip(), title.strip()
    else:
        subject_name, title = caption, ""

    if not title:
        title = Path(item["file_name"]).stem if item["file_name"] else "ملف"

    data = get_data()
    index = find_subject(data, subject_name)
    if index == -1:
        names = "، ".join(s["name"] for s in data["subjects"])
        await message.reply_text(
            f"مفيش مادة اسمها «{subject_name}».\n\n"
            f"المواد الموجودة: {names}\n\n"
            "لو عايزة تضيفي مادة جديدة اكتبي:\n/addsubject اسم المادة"
        )
        return

    data["subjects"][index]["files"].append(
        {"title": title, "file_id": item["file_id"], "kind": item["kind"]}
    )
    save_data(data)

    await message.reply_text(
        f"تم ✅\nالمادة: {data['subjects'][index]['name']}\nالملف: {title}\n\n"
        "الطلبة هيلاقوه في القايمة دلوقتي.",
        reply_markup=files_keyboard(data, index),
    )


async def cmd_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/delete — قايمة عشان تحذفي ملف أو مادة."""
    if not is_admin(update):
        await update.message.reply_text("الأمر ده لصاحبة البوت بس.")
        return
    data = get_data()
    await update.message.reply_text(
        "اختاري المادة اللي فيها الملف اللي عايزة تحذفيه:",
        reply_markup=delete_keyboard(data),
    )


async def cmd_backup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/backup — البوت بيبعتلك ملف فيه كل المواد والملفات."""
    if not is_admin(update):
        await update.message.reply_text("الأمر ده لصاحبة البوت بس.")
        return
    data = get_data()
    save_data(data)
    with DATA_FILE.open("rb") as handle:
        await update.message.reply_document(
            document=handle,
            filename="vetsources-backup.json",
            caption=(
                "نسخة احتياطية من كل حاجة ✅\n"
                "احتفظي بالملف ده. لو البوت نسي الملفات، ابعتيها تاني بنفس الشات."
            ),
        )


async def cmd_restore(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/restore — تعليمات إرجاع النسخة الاحتياطية."""
    if not is_admin(update):
        await update.message.reply_text("الأمر ده لصاحبة البوت بس.")
        return
    await update.message.reply_text(
        "ابعتلي ملف النسخة الاحتياطية (اللي جالك من /backup) هنا في الشات،\n"
        "وهيرجع كل حاجة زي ما كانت."
    )


async def restore_backup(message, context, item: dict) -> None:
    """بنقرا ملف النسخة الاحتياطية ونرجّع البيانات منه."""
    global DATA
    try:
        telegram_file = await context.bot.get_file(item["file_id"])
        raw = await telegram_file.download_as_bytearray()
        new_data = json.loads(bytes(raw).decode("utf-8"))
        if not isinstance(new_data.get("subjects"), list):
            raise ValueError("شكل الملف غلط")
    except Exception:
        log.exception("النسخة الاحتياطية مش مقروءة")
        await message.reply_text("الملف ده مش نسخة احتياطية سليمة 😅")
        return

    for subject in new_data["subjects"]:
        subject.setdefault("files", [])

    DATA = new_data
    save_data(DATA)
    count = sum(len(s["files"]) for s in DATA["subjects"])
    await message.reply_text(
        f"رجعت كل حاجة ✅\n{len(DATA['subjects'])} مادة و {count} ملف.",
        reply_markup=main_keyboard(DATA),
    )


# ============================================================================
# 8) الويب (الصحة + الويب هوك)
# ============================================================================

async def health(request: web.Request) -> web.Response:
    """لينك الصحة — Render بيستخدمه عشان يعرف إن الخدمة شغالة."""
    return web.Response(text="OK — Vet Sources 26 bot is alive ✅")


async def webhook(request: web.Request) -> web.Response:
    """تليجرام بيبعت هنا كل رسالة وكل ضغطة زرار."""
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        return web.Response(status=403, text="forbidden")

    payload = await request.json()
    update = Update.de_json(payload, APP.bot)
    if update:
        # بنرد على تليجرام فوراً، والرد على الطالب بيتم في الخلفية
        asyncio.create_task(APP.process_update(update))
    return web.Response(text="ok")


APP = None   # التطبيق بتاع البوت، بيتعمل في main()


# ============================================================================
# 9) التشغيل
# ============================================================================

async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """أي خطأ بنكتبه في اللوج بدل ما البوت يقع."""
    log.exception("حصل خطأ", exc_info=context.error)


def build_application() -> Application:
    """تجهيز البوت وربط الأوامر والزراير."""
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("addsubject", cmd_addsubject))
    application.add_handler(CommandHandler("delete", cmd_delete))
    application.add_handler(CommandHandler("backup", cmd_backup))
    application.add_handler(CommandHandler("restore", cmd_restore))
    application.add_handler(CallbackQueryHandler(on_button))
    application.add_handler(
        MessageHandler(
            filters.Document.ALL | filters.VIDEO | filters.AUDIO | filters.PHOTO,
            on_upload,
        )
    )
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)
    return application


def webhook_url() -> str:
    """لينك الويب هوك الكامل، مبني على لينك الخدمة."""
    return BASE_URL.rstrip("/") + WEBHOOK_PATH


async def main() -> None:
    global APP

    if not BOT_TOKEN:
        sys.exit(
            "خطأ: مفيش BOT_TOKEN.\n"
            "روحي Render → Environment → Add Environment Variable → BOT_TOKEN"
        )
    if not BASE_URL:
        sys.exit(
            "خطأ: مش لاقي لينك الخدمة.\n"
            "على Render المفروض RENDER_EXTERNAL_URL بيتحط لوحده. "
            "لو بتشغلي البوت على جهازك حطي WEBHOOK_URL."
        )

    get_data()

    APP = build_application()

    # بنسأل تليجرام عن البوت نفسه: لو التوكن غلط هيتوقف هنا برسالة واضحة
    try:
        await APP.initialize()
    except Exception as exc:
        sys.exit(f"مش عارف أدخل على تليجرام: {exc}\nراجعي BOT_TOKEN على Render.")

    await APP.start()
    log.info("البوت شغال باسم @%s", APP.bot.username)

    # تسجيل الويب هوك تلقائياً على لينك Render
    await APP.bot.set_webhook(
        url=webhook_url(), secret_token=WEBHOOK_SECRET, drop_pending_updates=True
    )
    await APP.bot.set_my_commands(
        [
            ("start", "قايمة المواد"),
            ("help", "مساعدة"),
        ]
    )
    log.info("الويب هوك اتسجل على %s", webhook_url())

    # لو البوت قام ومفيش ولا ملف متسجل، بنقول لصاحبة البوت
    # (ده بيحصل أول مرة، أو لو السيرفر مسح البيانات بعد deploy أو restart)
    total_files = sum(len(subject["files"]) for subject in get_data()["subjects"])
    if ADMIN_IDS and (DATA_WAS_MISSING or total_files == 0):
        for admin_id in ADMIN_IDS:
            try:
                await APP.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        "البوت قام من جديد وملف البيانات فاضي.\n\n"
                        "لو كنتي ضفتي ملفات قبل كده: ابعتيلي ملف النسخة الاحتياطية "
                        "اللي جالك من /backup وهترجع كل حاجة.\n"
                        "ولو لسه بتبدأي: ضيفي المواد والملفات، وبعدها ابعتيلي /backup."
                    ),
                )
            except Exception:
                log.exception("معرفتش أبعت رسالة التنبيه")

    # سيرفر الويب
    web_app = web.Application()
    web_app.router.add_get("/", health)
    web_app.router.add_get("/health", health)
    web_app.router.add_post(WEBHOOK_PATH, webhook)

    runner = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("الخدمة شغالة على البورت %s", PORT)

    # خلي البوت شغال على طول
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
