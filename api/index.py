import os
import re
import json
import math
import random
import hashlib
import urllib.request
import urllib.error
from collections import Counter

from http.server import BaseHTTPRequestHandler


# =========================================================
# DADUGO AI V10++ - ADAPTIVE STATISTICAL ENGINE
# Vercel Python Serverless / Telegram Webhook
# No Redis / No Database / No History Storage
# =========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

MAX_GAMES = 20
MONTE_CARLO_RUNS = 10000

GAME_PATTERN = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)",
    re.IGNORECASE | re.MULTILINE
)


# =========================================================
# TELEGRAM
# =========================================================

def telegram_send(chat_id, message):
    if not BOT_TOKEN:
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True
    }

    data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return response.status == 200
    except Exception:
        return False


# =========================================================
# HISTORY PARSER
# =========================================================

def parse_history(text):
    games = {}

    for match in GAME_PATTERN.finditer(text or ""):
        game_id = int(match.group(1))
        side = match.group(2).upper()

        # Explicit B/K label is the source of truth.
        # Score and trailing odds are not used for classification.
        games[game_id] = side

    ordered = sorted(games.items(), key=lambda item: item[0])

    return ordered[-MAX_GAMES:]


# =========================================================
# BASIC STATISTICS
# =========================================================

def clamp(value, low=0.01, high=0.99):
    return max(low, min(high, value))


def b_probability(sequence):
    if not sequence:
        return 0.5

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    # Beta smoothing
    return (b_count + 1.0) / (b_count + k_count + 2.0)


def weighted_probability(sequence):
    if not sequence:
        return 0.5

    total = 0.0
    b_total = 0.0

    for index, value in enumerate(sequence):
        weight = 1.0 + (index / max(1, len(sequence) - 1)) * 2.0
        total += weight

        if value == "B":
            b_total += weight

    return (b_total + 1.0) / (total + 2.0)


def window_probability(sequence, size):
    return b_probability(sequence[-size:])


def streak_info(sequence):
    if not sequence:
        return "-", 0

    last = sequence[-1]
    count = 0

    for value in reversed(sequence):
        if value == last:
            count += 1
        else:
            break

    return last, count


def entropy(sequence):
    if not sequence:
        return 0.0

    counts = Counter(sequence)
    total = len(sequence)

    result = 0.0

    for count in counts.values():
        probability = count / total
        result -= probability * math.log2(probability)

    return result


def autocorrelation(sequence, lag=1):
    n = len(sequence)

    if n <= lag + 2:
        return 0.0

    values = [1 if x == "B" else 0 for x in sequence]
    mean = sum(values) / n

    denominator = sum((x - mean) ** 2 for x in values)

    if denominator == 0:
        return 0.0

    numerator = sum(
        (values[i] - mean) * (values[i - lag] - mean)
        for i in range(lag, n)
    )

    return numerator / denominator


# =========================================================
# MARKOV ENGINE WITH BACKOFF
# =========================================================

def markov_probability(sequence, order):
    if len(sequence) <= order:
        return b_probability(sequence)

    context = tuple(sequence[-order:])

    b_count = 0
    k_count = 0

    for index in range(order, len(sequence)):
        previous = tuple(sequence[index - order:index])

        if previous == context:
            if sequence[index] == "B":
                b_count += 1
            else:
                k_count += 1

    support = b_count + k_count

    if support == 0:
        return b_probability(sequence)

    prior = b_probability(sequence)

    # Smoothing avoids overconfidence from tiny samples.
    strength = 3.0 + order * 0.8

    return (
        b_count + prior * strength
    ) / (
        support + strength
    )


def pattern_probability(sequence):
    if len(sequence) < 5:
        return b_probability(sequence)

    predictions = []
    weights = []

    max_order = min(7, len(sequence) - 1)

    for order in range(2, max_order + 1):
        context = tuple(sequence[-order:])

        b_count = 0
        k_count = 0

        for index in range(order, len(sequence)):
            previous = tuple(sequence[index - order:index])

            if previous == context:
                if sequence[index] == "B":
                    b_count += 1
                else:
                    k_count += 1

        support = b_count + k_count

        if support >= 2:
            prior = b_probability(sequence)

            probability = (
                b_count + prior * 4.0
            ) / (
                support + 4.0
            )

            predictions.append(probability)
            weights.append(min(support, 4))

    if not predictions:
        return b_probability(sequence)

    return sum(
        p * w for p, w in zip(predictions, weights)
    ) / sum(weights)


# =========================================================
# MODEL COLLECTION
# =========================================================

def get_models(sequence):
    models = {
        "frequency": b_probability(sequence),
        "weighted": weighted_probability(sequence),
        "recent5": window_probability(sequence, 5),
        "recent10": window_probability(sequence, 10),
        "markov1": markov_probability(sequence, 1),
        "markov2": markov_probability(sequence, 2),
        "markov3": markov_probability(sequence, 3),
        "markov4": markov_probability(sequence, 4),
        "markov5": markov_probability(sequence, 5),
        "pattern": pattern_probability(sequence)
    }

    return {
        name: clamp(probability)
        for name, probability in models.items()
    }


