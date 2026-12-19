import os
import re
import json
import urllib.request
from http.server import BaseHTTPRequestHandler
import psycopg

BOT_TOKEN = os.environ["BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]

def telegram_send(chat_id, message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = json.dumps({
        "chat_id": chat_id,
        "text": message
    }).encode()
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"}
    )
    urllib.request.urlopen(req, timeout=10).read()

def init_db(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS game_history (
            chat_id BIGINT NOT NULL,
            game_id BIGINT NOT NULL,
            result TEXT NOT NULL,
            score TEXT NOT NULL,
            PRIMARY KEY (chat_id, game_id)
        )
    """)

def parse_games(message):
    pattern = re.compile(
        r"GAME\s*(\d+)\s*:\s*([BK])\s+([0-2]-[0-2])(?:\s+[\d.]+)?",
        re.IGNORECASE
    )
    return [
        (int(m.group(1)), m.group(2).upper(), m.group(3))
        for m in pattern.finditer(message)
    ]

def make_prediction(results):
    if not results:
        return "Belum ada history yang cukup untuk dianalisis."

    # Bobot lebih besar untuk hasil yang lebih baru
    b_score = 0.0
    k_score = 0.0
    for i, result in enumerate(results):
        weight = i + 1
        if result == "B":
            b_score += weight
        else:
            k_score += weight

    total = b_score + k_score
    b_pct = round(b_score / total * 100)
    k_pct = 100 - b_pct

    # Pola perpindahan dari hasil terakhir
    last = results[-1]
    transitions = [0, 0]  # B, K
    for a, nxt in zip(results, results[1:]):
        if a == last:
            transitions[0 if nxt == "B" else 1] += 1

    if sum(transitions):
        trans_total = sum(transitions)
        trans_b = transitions[0] / trans_total
        trans_k = transitions[1] / trans_total
        b_pct = round(0.7 * b_pct + 0.3 * trans_b * 100)
        k_pct = 100 - b_pct

    prediction = "BESAR (B)" if b_pct >= k_pct else "KECIL (K)"
    confidence = max(b_pct, k_pct)

    return (
        f"🤖 ANALISIS AI POLA\n"
        f"📊 Data dianalisis: {len(results)} hasil terakhir\n\n"
        f"🔵 Besar (B): {b_pct}%\n"
        f"🟠 Kecil (K): {k_pct}%\n\n"
        f"🎯 Estimasi berikutnya: {prediction}\n"
        f"📈 Skor kecenderungan: {confidence}%\n\n"
        f"⚠️ Ini estimasi statistik, bukan jaminan. "
        f"Hasil acak tidak bisa dipastikan."
    )

class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
            self.send_response(403)
            self.end_headers()
            return

        length = int(self.headers.get("Content-Length", 0))
        update = json.loads(self.rfile.read(length) or b"{}")
        msg = update.get("message") or update.get("edited_message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        text = msg.get("text", "")

        if chat_id and text:
            games = parse_games(text)
            if games:
                with psycopg.connect(DATABASE_URL) as conn:
                    init_db(conn)
                    added = 0
                    for game_id, result, score in games:
                        cur = conn.execute("""
                            INSERT INTO game_history
                            (chat_id, game_id, result, score)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT DO NOTHING
                        """, (chat_id, game_id, result, score))
                        added += cur.rowcount

                    rows = conn.execute("""
                        SELECT result FROM game_history
                        WHERE chat_id = %s
                        ORDER BY game_id DESC
                        LIMIT 20
                    """, (chat_id,)).fetchall()

                    results = [r[0] for r in reversed(rows)]

                if added:
                    reply = (
                        f"✅ History masuk: {added} data baru\n"
                        f"📚 Tersimpan: {len(results)} hasil terakhir\n\n"
                        + make_prediction(results)
                    )
                else:
                    reply = "ℹ️ History ini sudah pernah masuk. Tidak ditambahkan ulang."

                telegram_send(chat_id, reply)

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot webhook aktif.")
