import os
import re
import json
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler

def send_telegram(method, data):
    token = os.environ["BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"
    request = urllib.request.Request(
        url,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))

def redis(commands):
    url = os.environ["UPSTASH_REDIS_REST_URL"].rstrip("/")
    token = os.environ["UPSTASH_REDIS_REST_TOKEN"]

    request = urllib.request.Request(
        url + "/pipeline",
        data=json.dumps(commands).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        results = json.loads(response.read().decode("utf-8"))

    for item in results:
        if item.get("error"):
            raise Exception(item["error"])

    return [item.get("result") for item in results]

def analyze(history):
    if not history:
        return "Belum ada history untuk dianalisis."

    weights = {"B": 0, "K": 0}

    for index, item in enumerate(history):
        weights[item["result"]] += index + 1

    transitions = {
        "B": {"B": 0, "K": 0},
        "K": {"B": 0, "K": 0}
    }

    for previous, current in zip(history, history[1:]):
        transitions[previous["result"]][current["result"]] += 1

    total = weights["B"] + weights["K"]
    big = weights["B"] / total * 100
    small = weights["K"] / total * 100

    last = history[-1]["result"]
    row = transitions[last]
    count = row["B"] + row["K"]

    if count:
        next_big = row["B"] / count * 100
        next_small = row["K"] / count * 100
        big = big * 0.65 + next_big * 0.35
        small = small * 0.65 + next_small * 0.35

    total = big + small
    big = round(big / total * 100)
    small = 100 - big

    prediction = "BESAR (B)" if big >= small else "KECIL (K)"

    return (
        "🎯 PREDIKSI GAME BERIKUTNYA\n\n"
        f"🔵 BESAR (B): {big}%\n"
        f"🔴 KECIL (K): {small}%\n\n"
        f"📚 History dianalisis: {len(history)} GAME\n"
        f"📌 Hasil terakhir: {last}\n"
        f"🤖 Estimasi pola: {prediction}\n\n"
        "⚠️ Prediksi statistik, bukan jaminan hasil."
    )

def process_history(message, chat_id):
    pattern = re.compile(
        r"GAME\s*(\d+)\s*:\s*([BK])\s+(2-0|2-1|0-2|1-2)",
        re.IGNORECASE
    )

    matches = pattern.findall(message)

    if not matches:
        return None

    key = f"history:{chat_id}"
    added = 0

    for game_id, result, score in matches:
        result = result.upper()

        if result == "B" and score not in ("2-0", "2-1"):
            continue

        if result == "K" and score not in ("0-2", "1-2"):
            continue

        saved = redis([[
            "SET", f"seen:{chat_id}:{game_id}", "1", "NX"
        ]])[0]

        if saved == "OK":
            record = json.dumps({
                "id": int(game_id),
                "result": result,
                "score": score
            })

            redis([
                ["HSET", key, game_id, record],
                ["ZADD", key + ":ids", int(game_id), game_id],
                ["ZREMRANGEBYRANK", key + ":ids", 0, -21]
            ])

            added += 1

    ids = redis([[
        "ZREVRANGE", key + ":ids", 0, 19
    ]])[0] or []

    if not ids:
        return "Belum ada history GAME yang tersimpan."

    records = redis([
        ["HGET", key, game_id] for game_id in ids
    ])

    history = [
        json.loads(record)
        for record in reversed(records)
        if record
    ]

    if added == 0:
        return (
            "ℹ️ Semua GAME tersebut sudah pernah disimpan.\n\n"
            + analyze(history)
        )

    return (
        f"✅ {added} hasil baru disimpan.\n"
        f"📚 Total history: {len(history)} / 20\n\n"
        + analyze(history)
    )

class handler(BaseHTTPRequestHandler):

    def respond(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond(200, {
            "status": "Bot webhook aktif",
            "message": "Menunggu pesan Telegram"
        })

    def do_POST(self):
        try:
            secret = os.environ.get("WEBHOOK_SECRET", "")
            received_secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if secret and secret != received_secret:
                self.respond(403, {"error": "Secret tidak cocok"})
                return

            length = int(self.headers.get("Content-Length", 0))
            update = json.loads(self.rfile.read(length) or b"{}")

            message = (
                update.get("message")
                or update.get("edited_message")
                or update.get("channel_post")
            )

            if not message:
                self.respond(200, {"ok": True})
                return

            chat_id = message["chat"]["id"]
            text = message.get("text", "")

            if not text:
                reply = "Kirim history dalam bentuk teks, bukan foto."
            elif text.startswith("/start"):
                reply = (
                    "🤖 BOT DADUGO AKTIF!\n\n"
                    "Kirim atau teruskan history GAME ke sini.\n"
                    "Contoh:\n"
                    "GAME 487 : B 2-0 3.00"
                )
            else:
                try:
                    reply = process_history(text, chat_id)

                    if reply is None:
                        reply = (
                            "❌ Format tidak dikenali.\n\n"
                            "Contoh format:\n"
                            "GAME 487 : B 2-0 3.00"
                        )

                except Exception as error:
                    print("PROCESS ERROR:", repr(error))
                    reply = (
                        "⚠️ Pesan diterima, tetapi ada masalah "
                        "saat menyimpan atau menganalisis history. "
                        "Periksa Environment Variables Redis di Vercel."
                    )

            send_telegram("sendMessage", {
                "chat_id": chat_id,
                "text": reply
            })

            self.respond(200, {"ok": True})

        except Exception as error:
            print("WEBHOOK ERROR:", repr(error))
            self.respond(200, {"ok": False, "error": str(error)})
