import os
import re
import json
import urllib.request
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ["BOT_TOKEN"]
REDIS_URL = os.environ["UPSTASH_REDIS_REST_URL"].rstrip("/")
REDIS_TOKEN = os.environ["UPSTASH_REDIS_REST_TOKEN"]
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

def redis(commands):
    req = urllib.request.Request(
        REDIS_URL + "/pipeline",
        data=json.dumps(commands).encode(),
        headers={
            "Authorization": "Bearer " + REDIS_TOKEN,
            "Content-Type": "application/json"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        result = json.loads(r.read().decode())
    for item in result:
        if "error" in item:
            raise Exception(item["error"])
    return [x.get("result") for x in result]

def telegram(method, data):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())

def predict(history):
    if not history:
        return "Belum cukup data."

    # Hasil terbaru diberi bobot lebih besar
    weights = {"B": 0.0, "K": 0.0}
    for i, item in enumerate(history):
        weights[item["result"]] += i + 1

    total = weights["B"] + weights["K"]
    b = weights["B"] / total * 100
    k = weights["K"] / total * 100

    # Analisis perpindahan hasil
    trans = {"B": {"B": 0, "K": 0},
             "K": {"B": 0, "K": 0}}

    for a, nxt in zip(history, history[1:]):
        trans[a["result"]][nxt["result"]] += 1

    last = history[-1]["result"]
    row = trans[last]
    count = row["B"] + row["K"]

    if count:
        next_b = row["B"] / count * 100
        next_k = row["K"] / count * 100
        b = b * 0.65 + next_b * 0.35
        k = k * 0.65 + next_k * 0.35

    total = b + k
    b = round(b / total * 100)
    k = 100 - b

    choice = "BESAR (B)" if b >= k else "KECIL (K)"

    return (
        f"🎯 PREDIKSI GAME BERIKUTNYA\n\n"
        f"🔵 BESAR (B): {b}%\n"
        f"🔴 KECIL (K): {k}%\n\n"
        f"📊 Data dianalisis: {len(history)} GAME\n"
        f"📌 Hasil terakhir: {last}\n"
        f"🤖 Estimasi pola: {choice}\n\n"
        f"⚠️ Ini estimasi statistik, bukan jaminan hasil."
    )

def process(text, chat_id):
    pattern = re.compile(
        r"GAME\s*(\d+)\s*:\s*([BK])\s+(2-0|2-1|0-2|1-2)",
        re.I
    )

    matches = pattern.findall(text)
    if not matches:
        return None

    key = f"history:{chat_id}"
    added = 0

    for game_id, result, score in matches:
        result = result.upper()

        if (result == "B" and score not in ("2-0", "2-1")):
            continue
        if (result == "K" and score not in ("0-2", "1-2")):
            continue

        record = json.dumps({
            "id": int(game_id),
            "result": result,
            "score": score
        })

        # Cegah GAME ID yang sama tercatat dua kali
        saved = redis([[
            "SET", f"seen:{chat_id}:{game_id}", "1", "NX"
        ]])[0]

        if saved == "OK":
            redis([
                ["HSET", key, game_id, record],
                ["ZADD", key + ":ids", int(game_id), game_id],
                ["ZREMRANGEBYRANK", key + ":ids", 0, -21]
            ])
            added += 1

    ids = redis([["ZREVRANGE", key + ":ids", 0, 19]])[0] or []
    if not ids:
        return "Belum ada history yang tersimpan."

    commands = [["HGET", key, game_id] for game_id in ids]
    records = redis(commands)
    history = [
        json.loads(x) for x in reversed(records) if x
    ]

    if added == 0:
        return "ℹ️ History tersebut sudah pernah tercatat."

    return (
        f"✅ {added} hasil baru tersimpan.\n"
        f"📚 Total history: {len(history)} / 20\n\n"
        + predict(history)
    )

class handler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_json(200, {"status": "Bot webhook aktif"})

    def do_POST(self):
        try:
            if WEBHOOK_SECRET:
                secret = self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token", ""
                )
                if secret != WEBHOOK_SECRET:
                    return self.send_json(403, {"error": "Forbidden"})

            length = int(self.headers.get("Content-Length", 0))
            update = json.loads(self.rfile.read(length) or b"{}")

            message = update.get("message") or update.get("channel_post")
            if message:
                text = message.get("text", "")
                chat_id = message["chat"]["id"]

                if text:
                    reply = process(text, chat_id)
                    if reply:
                        telegram("sendMessage", {
                            "chat_id": chat_id,
                            "text": reply
                        })

            self.send_json(200, {"ok": True})

        except Exception as e:
            print("ERROR:", str(e))
            self.send_json(200, {"ok": False, "error": str(e)})
            
