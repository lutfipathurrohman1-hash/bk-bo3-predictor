import os
import re
import json
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler


BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MAX_GAMES = 20

GAME_PATTERN = re.compile(
    r"GAME\s*(\d+)\s*:\s*([BK])\s+(?:2-0|2-1|0-2|1-2)",
    re.IGNORECASE
)


def send_telegram(chat_id, message):
    if not BOT_TOKEN:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    payload = {
        "chat_id": chat_id,
        "text": message
    }

    data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        urllib.request.urlopen(request, timeout=15)
    except Exception as error:
        print("Telegram error:", error)


def parse_history(message):
    """
    Ambil hasil B/K berdasarkan nomor GAME.
    Odds dan teks tambahan diabaikan.
    """

    games = {}

    for match in GAME_PATTERN.finditer(message):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        games[game_id] = result

    ordered = sorted(games.items(), key=lambda x: x[0])

    return ordered[-MAX_GAMES:]


def basic_probability(sequence):
    """
    Bayesian smoothing agar sampel kecil
    tidak menghasilkan persentase ekstrem.
    """

    if not sequence:
        return 0.5

    b = sequence.count("B")
    k = sequence.count("K")

    return (b + 1) / (b + k + 2)


def weighted_probability(sequence):
    """
    Hasil terbaru mendapatkan bobot lebih besar.
    """

    if not sequence:
        return 0.5

    b_weight = 0
    k_weight = 0

    for index, result in enumerate(sequence, start=1):
        if result == "B":
            b_weight += index
        else:
            k_weight += index

    total = b_weight + k_weight

    return (b_weight + 2) / (total + 4)


def recent_probability(sequence, window):
    recent = sequence[-window:]
    return basic_probability(recent)


def markov_probability(sequence, order, base):
    """
    Markov orde 1, 2, atau 3.
    Menggunakan konteks hasil terakhir.
    """

    if len(sequence) <= order:
        return base, 0

    context = tuple(sequence[-order:])

    b_count = 0
    k_count = 0

    for i in range(order, len(sequence)):
        previous = tuple(sequence[i-order:i])

        if previous == context:
            if sequence[i] == "B":
                b_count += 1
            else:
                k_count += 1

    total = b_count + k_count

    # Bayesian smoothing dengan prior dari frekuensi umum.
    probability = (
        b_count + (base * 4)
    ) / (total + 4)

    return probability, total


def ngram_probability(sequence, base):
    """
    Mencari pola terakhir sepanjang 2 sampai 5 hasil.
    Menggabungkan pola yang ditemukan.
    """

    probabilities = []
    supports = []

    for order in range(2, 6):
        probability, support = markov_probability(
            sequence, order, base
        )

        if support >= 1:
            probabilities.append(probability)
            supports.append(support)

    if not probabilities:
        return base

    # Pola dengan sampel lebih banyak diberi bobot lebih besar.
    total_weight = sum(supports)

    return sum(
        p * weight
        for p, weight in zip(probabilities, supports)
    ) / total_weight


def get_components(sequence):
    base = basic_probability(sequence)

    markov1, support1 = markov_probability(sequence, 1, base)
    markov2, support2 = markov_probability(sequence, 2, base)
    markov3, support3 = markov_probability(sequence, 3, base)

    return {
        "overall": base,
        "weighted": weighted_probability(sequence),
        "last10": recent_probability(sequence, 10),
        "last5": recent_probability(sequence, 5),
        "markov1": markov1,
        "markov2": markov2,
        "markov3": markov3,
        "ngram": ngram_probability(sequence, base)
    }


def backtest_weights(sequence):
    """
    Mengukur Brier Score setiap metode
    menggunakan prediksi pada data sebelumnya.

    Bobot disesuaikan berdasarkan hasil pengujian,
    dengan prior agar sampel kecil tidak mendominasi.
    """

    errors = {
        name: []
        for name in get_components(sequence)
    }

    for i in range(8, len(sequence)):
        past = sequence[:i]
        actual = 1 if sequence[i] == "B" else 0

        predictions = get_components(past)

        for name, probability in predictions.items():
            error = (probability - actual) ** 2
            errors[name].append(error)

    weights = {}

    for name, values in errors.items():
        # Prior 8 sampel dengan Brier Score 0.25.
        average_error = (
            sum(values) + (8 * 0.25)
        ) / (len(values) + 8)

        weights[name] = 1 / (0.15 + average_error)

    total = sum(weights.values())

    return {
        name: weight / total
        for name, weight in weights.items()
    }


