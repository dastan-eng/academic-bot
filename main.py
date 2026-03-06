import telebot
from telebot import types
import sqlite3
import os
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from groq import Groq
from scholarly import scholarly
import traceback

# --- КОНФИГ ---
TOKEN = "8681229599:AAHrWrohfscH1DFvTXp4pVB9EMr6hyBHYKA"
GROQ_KEY = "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"
PAYMENT_TOKEN = "6618536796:TEST:545158" 

bot = telebot.TeleBot(TOKEN)
client = Groq(api_key=GROQ_KEY)

user_context = {}
user_settings = {}

# --- БАЗА ДАННЫХ ---
def init_db():
    conn = sqlite3.connect('academic_bot.db')
    cursor = conn.cursor()
    cursor.execute('CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, balance INTEGER DEFAULT 5)')
    conn.commit()
    conn.close()

def get_balance(user_id):
    conn = sqlite3.connect('academic_bot.db')
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
    row = cursor.fetchone()
    if row is None:
        cursor.execute("INSERT INTO users (user_id, balance) VALUES (?, 5)", (user_id,))
        conn.commit()
        return 5
    return row[0]

def spend_pages(user_id):
    conn = sqlite3.connect('academic_bot.db')
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET balance = balance - 1 WHERE user_id=?", (user_id,))
    conn.commit()
    conn.close()

# --- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ИИ ---
def ask_groq(prompt, system_prompt="Ты — доктор наук. Пиши строго в академическом стиле ГОСТ."):
    response = client.chat.completions.create(
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": prompt}],
        model="llama-3.3-70b-versatile",
        temperature=0.6
    )
    return response.choices[0].message.content

def get_academic_sources(topic):
    try:
        search_query = scholarly.search_pubs(topic)
        sources = []
        for i in range(3):
            pub = next(search_query)
            sources.append(f"{pub['bib'].get('author', 'Unknown')} ({pub['bib'].get('pub_year', 'n.d.')}). {pub['bib']['title']}")
        return "\n".join(sources)
    except:
        return "Список литературы по ГОСТ (общие источники)"

# --- ДОБАВЛЕНИЕ ТИТУЛЬНИКА И ОГЛАВЛЕНИЯ ---
def create_professional_doc(topic, chapters, content_map, user_id):
    doc = Document()
    
    # 1. Титульный лист
    doc.add_paragraph("МИНИСТЕРСТВО ОБРАЗОВАНИЯ И НАУКИ", style='Normal').alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("\n" * 5)
    doc.add_paragraph("КУРСОВАЯ РАБОТА", style='Title').alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"На тему: {topic}", style='Heading 1').alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("\n" * 10)
    doc.add_paragraph(f"Выполнил: Студент ID {user_id}\nПроверил: Профессор ИИ").alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_page_break()
    
    # 2. Оглавление
    doc.add_heading("Оглавление", level=1)
    for ch in chapters:
        doc.add_paragraph(ch, style='List Bullet')
    doc.add_page_break()
    
    # 3. Основной текст
    for ch in chapters:
        doc.add_heading(ch, level=1)
        doc.add_paragraph(content_map[ch])
        doc.add_page_break()
        
    return doc

# --- ОБРАБОТЧИКИ ---
@bot.message_handler(commands=['start', 'balance'])
def start_msg(message):
    balance = get_balance(message.chat.id)
    bot.send_message(message.chat.id, f"🎓 Бот готов. Баланс: {balance} работ.\nНапиши тему курсовой для обсуждения.")

@bot.message_handler(func=lambda m: True)
def handle_chat(message):
    user_id = message.chat.id
    if user_id not in user_context:
        user_context[user_id] = [{"role": "system", "content": "Ты академический ассистент."}]
    
    user_context[user_id].append({"role": "user", "content": message.text})
    
    response = client.chat.completions.create(messages=user_context[user_id], model="llama-3.3-70b-versatile")
    ai_text = response.choices[0].message.content
    user_context[user_id].append({"role": "assistant", "content": ai_text})

    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📄 Сгенерировать DOCX", callback_data="gen_docx"))
    bot.reply_to(message, ai_text, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("gen_") or call.data.startswith("set_chapters_"))
