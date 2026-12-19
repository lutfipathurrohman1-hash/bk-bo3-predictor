import os
import re
import json
import math
import random
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler


BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MAX_GAMES = 20

GAME_PATTERN = re.compile(
    r"GAME\s*(\d+)\s*:\s*([BK])\s+\d+\s*-\s*\d+",
    re.IGNORECASE
)


# ==========================================
# 1. BACA HISTORY
# ==========================================

def parse_history(message):
    games = {}

    for match in GAME_PATTERN.finditer(message):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        games[game_id] = result

    ordered = sorted(games.items(), key=lambda x: x[0])

    return ordered[-MAX_GAMES:]


# ==========================================
# 2. PROBABILITAS DASAR
# ==========================================

def base_probability(sequence):
    if not sequence:
        return 0.5

    b = sequence.count("B")
    k = sequence.count("K")

    return (b + 1) / (len(sequence) + 2)


def weighted_probability(sequence):
    if not sequence:
        return 0.5

    b_weight = 0
    total_weight = 0

    for i, result in enumerate(sequence, start=1):
        total_weight += i

        if result == "B":
            b_weight += i

    return (b_weight + 2) / (total_weight + 4)


def recent_probability(sequence, window):
    return base_probability(sequence[-window:])


# ==========================================
# 3. MARKOV ORDE 1-10
# ==========================================

def markov_probability(sequence, order, base):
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

    support = b_count + k_count

    # Orde tinggi tidak dipercaya jika sampel terlalu sedikit.
    if support == 0:
        return base, 0

    # Semakin tinggi orde, semakin kuat penyusutan ke frekuensi dasar.
    prior_strength = 4 + (order * 1.5)

    probability = (
        b_count + base * prior_strength
    ) / (
        support + prior_strength
    )

    return probability, support


# ==========================================
# 4. DETEKSI POLA SIKLUS
# ==========================================

def cycle_probability(sequence, base):
    results = []

    for period in range(2, 11):
        if len(sequence) <= period:
            continue

        context = tuple(sequence[-period:])

        b_count = 0
        k_count = 0

        for i in range(period, len(sequence)):
            if tuple(sequence[i-period:i]) == context:
                if sequence[i] == "B":
                    b_count += 1
                else:
                    k_count += 1

        support = b_count + k_count

        if support >= 2:
            p = (b_count + base * 5) / (support + 5)
            results.append((p, support))

    if not results:
        return base, 0

    total_support = sum(s for p, s in results)

    probability = sum(
        p * s for p, s in results
    ) / total_support

    return probability, total_support


# ==========================================
# 5. SEMUA MODEL PREDIKSI
# ==========================================

def get_components(sequence):
    base = base_probability(sequence)

    components = {
        "frequency": base,
        "weighted": weighted_probability(sequence),
        "last5": recent_probability(sequence, 5),
        "last10": recent_probability(sequence, 10),
    }

    supports = {}

    for order in range(1, 11):
        probability, support = markov_probability(
            sequence, order, base
        )

        name = f"markov{order}"

        components[name] = probability
        supports[name] = support

    cycle, cycle_support = cycle_probability(sequence, base)

    components["cycle"] = cycle
    supports["cycle"] = cycle_support

    return components, supports


# ==========================================
# 6. WALK-FORWARD BACKTESTING
# ==========================================

def calculate_model_weights(sequence):
    errors = {
        name: []
        for name in get_components(sequence)[0]
    }

    # Prediksi hanya memakai data yang tersedia sebelumnya.
    for i in range(8, len(sequence)):
        past = sequence[:i]

        predictions, supports = get_components(past)

        actual = 1 if sequence[i] == "B" else 0

        for name, probability in predictions.items():
            error = (probability - actual) ** 2
            errors[name].append(error)

    weights = {}

    for name, values in errors.items():
        # Prior untuk mengurangi overfitting pada sampel kecil.
        average_error = (
            sum(values) + 8 * 0.25
        ) / (
            len(values) + 8
        )

        weights[name] = 1 / (0.15 + average_error)

    total = sum(weights.values())

    return {
        name: weight / total
        for name, weight in weights.items()
    }


# ==========================================
# 7. RNG / ENTROPY ANALYZER
# ==========================================

def calculate_entropy(sequence):
    if not sequence:
        return 0

    counts = Counter(sequence)
    entropy = 0

    for count in counts.values():
        p = count / len(sequence)
        entropy -= p * math.log2(p)

    return entropy