# =========================================================
# WALK-FORWARD BACKTEST
# =========================================================

def backtest(sequence):
    model_names = list(get_models(sequence).keys())

    losses = {
        name: []
        for name in model_names
    }

    # Only predict using data available before each result.
    for index in range(8, len(sequence)):
        training = sequence[:index]
        actual = 1.0 if sequence[index] == "B" else 0.0

        predictions = get_models(training)

        for name, probability in predictions.items():
            losses[name].append(
                (probability - actual) ** 2
            )

    scores = {}

    for name in model_names:
        values = losses[name]

        if not values:
            scores[name] = 0.25
        else:
            scores[name] = sum(values) / len(values)

    # Small-sample regularization.
    weights = {}

    for name, loss in scores.items():
        weights[name] = 1.0 / (0.12 + loss)

    return scores, weights


# =========================================================
# RNG STATISTICAL TESTS
# =========================================================

def count_runs(sequence):
    if not sequence:
        return 0

    runs = 1

    for index in range(1, len(sequence)):
        if sequence[index] != sequence[index - 1]:
            runs += 1

    return runs


def monte_carlo_rng(sequence):
    n = len(sequence)

    if n < 6:
        return {
            "runs": count_runs(sequence),
            "p_value": None,
            "max_streak": streak_info(sequence)[1]
        }

    observed_runs = count_runs(sequence)
    observed_streak = streak_info(sequence)[1]

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    pool = ["B"] * b_count + ["K"] * k_count

    seed_text = "".join(sequence).encode("utf-8")
    seed = int(hashlib.sha256(seed_text).hexdigest()[:16], 16)

    rng = random.Random(seed)

    extreme = 0

    for _ in range(MONTE_CARLO_RUNS):
        sample = pool[:]
        rng.shuffle(sample)

        simulated_runs = count_runs(sample)

        if abs(simulated_runs - observed_runs) >= 0:
            # Compare distance from the expected random run count.
            expected_runs = 1 + (2 * b_count * k_count / n)

            if abs(simulated_runs - expected_runs) >= abs(
                observed_runs - expected_runs
            ):
                extreme += 1

    p_value = (extreme + 1) / (MONTE_CARLO_RUNS + 1)

    return {
        "runs": observed_runs,
        "p_value": p_value,
        "max_streak": observed_streak
    }


def rng_diagnostics(sequence):
    h = entropy(sequence)
    auto = autocorrelation(sequence, 1)

    mc = monte_carlo_rng(sequence)

    if h >= 0.95:
        entropy_label = "Tinggi"
    elif h >= 0.75:
        entropy_label = "Sedang"
    else:
        entropy_label = "Rendah"

    p_value = mc["p_value"]

    if p_value is None:
        rng_label = "Data belum cukup"
    elif p_value < 0.05:
        rng_label = "Ada penyimpangan pola statistik"
    else:
        rng_label = "Belum terlihat penyimpangan kuat"

    return {
        "entropy": h,
        "entropy_label": entropy_label,
        "autocorrelation": auto,
        "monte_carlo": mc,
        "rng_label": rng_label
    }


# =========================================================
# CYCLE AND REGIME SCANNER
# =========================================================