def process_generation(call):
    user_id = call.message.chat.id
    
    if call.data == "gen_docx":
        markup = types.InlineKeyboardMarkup()
        for i in [3, 5, 7]:
            markup.add(types.InlineKeyboardButton(f"{i} глав", callback_data=f"set_chapters_{i}"))
        bot.edit_message_text("Выберите объем работы (количество глав):", user_id, call.message.message_id, reply_markup=markup)

    elif call.data.startswith("set_chapters_"):
        num_chapters = int(call.data.split("_")[-1])
        user_settings[user_id] = num_chapters
        
        if get_balance(user_id) <= 0:
            bot.send_message(user_id, "🚫 Баланс исчерпан! Пополните счет: /buy")
            return

        bot.edit_message_text(f"⏳ Начинаю генерацию работы на {num_chapters} глав. Это займет время...", user_id, call.message.message_id)
        
        try:
            topic = user_context[user_id][-2]["content"] if user_id in user_context else "Научная работа"
            
            # Генерация плана
            plan_raw = ask_groq(f"Напиши только заголовки {num_chapters} глав для курсовой '{topic}'. Раздели их знаком '|'.")
            chapters = [c.strip() for c in plan_raw.split('|') if len(c) > 5][:num_chapters]
            
            content_map = {}
            
            # Цикл: Поиск -> Генерация -> Уникализация
            for i, chapter in enumerate(chapters):
                bot.edit_message_text(f"📚 Глава {i+1}/{num_chapters}: Сборка и Антиплагиат-фильтр...", user_id, call.message.message_id)
                
                sources = get_academic_sources(chapter)
                # Пишем черновик
                draft = ask_groq(f"Напиши главу '{chapter}' для курсовой '{topic}'. Используй источники: {sources}. Объем: 2000 слов.")
                # Уникализируем
                unique_text = ask_groq(f"Перепиши этот текст для обхода антиплагиата, сохранив ссылки: \n\n{draft}", 
                                       system_prompt="Ты — эксперт по рерайту. Сделай текст уникальным (90%+).")
                
                content_map[chapter] = unique_text

            # Сборка профессионального документа
            doc = create_professional_doc(topic, chapters, content_map, user_id)
            
            file_name = f"Final_Work_{user_id}.docx"
            doc.save(file_name)
            
            with open(file_name, 'rb') as f:
                bot.send_document(user_id, f, caption="✅ Ваша курсовая готова!")
            
            spend_pages(user_id)
            os.remove(file_name)
            bot.delete_message(user_id, call.message.message_id)

        except Exception as e:
            bot.send_message(user_id, f"⚠️ Ошибка: {traceback.format_exc()}")

# --- ОПЛАТА ---
@bot.message_handler(commands=['buy'])
def buy(message):
    bot.send_invoice(
        message.chat.id, "Пакет «Профессор»", "10 работ с титульником и оглавлением",
        "pay_10", PAYMENT_TOKEN, "RUB", [types.LabeledPrice("Оплата", 100000)]
    )

@bot.pre_checkout_query_handler(func=lambda query: True)
def checkout(query):
    bot.answer_pre_checkout_query(query.id, ok=True)

@bot.message_handler(content_types=['successful_payment'])
def pay_ok(message):
    conn = sqlite3.connect('academic_bot.db')
    cursor = conn.cursor()
    cursor.execute("UPDATE users SET balance = balance + 10 WHERE user_id=?", (message.chat.id,))
    conn.commit()
    conn.close()
    bot.send_message(message.chat.id, "💳 Оплата прошла! Начислено 10 работ.")

# Запуск
init_db()
print("✅ БОТ В ЭФИРЕ!")
bot.infinity_polling()