def calculate_runs(sequence):
    if not sequence:
        return 0

    runs = 1

    for i in range(1, len(sequence)):
        if sequence[i] != sequence[i-1]:
            runs += 1

    return runs


def maximum_streak(sequence):
    if not sequence:
        return 0

    maximum = 1
    current = 1

    for i in range(1, len(sequence)):
        if sequence[i] == sequence[i-1]:
            current += 1
        else:
            current = 1

        maximum = max(maximum, current)

    return maximum


def monte_carlo_rng(sequence, simulations=300):
    """
    Membandingkan jumlah pergantian dan streak
    dengan urutan acak yang memiliki frekuensi B/K sama.

    Ini bukan alat untuk mengetahui seed atau membobol RNG.
    """

    if len(sequence) < 5:
        return None, None

    observed_runs = calculate_runs(sequence)
    observed_streak = maximum_streak(sequence)

    rng = random.Random(42)

    shuffled = list(sequence)
    run_matches = 0
    streak_matches = 0

    for _ in range(simulations):
        sample = shuffled[:]
        rng.shuffle(sample)

        if calculate_runs(sample) <= observed_runs:
            run_matches += 1

        if maximum_streak(sample) >= observed_streak:
            streak_matches += 1

    return (
        run_matches / simulations,
        streak_matches / simulations
    )


# ==========================================
# 8. AUTOCORRELATION
# ==========================================

def autocorrelation(sequence, lag):
    if len(sequence) <= lag + 2:
        return 0

    values = [1 if x == "B" else 0 for x in sequence]

    left = values[:-lag]
    right = values[lag:]

    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)

    numerator = sum(
        (a - mean_left) * (b - mean_right)
        for a, b in zip(left, right)
    )

    denominator_left = sum(
        (a - mean_left) ** 2 for a in left
    )

    denominator_right = sum(
        (b - mean_right) ** 2 for b in right
    )

    denominator = math.sqrt(
        denominator_left * denominator_right
    )

    if denominator == 0:
        return 0

    return numerator / denominator


# ==========================================
# 9. ANALISIS PERUBAHAN POLA
# ==========================================

def regime_analysis(sequence):
    if len(sequence) < 10:
        return "Data belum cukup"

    previous = sequence[-10:-5]
    recent = sequence[-5:]

    previous_rate = previous.count("B") / len(previous)
    recent_rate = recent.count("B") / len(recent)

    difference = abs(recent_rate - previous_rate)

    if difference >= 0.6:
        return "Perubahan pola cukup besar"

    if difference >= 0.3:
        return "Ada perubahan pola"

    return "Pola relatif stabil"


# ==========================================
# 10. ANALISIS STREAK
# ==========================================

def get_streak(sequence):
    if not sequence:
        return "-", 0

    last = sequence[-1]
    count = 0

    for result in reversed(sequence):
        if result == last:
            count += 1
        else:
            break

    return last, count


# ==========================================
# 11. MESIN ENSEMBLE UTAMA
# ==========================================