def cycle_scan(sequence):
    found = []

    for size in range(2, min(7, len(sequence) // 2) + 1):
        first = tuple(sequence[-size:])
        previous = tuple(sequence[-2 * size:-size])

        if first == previous:
            found.append(size)

    return found


def regime_scan(sequence):
    if len(sequence) < 10:
        return None

    older = b_probability(sequence[-10:-5])
    newer = b_probability(sequence[-5:])

    difference = newer - older

    if difference > 0.25:
        label = "B meningkat"
    elif difference < -0.25:
        label = "K meningkat"
    else:
        label = "Relatif stabil"

    return {
        "older": older,
        "newer": newer,
        "difference": difference,
        "label": label
    }


# =========================================================
# V10++ ADAPTIVE ENSEMBLE
# =========================================================

def adaptive_prediction(sequence):
    models = get_models(sequence)
    losses, weights = backtest(sequence)

    total_weight = sum(weights.values())

    ensemble = sum(
        models[name] * weights[name]
        for name in models
    ) / total_weight

    # Blend model result with neutral probability.
    # This limits overconfidence on tiny datasets.
    final_probability = 0.50 + (ensemble - 0.50) * 0.65

    final_probability = clamp(
        final_probability,
        0.35,
        0.65
    )

    best_model = min(losses, key=losses.get)

    agreement = sum(
        1 for probability in models.values()
        if (probability >= 0.5) == (ensemble >= 0.5)
    )

    return {
        "probability": final_probability,
        "models": models,
        "losses": losses,
        "best_model": best_model,
        "agreement": agreement
    }


# =========================================================
# COMPLETE ANALYSIS
# =========================================================

def analyze(games):
    sequence = [side for _, side in games]

    if len(sequence) < 5:
        return (
            "⚠️ Data terlalu sedikit.\n"
            "Kirim minimal 5 GAME yang valid."
        )

    result = adaptive_prediction(sequence)
    rng = rng_diagnostics(sequence)

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    probability_b = result["probability"]
    probability_k = 1.0 - probability_b

    prediction = "B" if probability_b >= 0.5 else "K"

    confidence = max(probability_b, probability_k) * 100

    last_side, streak = streak_info(sequence)

    cycles = cycle_scan(sequence)
    regime = regime_scan(sequence)

    last10 = sequence[-10:]

    agreement_percent = (
        result["agreement"] / len(result["models"])
    ) * 100

    if confidence < 54:
        signal = "Sangat lemah"
    elif confidence < 58:
        signal = "Lemah"
    elif confidence < 62:
        signal = "Sedang"
    else:
        signal = "Relatif kuat"

    best_model = result["best_model"]
    best_score = result["losses"][best_model]

    p_value = rng["monte_carlo"]["p_value"]

    if p_value is None:
        p_text = "Belum cukup data"
    else:
        p_text = f"{p_value:.3f}"

    cycle_text = (
        ", ".join(str(x) for x in cycles)
        if cycles else "Tidak ditemukan"
    )

    regime_text = (
        regime["label"] if regime else "Belum cukup data"
    )

    output = [
        "🧠 DADUGO AI V10++",
        "━━━━━━━━━━━━━━━━━━",
        f"📊 Data terbaca: {len(sequence)}/{MAX_GAMES}",
        f"🔵 B: {b_count} | 🔴 K: {k_count}",
        "",
        "🎯 PREDIKSI AKHIR",
        f"➡️ {prediction}",
        f"Estimasi model B: {probability_b * 100:.1f}%",
        f"Estimasi model K: {probability_k * 100:.1f}%",
        f"Signal model: {signal}",
        "",
        "🧩 ANALISIS POLA",
        f"Streak terakhir: {last_side} x{streak}",
        f"10 hasil terbaru: {' '.join(last10)}",
        f"Kesepakatan model: {agreement_percent:.0f}%",
        f"Model backtest terbaik: {best_model}",
        f"Loss backtest: {best_score:.3f}",
        "",
        "🧪 RNG STATISTICAL LAB",
        f"Entropy: {rng['entropy']:.3f} ({rng['entropy_label']})",
        f"Autocorrelation lag-1: {rng['autocorrelation']:.3f}",
        f"Jumlah runs: {rng['monte_carlo']['runs']}",
        f"Monte Carlo p-value: {p_text}",
        f"Tes RNG: {rng['rng_label']}",
        "",
        "🔍 PEMINDAI TAMBAHAN",
        f"Pola siklus berulang: {cycle_text}",
        f"Perubahan 5 vs 5: {regime_text}",
        "",
        "⚙️ ENGINE",
        "Bayesian + Recency + Markov 1-5",
        "Pattern Scanner + Adaptive Ensemble",
        f"Monte Carlo: {MONTE_CARLO_RUNS:,} simulasi",
        "Walk-forward Backtest",
        "",
        "⚠️ Catatan:",
        "Ini estimasi statistik, bukan pembongkaran RNG Telegram.",
        "Hasil dadu acak tetap tidak bisa dipastikan."
    ]

    return "\n".join(output)


# =========================================================
# TELEGRAM UPDATE HANDLER
# =========================================================

def process_update(update):
    message = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
    )

    if not message:
        return

    chat = message.get("chat", {})
    chat_id = chat.get("id")

    if not chat_id:
        return

    text = message.get("text") or message.get("caption") or ""

    if not text:
        return

    if text.strip().lower().startswith("/start"):
        telegram_send(
            chat_id,
            "🧠 DADUGO AI V10++ AKTIF\n\n"
            "Kirim history GAME B/K maksimal 20 baris.\n"
            "Bot akan langsung menganalisis dan memberi satu prediksi."
        )
        return

    games = parse_history(text)

    if not games:
        if "GAME" in text.upper():
            telegram_send(
                chat_id,
                "⚠️ Format GAME tidak terbaca.\n\n"
                "Contoh:\n"
                "GAME 573 : B 2-0 31.14\n"
                "GAME 574 : K 2-1 7.20"
            )
        return

    response = analyze(games)
    telegram_send(chat_id, response)


# =========================================================
# VERCEL ENTRY POINT
# =========================================================

class handler(BaseHTTPRequestHandler):

    def send_json(self, status, payload):
        data = json.dumps(payload).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send_json(
            200,
            {
                "status": "Dadugo AI V10++ aktif",
                "storage": "none",
                "max_games": MAX_GAMES
            }
        )

    def do_POST(self):
        if WEBHOOK_SECRET:
            received_secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if received_secret != WEBHOOK_SECRET:
                self.send_json(403, {"ok": False})
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 1000000:
                self.send_json(400, {"ok": False})
                return

            raw = self.rfile.read(length)
            update = json.loads(raw.decode("utf-8"))

            process_update(update)

            self.send_json(200, {"ok": True})

        except Exception:
            self.send_json(200, {"ok": True})

    def log_message(self, format, *args):
        return
