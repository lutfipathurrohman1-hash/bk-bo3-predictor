import os
import re
import json
import urllib.request
from http.server import BaseHTTPRequestHandler
import psycopg


def send_telegram(chat_id, message):
    token = os.environ["BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    data = json.dumps({
        "chat_id": chat_id,
        "text": message
    }).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"}
    )

    urllib.request.urlopen(request, timeout=10)


def parse_games(text):
    pattern = r"GAME\s*(\d+)\s*:\s*([BK])\s+([0-2]-[0-2])"
    matches = re.findall(pattern, text, re.IGNORECASE)

    return [
        (int(game_id), result.upper(), score)
        for game_id, result, score in matches
    ]


def predict(results):
    if not results:
        return "Belum ada data untuk dianalisis."

    b = 0
    k = 0

    for index, result in enumerate(results):
        weight = index + 1
        if result == "B":
            b += weight
        else:
            k += weight

    total = b + k
    b_percent = round(b / total * 100)
    k_percent = 100 - b_percent

    prediction = "BESAR (B)" if b_percent >= k_percent else "KECIL (K)"

    return (
        "🤖 ANALISIS POLA\n\n"
        f"🔵 Besar: {b_percent}%\n"
        f"🟠 Kecil: {k_percent}%\n\n"
        f"🎯 Prediksi: {prediction}\n"
        f"📊 Data: {len(results)} hasil terakhir\n\n"
        "⚠️ Prediksi statistik, bukan jaminan hasil."
    )


class Handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"BOT AKTIF")

    def do_POST(self):
        secret = os.environ.get("WEBHOOK_SECRET", "")

        if self.headers.get(
            "X-Telegram-Bot-Api-Secret-Token"
        ) != secret:
            self.send_response(403)
            self.end_headers()
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
            update = json.loads(self.rfile.read(length) or b"{}")

            message = update.get("message") or {}
            chat_id = (message.get("chat") or {}).get("id")
            text = message.get("text", "")

            if chat_id and text:
                games = parse_games(text)

                if games:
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
                                ON CONFLICT DO NOTHING
                            """, (chat_id, game_id, result, score))

                            added += cursor.rowcount

                        rows = conn.execute("""
                            SELECT result
                            FROM game_history
                            WHERE chat_id = %s
                            ORDER BY game_id DESC
                            LIMIT 20
                        """, (chat_id,)).fetchall()

                        results = [row[0] for row in reversed(rows)]

                    if added:
                        reply = (
                            f"✅ {added} history baru diterima\n\n"
                            + predict(results)
                        )
                    else:
                        reply = "History tersebut sudah pernah diterima."

                    send_telegram(chat_id, reply)

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        except Exception:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"ERROR")


handler = Handler
