
import os
import re
import sqlite3
from collections import Counter, defaultdict

from telegram import Update
from telegram.ext import (
    Application,
    MessageHandler,
    CommandHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "history.db")

# Format contoh:
# GAME 487 : B 2-0 3.00

PATTERN = re.compile(
    r"GAME\s*(\d+)\s*:\s*([BK])\s+(2-[01]|1-2|0-2)\s+[\d.]+",
    re.IGNORECASE
)

def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS games (
            game_id INTEGER PRIMARY KEY,
            result TEXT NOT NULL,
            score TEXT NOT NULL
        )
    """)
    return conn


def parse_history(text):
    found = []
    for match in PATTERN.finditer(text.upper()):
        game_id = int(match.group(1))
        result = match.group(2)
        score = match.group(3)
        found.append((game_id, result, score))
    return found


def save_games(games):
    conn = connect()
    added = 0

    for game_id, result, score in games:
        cur = conn.execute(
            "INSERT OR IGNORE INTO games VALUES (?, ?, ?)",
            (game_id, result, score)
        )
        added += cur.rowcount

    conn.commit()
    conn.close()
    return added


def get_history(limit=20):
    conn = connect()
    rows = conn.execute(
        "SELECT result, score FROM games ORDER BY game_id DESC LIMIT ?",
        (limit,)
    ).fetchall()
    conn.close()
    return list(reversed(rows))


def predict(history):
    results = [row[0] for row in history]

    if len(results) < 5:
        return None

    # Frekuensi keseluruhan
    counts = Counter(results)

    # Transisi Markov berdasarkan hasil terakhir
    last = results[-1]
    transitions = defaultdict(Counter)

    for a, b in zip(results[:-1], results[1:]):
        transitions[a][b] += 1

    markov = transitions[last]

    # Pola 2 hasil terakhir
    pattern_counts = Counter()
    recent_pattern = tuple(results[-2:])

    for i in range(len(results) - 2):
        if tuple(results[i:i+2]) == recent_pattern:
            pattern_counts[results[i+2]] += 1

    # Gabungan berbobot dengan smoothing
    scores = {"B": 1.0, "K": 1.0}

    total = sum(counts.values())
    for side in scores:
        scores[side] += 0.25 * counts[side] / total

    total_markov = sum(markov.values())
    if total_markov:
        for side in scores:
            scores[side] += 0.45 * markov[side] / total_markov

    total_pattern = sum(pattern_counts.values())
    if total_pattern:
        for side in scores:
            scores[side] += 0.30 * pattern_counts[side] / total_pattern

    total_score = sum(scores.values())
    prob_b = scores["B"] / total_score * 100
    prob_k = scores["K"] / total_score * 100

    prediction = "B — BESAR" if prob_b >= prob_k else "K — KECIL"

    return prediction, prob_b, prob_k


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "BK BO3 AI Predictor aktif.\n"
        "Teruskan pesan history GAME ke sini."
    )


async def handle_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    games = parse_history(update.message.text)

    if not games:
        return

    added = save_games(games)
    history = get_history(20)
    result = predict(history)

    if not result:
        await update.message.reply_text(
            f"History diterima: {added} GAME baru.\n"
            f"Data terkumpul: {len(history)}.\n"
            "Minimal 5 hasil diperlukan untuk prediksi."
        )
        return

    prediction, prob_b, prob_k = result

    await update.message.reply_text(
        f"✅ HISTORY DITERIMA\n"
        f"GAME baru: {added}\n"
        f"Data dianalisis: {len(history)}\n\n"
        f"🔮 PREDIKSI GAME BERIKUTNYA\n"
        f"{prediction}\n\n"
        f"Besar: {prob_b:.1f}%\n"
        f"Kecil: {prob_k:.1f}%\n\n"
        "Catatan: estimasi pola, bukan jaminan hasil."
    )


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history = get_history(20)
    results = [row[0] for row in history]
    counts = Counter(results)

    await update.message.reply_text(
        f"Total data: {len(history)}\n"
        f"Besar: {counts['B']}\n"
        f"Kecil: {counts['K']}"
    )


def main():
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN belum diatur")

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_history)
    )

    print("BK BO3 AI Predictor berjalan...")
    app.run_polling()


if __name__ == "__main__":
    main()
    
