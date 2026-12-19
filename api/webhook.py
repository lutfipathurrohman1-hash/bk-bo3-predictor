import os
import re
import json
import urllib.request
from http.server import BaseHTTPRequestHandler

import psycopg


def telegram_send(chat_id, message):
    token = os.environ["BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    payload = json.dumps({
        "chat_id": chat_id,
        "text": message
    }).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram gagal mengirim pesan")


def parse_games(text):
    pattern = re.compile(
        r"GAME\s*#?(\d+)\s*:\s*([BK])\s+(2-0|2-1|0-2|1-2)",
        re.IGNORECASE
    )

    games = []

    for match in pattern.finditer(text):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        score = match.group(3)

        if result == "B" and score not in ("2-0", "2-1"):
            continue

        if result == "K" and score not in ("0-2", "1-2"):
            continue

        games.append((game_id, result, score))

    return games


def analyze(results):
    if not results:
        return "Belum ada history untuk dianalisis."

    b_weight = 0
    k_weight = 0

    for index, result in enumerate(results):
        weight = index + 1

        if result == "B":
            b_weight += weight
        else:
            k_weight += weight

    total = b_weight + k_weight
    b_percent = b_weight / total
    k_percent = k_weight / total

    # Analisis perpindahan hasil sebelumnya
    last_result = results[-1]
    next_b = 0
    next_k = 0

    for i in range(len(results) - 1):
        if results[i] == last_result:
            if results[i + 1] == "B":
                next_b += 1
            else:
                next_k += 1

    transition_total = next_b + next_k

    if transition_total >= 2:
        transition_b = next_b / transition_total
        transition_k = next_k / transition_total

        b_percent = (b_percent * 0.7) + (transition_b * 0.3)
        k_percent = 1 - b_percent

    b_display = round(b_percent * 100)
    k_display = 100 - b_display

    prediction = (
        "BESAR (B)" if b_display >= k_display
        else "KECIL (K)"
    )

    return (
        "🤖 ANALISIS POLA STATISTIK\n\n"
        f"🔵 Besar (B): {b_display}%\n"
        f"🟠 Kecil (K): {k_display}%\n\n"
        f"🎯 Kecenderungan berikutnya: {prediction}\n"
        f"📚 Data dianalisis: {len(results)} history\n"
        f"🔎 Hasil terakhir: {last_result}\n\n"
        "⚠️ Ini estimasi statistik, bukan kepastian hasil."
    )


def save_and_analyze(chat_id, games):
    database_url = os.environ["DATABASE_URL"]

    with psycopg.connect(database_url) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS game_history (
                chat_id BIGINT NOT NULL,
                game_id BIGINT NOT NULL,
                result TEXT NOT NULL,
                score TEXT NOT NULL,
                PRIMARY KEY (chat_id, game_id)
            )
        """)

        added = 0

        for game_id, result, score in games:
            cursor = conn.execute("""
                INSERT INTO game_history
                    (chat_id, game_id, result, score)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (chat_id, game_id) DO NOTHING
            """, (chat_id, game_id, result, score))

            added += cursor.rowcount

        # Simpan hanya 20 GAME terbaru untuk setiap chat
        conn.execute("""
            DELETE FROM game_history
            WHERE chat_id = %s
            AND game_id NOT IN (
                SELECT game_id
                FROM game_history
                WHERE chat_id = %s
                ORDER BY game_id DESC
                LIMIT 20
            )
        """, (chat_id, chat_id))

        rows = conn.execute("""
            SELECT result
            FROM game_history
            WHERE chat_id = %s
            ORDER BY game_id DESC
            LIMIT 20
        """, (chat_id,)).fetchall()

        results = [row[0] for row in reversed(rows)]

    return added, results


class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Telegram bot webhook is active")

    def do_POST(self):
        secret = os.environ.get("WEBHOOK_SECRET", "")

        if not secret:
            self.send_response(500)
            self.end_headers()
            return

        if self.headers.get(
            "X-Telegram-Bot-Api-Secret-Token"
        ) != secret:
            self.send_response(403)
            self.end_headers()
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 1000000:
                self.send_response(400)
                self.end_headers()
                return

            body = self.rfile.read(length)
            update = json.loads(body.decode("utf-8"))

            message = (
                update.get("message")
                or update.get("edited_message")
                or {}
            )

            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            text = message.get("text", "")

            if chat_id and text:
                games = parse_games(text)

                if games:
                    added, results = save_and_analyze(
                        chat_id, games
                    )

                    if added > 0:
                        reply = (
                            f"✅ History baru diterima: {added}\n"
                            f"📚 History tersimpan: {len(results)}\n\n"
                            + analyze(results)
                        )
                    else:
                        reply = (
                            "ℹ️ History tersebut sudah pernah "
                            "dimasukkan.\n\n"
                            + analyze(results)
                        )

                    telegram_send(chat_id, reply)

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        except Exception:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"Internal error")