def analyze(games):
    sequence = [result for game_id, result in games]

    components, supports = get_components(sequence)
    weights = calculate_model_weights(sequence)

    # Gabungkan seluruh model.
    final_probability = sum(
        components[name] * weights[name]
        for name in components
    )

    final_probability = max(
        0.01, min(0.99, final_probability)
    )

    prediction = (
        "BESAR (B)"
        if final_probability >= 0.5
        else "KECIL (K)"
    )

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    last_result, streak = get_streak(sequence)

    entropy = calculate_entropy(sequence)
    rng_runs, rng_streak = monte_carlo_rng(sequence)

    autocorr = autocorrelation(sequence, 1)
    regime = regime_analysis(sequence)

    b_percent = round(final_probability * 100)
    k_percent = 100 - b_percent

    gap = abs(final_probability - 0.5) * 200

    if gap >= 25:
        signal = "KUAT"
    elif gap >= 12:
        signal = "SEDANG"
    else:
        signal = "LEMAH"

    def pct(value):
        return f"{value * 100:.1f}%"

    # Cari metode dengan bobot terbesar.
    best_model = max(weights, key=weights.get)

    # Dukungan Markov orde 1-10.
    markov_support = "\n".join(
        f"Orde {order}: {supports.get(f'markov{order}', 0)} kecocokan"
        for order in range(1, 11)
    )

    report = (
        "🤖 DADUGO AI V4\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"🎯 PREDIKSI BERIKUTNYA: {prediction}\n\n"
        f"🔵 BESAR (B): {b_percent}%\n"
        f"🔴 KECIL (K): {k_percent}%\n\n"

        "📊 ANALISIS HISTORY\n"
        f"Total GAME: {len(games)}\n"
        f"BESAR: {b_count} kali\n"
        f"KECIL: {k_count} kali\n\n"

        "🧠 ANALISIS POLA\n"
        f"Frekuensi: {pct(components['frequency'])} / "
        f"{pct(1-components['frequency'])}\n"
        f"Bobot terbaru: {pct(components['weighted'])} / "
        f"{pct(1-components['weighted'])}\n"
        f"5 terakhir: {pct(components['last5'])} / "
        f"{pct(1-components['last5'])}\n"
        f"10 terakhir: {pct(components['last10'])} / "
        f"{pct(1-components['last10'])}\n"
        f"Pola siklus: {pct(components['cycle'])} / "
        f"{pct(1-components['cycle'])}\n\n"

        "🔬 MARKOV CHAIN ORDE 1-10\n"
        f"{markov_support}\n\n"

        "🎲 RNG & RANDOMNESS ANALYZER\n"
        f"Entropy: {entropy:.3f} bit\n"
        f"Jumlah pergantian: {calculate_runs(sequence)}\n"
        f"Streak maksimum: {maximum_streak(sequence)}\n"
        f"Autocorrelation lag 1: {autocorr:.3f}\n"
        f"Analisis perubahan: {regime}\n"
    )

    if rng_runs is not None:
        report += (
            f"Monte Carlo run comparison: {rng_runs:.2f}\n"
            f"Monte Carlo streak comparison: {rng_streak:.2f}\n"
        )

    report += (
        "\n⚙️ ADAPTIVE ENSEMBLE\n"
        f"Metode berbobot tertinggi: {best_model}\n"
        f"Bobot metode: {pct(weights[best_model])}\n"
        f"Kualitas sinyal: {signal}\n\n"

        f"🔥 Streak terakhir: {last_result} x{streak}\n"
        "Urutan 10 terakhir:\n"
        f"{' - '.join(sequence[-10:])}\n\n"

        "━━━━━━━━━━━━━━━━━━\n"
        "⚠️ Semua angka merupakan estimasi statistik dari "
        "history terbatas, bukan peluang kemenangan terjamin. "
        "Analisis RNG tidak dapat memastikan hasil acak berikutnya."
    )

    return report


# ==========================================
# 12. PROSES PESAN
# ==========================================

def process_message(message):
    games = parse_history(message)

    if not games:
        return (
            "❌ History tidak terbaca.\n\n"
            "Contoh format:\n"
            "GAME 573 : B 2-0 31.14\n"
            "GAME 574 : K 2-1 7.20"
        )

    if len(games) < 5:
        return (
            f"⚠️ Hanya {len(games)} GAME terbaca.\n"
            "Kirim minimal 5 GAME untuk analisis."
        )

    return (
        f"✅ {len(games)} GAME berhasil dibaca.\n\n"
        + analyze(games)
    )


# ==========================================
# 13. TELEGRAM WEBHOOK
# ==========================================

def send_telegram(chat_id, message):
    if not BOT_TOKEN:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    payload = {
        "chat_id": chat_id,
        "text": message
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        urllib.request.urlopen(request, timeout=15)
    except Exception as error:
        print("Telegram error:", repr(error))


class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()

        self.wfile.write(
            json.dumps({
                "status": "Dadugo AI V4 aktif",
                "database": False
            }).encode("utf-8")
        )

    def do_POST(self):
        try:
            if WEBHOOK_SECRET:
                received = self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token", ""
                )

                if received != WEBHOOK_SECRET:
                    self.send_response(403)
                    self.end_headers()
                    return

            length = int(
                self.headers.get("Content-Length", 0)
            )

            body = self.rfile.read(length)
            update = json.loads(body.decode("utf-8"))

            message = update.get("message", {})
            chat = message.get("chat", {})
            chat_id = chat.get("id")

            text = (
                message.get("text")
                or message.get("caption")
                or ""
            )

            if chat_id and text:
                if text.strip().startswith("/start"):
                    reply = (
                        "🤖 DADUGO AI V4 AKTIF!\n\n"
                        "Kirim history GAME B/K.\n"
                        "Maksimal 20 GAME akan dianalisis.\n"
                        "Hasil akhir hanya satu pilihan B atau K."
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
