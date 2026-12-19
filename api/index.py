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

PATTERN = re.compile(
    r"GAME\s*(\d+)\s*:\s*([BK])\s+\d+\s*-\s*\d+",
    re.I
)


# =====================================
# 1. HISTORY READER
# =====================================

def parse_history(message):
    games = {}

    for match in PATTERN.finditer(message):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        games[game_id] = result

    return sorted(games.items())[-MAX_GAMES:]


# =====================================
# 2. STATISTICAL FOUNDATION
# =====================================

def base_prob(seq):
    if not seq:
        return 0.5
    return (seq.count("B") + 1) / (len(seq) + 2)


def weighted_prob(seq):
    if not seq:
        return 0.5

    b = sum(
        i for i, x in enumerate(seq, 1) if x == "B"
    )
    total = len(seq) * (len(seq) + 1) / 2

    return (b + 2) / (total + 4)


def window_prob(seq, size):
    return base_prob(seq[-size:])


# =====================================
# 3. MARKOV ORDER 1-10
# =====================================

def markov(seq, order, base):
    if len(seq) <= order:
        return base, 0

    context = tuple(seq[-order:])
    b = 0
    k = 0

    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            if seq[i] == "B":
                b += 1
            else:
                k += 1

    support = b + k

    # Stronger smoothing for higher orders.
    prior = 4 + order * 2

    probability = (
        b + base * prior
    ) / (support + prior)

    return probability, support


# =====================================
# 4. REPEATED PATTERN DETECTOR
# =====================================

def pattern_model(seq, base):
    predictions = []
    supports = []

    for order in range(2, 8):
        p, support = markov(seq, order, base)

        if support >= 2:
            predictions.append(p)
            supports.append(support)

    if not predictions:
        return base, 0

    total = sum(supports)

    result = sum(
        p * s for p, s in zip(predictions, supports)
    ) / total

    return result, total


# =====================================
# 5. COMPLETE MODEL COLLECTION
# =====================================

def get_models(seq):
    base = base_prob(seq)

    models = {
        "frequency": base,
        "weighted": weighted_prob(seq),
        "recent5": window_prob(seq, 5),
        "recent10": window_prob(seq, 10),
    }

    supports = {}

    for order in range(1, 11):
        p, support = markov(seq, order, base)
        name = f"markov{order}"
        models[name] = p
        supports[name] = support

    p, support = pattern_model(seq, base)
    models["pattern"] = p
    supports["pattern"] = support

    return models, supports


# =====================================
# 6. WALK-FORWARD BACKTESTING
# =====================================

def backtest(seq):
    errors = {
        name: []
        for name in get_models(seq)[0]
    }

    for i in range(8, len(seq)):
        past = seq[:i]
        actual = 1 if seq[i] == "B" else 0

        predictions, _ = get_models(past)

        for name, p in predictions.items():
            errors[name].append((p - actual) ** 2)

    weights = {}

    for name, values in errors.items():
        # Prior prevents tiny samples from dominating.
        loss = (
            sum(values) + 8 * 0.25
        ) / (len(values) + 8)

        weights[name] = 1 / (0.20 + loss)

    total = sum(weights.values())

    return {
        name: value / total
        for name, value in weights.items()
    }


# =====================================
# 7. RANDOMNESS ANALYSIS
# =====================================

def entropy(seq):
    if not seq:
        return 0

    result = 0

    for count in Counter(seq).values():
        p = count / len(seq)
        result -= p * math.log2(p)

    return result


def count_runs(seq):
    if not seq:
        return 0

    return 1 + sum(
        seq[i] != seq[i-1]
        for i in range(1, len(seq))
    )


def max_streak(seq):
    if not seq:
        return 0

    maximum = current = 1

    for i in range(1, len(seq)):
        if seq[i] == seq[i-1]:
            current += 1
        else:
            current = 1

        maximum = max(maximum, current)

    return maximum


def monte_carlo(seq, simulations=500):
    if len(seq) < 5:
        return None

    rng = random.Random(2026)
    sample = list(seq)

    observed_runs = count_runs(seq)
    observed_streak = max_streak(seq)

    run_extreme = 0
    streak_extreme = 0

    for _ in range(simulations):
        shuffled = sample[:]
        rng.shuffle(shuffled)

        if count_runs(shuffled) <= observed_runs:
            run_extreme += 1

        if max_streak(shuffled) >= observed_streak:
            streak_extreme += 1

    return (
        run_extreme / simulations,
        streak_extreme / simulations
    )


# =====================================
# 8. AUTOCORRELATION
# =====================================

def autocorrelation(seq, lag=1):
    if len(seq) <= lag + 2:
        return 0

    values = [1 if x == "B" else 0 for x in seq]

    a = values[:-lag]
    b = values[lag:]

    ma = sum(a) / len(a)
    mb = sum(b) / len(b)

    numerator = sum(
        (x-ma) * (y-mb)
        for x, y in zip(a, b)
    )

    da = sum((x-ma)**2 for x in a)
    db = sum((y-mb)**2 for y in b)

    denominator = math.sqrt(da * db)

    return numerator / denominator if denominator else 0


# =====================================
# 9. TREND AND STREAK
# =====================================

def streak_info(seq):
    last = seq[-1]
    count = 0

    for x in reversed(seq):
        if x != last:
            break
        count += 1

    return last, count