def analyze(games):
    sequence = [result for game_id, result in games]

    components = get_components(sequence)
    weights = backtest_weights(sequence)

    # Gabungkan seluruh metode menjadi satu estimasi.
    final_probability = sum(
        components[name] * weights[name]
        for name in components
    )

    # Satu prediksi akhir.
    prediction = (
        "BESAR (B)"
        if final_probability >= 0.5
        else "KECIL (K)"
    )

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    last_result = sequence[-1]
    streak = 0

    for result in reversed(sequence):
        if result == last_result:
            streak += 1
        else:
            break

    last10 = sequence[-10:]

    # Kualitas sinyal berdasarkan jarak estimasi dari 50%.
    confidence_gap = abs(final_probability - 0.5) * 200

    if confidence_gap >= 25:
        signal = "KUAT"
    elif confidence_gap >= 12:
        signal = "SEDANG"
    else:
        signal = "LEMAH"

    b_percent = round(final_probability * 100)
    k_percent = 100 - b_percent

    # Tampilkan metode dan persentasenya.
    def percent(value):
        return f"{value * 100:.1f}%"

    report = (
        "🤖 ANALISIS DADUGO\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"🎯 PREDIKSI BERIKUTNYA: {prediction}\n\n"
        f"🔵 BESAR (B): {b_percent}%\n"
        f"🔴 KECIL (K): {k_percent}%\n\n"
        "📊 ANALISIS HISTORY\n"
        f"Total GAME: {len(games)}\n"
        f"BESAR: {b_count} kali\n"
        f"KECIL: {k_count} kali\n\n"
        "🧠 ANALISIS POLA\n"
        f"Frekuensi B/K: {percent(components['overall'])} / "
        f"{percent(1-components['overall'])}\n"
        f"Bobot terbaru: {percent(components['weighted'])} / "
        f"{percent(1-components['weighted'])}\n"
        f"10 terakhir: {percent(components['last10'])} / "
        f"{percent(1-components['last10'])}\n"
        f"5 terakhir: {percent(components['last5'])} / "
        f"{percent(1-components['last5'])}\n\n"
        "🔬 MARKOV CHAIN\n"
        f"Markov orde 1: {percent(components['markov1'])} / "
        f"{percent(1-components['markov1'])}\n"
        f"Markov orde 2: {percent(components['markov2'])} / "
        f"{percent(1-components['markov2'])}\n"
        f"Markov orde 3: {percent(components['markov3'])} / "
        f"{percent(1-components['markov3'])}\n"
        f"N-gram: {percent(components['ngram'])} / "
        f"{percent(1-components['ngram'])}\n\n"
        "⚙️ BACKTESTING\n"
        f"Bobot adaptif: {percent(weights['markov1'])} Markov 1, "
        f"{percent(weights['markov2'])} Markov 2, "
        f"{percent(weights['markov3'])} Markov 3\n"
        f"Kualitas sinyal: {signal}\n\n"
        f"🔥 Streak terakhir: {last_result} x{streak}\n"
        "Urutan 10 terakhir:\n"
        f"{' - '.join(last10)}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⚠️ Estimasi statistik dari history, bukan jaminan "
        "hasil berikutnya. Hasil acak bisa tidak mengikuti pola."
    )

    return report


def process_message(message):
    games = parse_history(message)

    if not games:
        return (
            "❌ History tidak terbaca.\n\n"
            "Gunakan format:\n"
            "GAME 573 : B 2-0 31.14\n"
            "GAME 574 : K 2-1 7.20"
        )

    if len(games) < 5:
        return (
            f"⚠️ Baru {len(games)} GAME berhasil dibaca.\n"
            "Kirim minimal 5 GAME agar analisis bisa berjalan."
        )

    return (
        f"✅ {len(games)} GAME berhasil dibaca.\n\n"
        + analyze(games)
    )


class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()

        self.wfile.write(
            json.dumps({
                "status": "Bot webhook aktif",
                "database": False
            }).encode()
        )

    def do_POST(self):
        try:
            if WEBHOOK_SECRET:
                received_secret = self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token", ""
                )

                if received_secret != WEBHOOK_SECRET:
                    self.send_response(403)
                    self.end_headers()
                    return

            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)

            update = json.loads(body.decode("utf-8"))

            message = update.get("message", {})
            chat = message.get("chat", {})
            chat_id = chat.get("id")

            text = message.get("text") or message.get("caption") or ""

            if chat_id and text:
                if text.strip().startswith("/start"):
                    reply = (
                        "🤖 DADUGO AKTIF!\n\n"
                        "Kirim history GAME B/K kamu.\n"
                        "Saya akan membaca maksimal 20 GAME "
                        "dan memberikan satu prediksi B atau K."
                    )
                else:
                    reply = process_message(text)

                send_telegram(chat_id, reply)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        except Exception as error:
            print("Webhook error:", repr(error))

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            
