import os
import re
import json
import urllib.request
from http.server import BaseHTTPRequestHandler


def telegram(method, data):
    token = os.environ["BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"

    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def parse_history(message):
    pattern = re.compile(
        r"GAME\s*(\d+)\s*:\s*([BK])\s+(2-0|2-1|0-2|1-2)",
        re.IGNORECASE
    )

    games = {}

    for game_id, result, score in pattern.findall(message):
        result = result.upper()

        if result == "B" and score not in ("2-0", "2-1"):
            continue

        if result == "K" and score not in ("0-2", "1-2"):
            continue

        games[int(game_id)] = {
            "id": int(game_id),
            "result": result,
            "score": score
        }

    # Urutkan GAME dari nomor terkecil ke terbesar
    return [games[key] for key in sorted(games)][-20:]


def percentage(sequence):
    if not sequence:
        return 50, 50

    big = sequence.count("B")
    small = sequence.count("K")
    total = big + small

    return big / total * 100, small / total * 100


def weighted_frequency(sequence):
    big = 0
    small = 0

    for index, result in enumerate(sequence):
        weight = index + 1

        if result == "B":
            big += weight
        else:
            small += weight

    total = big + small

    if total == 0:
        return 50, 50

    return big / total * 100, small / total * 100


def transition_analysis(sequence):
    if len(sequence) < 2:
        return 50, 50

    last = sequence[-1]
    big = 1
    small = 1

    for previous, current in zip(sequence, sequence[1:]):
        if previous == last:
            if current == "B":
                big += 1
            else:
                small += 1

    total = big + small
    return big / total * 100, small / total * 100


def analyze(games):
    sequence = [game["result"] for game in games]
    total = len(sequence)

    if total == 0:
        return "Belum ada history yang bisa dianalisis."

    # Analisis frekuensi keseluruhan
    all_b, all_k = percentage(sequence)

    # Analisis bobot hasil terbaru
    weighted_b, weighted_k = weighted_frequency(sequence)

    # Analisis 10 dan 5 hasil terbaru
    last10 = sequence[-10:]
    last5 = sequence[-5:]

    recent10_b, recent10_k = percentage(last10)
    recent5_b, recent5_k = percentage(last5)

    # Analisis perpindahan hasil
    markov_b, markov_k = transition_analysis(sequence)

    # Gabungan beberapa metode
    big = (
        weighted_b * 0.40
        + recent10_b * 0.25
        + recent5_b * 0.15
        + markov_b * 0.20
    )

    small = (
        weighted_k * 0.40
        + recent10_k * 0.25
        + recent5_k * 0.15
        + markov_k * 0.20
    )

    total_score = big + small
    big = round(big / total_score * 100)
    small = 100 - big

    prediction = "BESAR (B)" if big >= small else "KECIL (K)"

    # Menghitung streak terakhir
    last_result = sequence[-1]
    streak = 0

    for result in reversed(sequence):
        if result == last_result:
            streak += 1
        else:
            break

    # Rincian frekuensi
    count_b = sequence.count("B")
    count_k = sequence.count("K")

    # Ringkasan urutan terbaru
    recent_sequence = " - ".join(sequence[-10:])

    return (
        "🤖 ANALISIS DADUGO\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"🎯 PREDIKSI BERIKUTNYA: {prediction}\n\n"
        f"🔵 BESAR (B): {big}%\n"
        f"🔴 KECIL (K): {small}%\n\n"
        "📊 ANALISIS HISTORY\n"
        f"Total GAME: {total}\n"
        f"BESAR: {count_b} kali\n"
        f"KECIL: {count_k} kali\n\n"
        "🧠 ANALISIS POLA\n"
        f"Frekuensi B/K: {round(all_b)}% / {round(all_k)}%\n"
        f"Bobot terbaru: {round(weighted_b)}% / {round(weighted_k)}%\n"
        f"10 terakhir: {round(recent10_b)}% / {round(recent10_k)}%\n"
        f"5 terakhir: {round(recent5_b)}% / {round(recent5_k)}%\n"
        f"Transisi pola: {round(markov_b)}% / {round(markov_k)}%\n\n"
        f"🔥 Streak terakhir: {last_result} x{streak}\n"
        f"Urutan 10 terakhir:\n{recent_sequence}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⚠️ Estimasi berdasarkan pola historis, "
        "bukan jaminan hasil acak."
    )


def process_message(message):
    games = parse_history(message)

    if not games:
        return (
            "❌ History tidak ditemukan.\n\n"
            "Contoh format:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 488 : K 0-2 2.50\n\n"
            "Kirim maksimal 20 GAME dalam satu pesan."
        )

    return (
        f"✅ {len(games)} GAME berhasil dibaca.\n\n"
        + analyze(games)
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
            "status": "Bot Dadugo aktif",
            "storage": "Tidak menggunakan database"
        })

    def do_POST(self):
        try:
            secret = os.environ.get("WEBHOOK_SECRET", "")
            received = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if secret and secret != received:
                self.respond(403, {"error": "Secret tidak cocok"})
                return

            length = int(self.headers.get("Content-Length", 0))
            update = json.loads(
                self.rfile.read(length) or b"{}"
            )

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

            if text.startswith("/start"):
                reply = (
                    "🤖 BOT DADUGO AKTIF!\n\n"
                    "Kirim 20 history GAME terbaru sekaligus.\n"
                    "Bot akan langsung menganalisis dan "
                    "memberikan estimasi B/K."
                )

            elif text:
                reply = process_message(text)

            else:
                reply = "Kirim history dalam bentuk teks."

            telegram("sendMessage", {
                "chat_id": chat_id,
                "text": reply
            })

            self.respond(200, {"ok": True})

        except Exception as error:
            print("WEBHOOK ERROR:", repr(error))
            self.respond(200, {"ok": False, "error": str(error)})
            