def trend_info(seq):
    if len(seq) < 10:
        return "Sampel belum cukup"

    old = seq[-10:-5]
    new = seq[-5:]

    difference = (
        new.count("B") / 5
        - old.count("B") / 5
    )

    if difference >= 0.4:
        return "Kecenderungan B meningkat"

    if difference <= -0.4:
        return "Kecenderungan K meningkat"

    return "Tidak ada perubahan besar"


# =====================================
# 10. FINAL ENSEMBLE
# =====================================

def analyze(games):
    seq = [result for _, result in games]

    models, supports = get_models(seq)
    weights = backtest(seq)

    raw_prediction = sum(
        models[name] * weights[name]
        for name in models
    )

    # Shrink extreme estimates toward 50%.
    # Helps reduce overconfidence on tiny samples.
    final_p = 0.5 + (raw_prediction - 0.5) * 0.75

    final_p = max(0.01, min(0.99, final_p))

    prediction = "BESAR (B)" if final_p >= 0.5 else "KECIL (K)"

    b = seq.count("B")
    k = seq.count("K")

    last, streak = streak_info(seq)

    confidence_gap = abs(final_p - 0.5) * 200

    if confidence_gap >= 20:
        signal = "Sinyal relatif kuat"
    elif confidence_gap >= 10:
        signal = "Sinyal sedang"
    else:
        signal = "Sinyal lemah"

    simulation = monte_carlo(seq)

    def pct(x):
        return f"{x*100:.1f}%"

    # Highest historical model weight.
    best = max(weights, key=weights.get)

    # Agreement among model directions.
    b_votes = sum(p >= 0.5 for p in models.values())
    k_votes = len(models) - b_votes

    markov_lines = []

    for order in range(1, 11):
        name = f"markov{order}"
        support = supports.get(name, 0)

        if support >= 2:
            status = "ada pembanding"
        else:
            status = "sampel minim"

        markov_lines.append(
            f"Orde {order}: {support} kecocokan ({status})"
        )

    report = (
        "🤖 DADUGO AI V5\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        f"🎯 PREDIKSI: {prediction}\n\n"
        f"🔵 BESAR: {round(final_p*100)}%\n"
        f"🔴 KECIL: {100-round(final_p*100):.0f}%\n\n"

        "📊 DATA HISTORY\n"
        f"Total: {len(seq)} GAME\n"
        f"BESAR: {b}\n"
        f"KECIL: {k}\n\n"

        "🧠 ANALISIS STATISTIK\n"
        f"Frekuensi: {pct(models['frequency'])} B\n"
        f"Bobot terbaru: {pct(models['weighted'])} B\n"
        f"5 terakhir: {pct(models['recent5'])} B\n"
        f"10 terakhir: {pct(models['recent10'])} B\n"
        f"Pola berulang: {pct(models['pattern'])} B\n\n"

        "🔬 MARKOV ORDE 1-10\n"
        + "\n".join(markov_lines)
        + "\n\n"

        "🎲 RNG ANALYZER\n"
        f"Entropy: {entropy(seq):.3f} bit\n"
        f"Pergantian: {count_runs(seq)}\n"
        f"Streak maksimum: {max_streak(seq)}\n"
        f"Autocorrelation: {autocorrelation(seq):.3f}\n"
        f"Tren: {trend_info(seq)}\n"
    )

    if simulation:
        report += (
            f"Monte Carlo run: {simulation[0]:.2f}\n"
            f"Monte Carlo streak: {simulation[1]:.2f}\n"
        )

    report += (
        "\n⚙️ ADAPTIVE ENSEMBLE\n"
        f"Model berbobot tertinggi: {best}\n"
        f"Bobotnya: {pct(weights[best])}\n"
        f"Kesepakatan model: {b_votes} B / {k_votes} K\n"
        f"Kualitas sinyal: {signal}\n\n"

        f"🔥 Streak terakhir: {last} x{streak}\n"
        "10 hasil terakhir:\n"
        f"{' - '.join(seq[-10:])}\n\n"

        "━━━━━━━━━━━━━━━━━━\n"
        "⚠️ Estimasi statistik, bukan jaminan hasil. "
        "RNG yang independen tidak bisa diprediksi "
        "secara andal dari history saja."
    )

    return report


# =====================================
# 11. MESSAGE PROCESSOR
# =====================================

def process_message(message):
    games = parse_history(message)

    if not games:
        return (
            "❌ History tidak terbaca.\n\n"
            "Contoh:\n"
            "GAME 573 : B 2-0 31.14\n"
            "GAME 574 : K 2-1 7.20"
        )

    if len(games) < 5:
        return (
            f"⚠️ Hanya {len(games)} GAME terbaca.\n"
            "Minimal 5 GAME diperlukan."
        )

    return (
        f"✅ {len(games)} GAME berhasil dibaca.\n\n"
        + analyze(games)
    )


# =====================================
# 12. TELEGRAM
# =====================================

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
                "status": "Dadugo AI V5 aktif",
                "database": False
            }).encode()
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
            chat_id = message.get("chat", {}).get("id")

            text = (
                message.get("text")
                or message.get("caption")
                or ""
            )

            if chat_id and text:
                if text.strip().startswith("/start"):
                    reply = (
                        "🤖 DADUGO AI V5 AKTIF!\n\n"
                        "Kirim history GAME B/K.\n"
                        "Maksimal 20 GAME per pesan.\n"
                        "Prediksi akhir hanya B atau K."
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
            
