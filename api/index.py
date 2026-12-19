import os
import re
import json
import math
import random
import hashlib
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler


# =========================================================
# DADUGO GG GAMING V1000 DEWA
# Adaptive Pattern / Markov / RNG Diagnostics
# No Redis - No Database - No History Storage
# =========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

MAX_GAMES = 20
SIMULATIONS = 5000

GAME_PATTERN = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)",
    re.I | re.M
)


# =========================================================
# 1. PARSER
# =========================================================

def parse_history(text):
    games = {}

    for match in GAME_PATTERN.finditer(text or ""):
        game_id = int(match.group(1))
        side = match.group(2).upper()
        games[game_id] = side

    return sorted(games.items())[-MAX_GAMES:]


# =========================================================
# 2. BASIC UTILITIES
# =========================================================

def clamp(p, low=0.02, high=0.98):
    return max(low, min(high, p))


def brier(probability, actual):
    return (probability - actual) ** 2


def neutral_probability():
    return 0.5


def get_streak(seq):
    if not seq:
        return "-", 0

    side = seq[-1]
    count = 0

    for value in reversed(seq):
        if value != side:
            break
        count += 1

    return side, count


# =========================================================
# 3. SEQUENCE MODELS
# These models do not use majority as their prior.
# =========================================================

def transition_model(seq):
    if len(seq) < 2:
        return 0.5, 0

    last = seq[-1]
    b = 0
    k = 0

    for i in range(len(seq) - 1):
        if seq[i] == last:
            if seq[i + 1] == "B":
                b += 1
            else:
                k += 1

    support = b + k

    # Neutral Bayesian prior
    probability = (b + 2.0) / (support + 4.0)

    return probability, support


def markov_model(seq, order):
    if len(seq) <= order:
        return 0.5, 0

    context = tuple(seq[-order:])
    b = 0
    k = 0

    for i in range(order, len(seq)):
        previous = tuple(seq[i-order:i])

        if previous == context:
            if seq[i] == "B":
                b += 1
            else:
                k += 1

    support = b + k

    probability = (b + 2.0) / (support + 4.0)

    return probability, support


def streak_model(seq):
    if len(seq) < 3:
        return 0.5, 0

    current_side, current_length = get_streak(seq)

    b = 0
    k = 0

    # Search historical streaks matching current streak.
    i = 0

    while i < len(seq) - 1:
        side = seq[i]
        j = i + 1

        while j < len(seq) and seq[j] == side:
            j += 1

        run_length = j - i

        if (
            side == current_side
            and run_length == current_length
            and j < len(seq)
        ):
            if seq[j] == "B":
                b += 1
            else:
                k += 1

        i = j

    support = b + k
    probability = (b + 2.0) / (support + 4.0)

    return probability, support


def alternation_model(seq):
    if len(seq) < 3:
        return 0.5, 0

    last_pair = tuple(seq[-2:])
    b = 0
    k = 0

    for i in range(2, len(seq)):
        if tuple(seq[i-2:i]) == last_pair:
            if seq[i] == "B":
                b += 1
            else:
                k += 1

    support = b + k
    probability = (b + 2.0) / (support + 4.0)

    return probability, support


def cycle_model(seq):
    if len(seq) < 6:
        return 0.5, 0

    candidates = []

    for order in range(2, min(6, len(seq) - 1) + 1):
        probability, support = markov_model(seq, order)

        if support >= 1:
            candidates.append((probability, support))

    if not candidates:
        return 0.5, 0

    total = sum(support for _, support in candidates)

    probability = sum(
        p * support for p, support in candidates
    ) / total

    return probability, total


# =========================================================
# 4. MODEL COLLECTION
# =========================================================

def get_models(seq):
    definitions = {
        "transition": lambda: transition_model(seq),
        "markov2": lambda: markov_model(seq, 2),
        "markov3": lambda: markov_model(seq, 3),
        "markov4": lambda: markov_model(seq, 4),
        "streak": lambda: streak_model(seq),
        "alternation": lambda: alternation_model(seq),
        "cycle": lambda: cycle_model(seq),
    }

    result = {}

    for name, function in definitions.items():
        probability, support = function()

        result[name] = {
            "p": clamp(probability),
            "support": support
        }

    return result


# =========================================================
# 5. WALK-FORWARD TEST
# =========================================================

def walk_forward(seq):
    names = [
        "transition",
        "markov2",
        "markov3",
        "markov4",
        "streak",
        "alternation",
        "cycle"
    ]

    errors = {name: [] for name in names}
    majority_errors = []
    random_errors = []

    for index in range(6, len(seq)):
        training = seq[:index]
        actual = 1.0 if seq[index] == "B" else 0.0

        predictions = get_models(training)

        for name in names:
            p = predictions[name]["p"]
            errors[name].append(brier(p, actual))

        # Majority baseline is only a benchmark.
        majority_p = (
            training.count("B") + 1
        ) / (
            len(training) + 2
        )

        majority_errors.append(
            brier(majority_p, actual)
        )

        # Neutral 50:50 benchmark.
        random_errors.append(
            brier(0.5, actual)
        )

    scores = {}

    for name in names:
        values = errors[name]

        scores[name] = {
            "loss": (
                sum(values) / len(values)
                if values else None
            ),
            "tests": len(values)
        }

    majority_loss = (
        sum(majority_errors) / len(majority_errors)
        if majority_errors else None
    )

    random_loss = (
        sum(random_errors) / len(random_errors)
        if random_errors else None
    )

    return scores, majority_loss, random_loss


# =========================================================
# 6. ANTI-MAJORITY ENSEMBLE
# =========================================================

def adaptive_engine(seq):
    current = get_models(seq)

    scores, majority_loss, random_loss = walk_forward(seq)

    # Require a minimum number of historical tests.
    # A model must beat BOTH benchmarks.
    eligible = {}

    if len(seq) >= 18:
        for name, result in scores.items():
            loss = result["loss"]
            tests = result["tests"]

            if loss is None or tests < 10:
                continue

            if majority_loss is None:
                continue

            if random_loss is None:
                continue

            benchmark = min(majority_loss, random_loss)

            if loss < benchmark - 0.003:
                eligible[name] = {
                    "weight": benchmark - loss,
                    "loss": loss
                }

    if not eligible:
        # No demonstrated edge: do not force a majority prediction.
        return {
            "p": 0.5,
            "signal": "NETRAL - belum ada keunggulan teruji",
            "eligible": [],
            "scores": scores,
            "majority_loss": majority_loss,
            "random_loss": random_loss,
            "current": current
        }

    total_weight = sum(
        item["weight"] for item in eligible.values()
    )

    ensemble = sum(
        current[name]["p"] * item["weight"]
        for name, item in eligible.items()
    ) / total_weight

    # Shrink predictions toward neutral because the sample is tiny.
    test_count = len(seq) - 6
    reliability = test_count / (test_count + 15.0)

    # Only a small deviation is allowed.
    p = 0.5 + (ensemble - 0.5) * reliability * 0.5

    p = max(0.40, min(0.60, p))

    difference = abs(p - 0.5)

    if difference < 0.015:
        signal = "Sangat lemah"
    elif difference < 0.035:
        signal = "Lemah"
    else:
        signal = "Ada indikasi model, belum terjamin"

    return {
        "p": p,
        "signal": signal,
        "eligible": list(eligible.keys()),
        "scores": scores,
        "majority_loss": majority_loss,
        "random_loss": random_loss,
        "current": current
    }


# =========================================================
# 7. RNG STATISTICAL LAB
# =========================================================

def count_runs(seq):
    if not seq:
        return 0

    return 1 + sum(
        seq[i] != seq[i-1]
        for i in range(1, len(seq))
    )


def calculate_entropy(seq):
    if not seq:
        return 0.0

    counts = Counter(seq)
    total = len(seq)

    return -sum(
        (value / total) * math.log2(value / total)
        for value in counts.values()
    )


def autocorrelation(seq):
    n = len(seq)

    if n < 5:
        return 0.0

    values = [1 if x == "B" else 0 for x in seq]
    mean = sum(values) / n

    denominator = sum(
        (value - mean) ** 2 for value in values
    )

    if denominator == 0:
        return 0.0

    numerator = sum(
        (values[i] - mean) * (values[i-1] - mean)
        for i in range(1, n)
    )

    return numerator / denominator


def monte_carlo_test(seq):
    n = len(seq)
    b = seq.count("B")
    k = seq.count("K")

    if n < 8 or b == 0 or k == 0:
        return None

    observed = count_runs(seq)
    expected = 1 + (2 * b * k / n)

    seed = int(
        hashlib.sha256(
            "".join(seq).encode()
        ).hexdigest()[:16],
        16
    )

    rng = random.Random(seed)
    pool = ["B"] * b + ["K"] * k
    extreme = 0

    for _ in range(SIMULATIONS):
        sample = pool[:]
        rng.shuffle(sample)

        simulated = count_runs(sample)

        if abs(simulated - expected) >= abs(observed - expected):
            extreme += 1

    return (extreme + 1) / (SIMULATIONS + 1)


# =========================================================
# 8. REPORT
# =========================================================

def analyze(games):
    seq = [side for _, side in games]

    if len(seq) < 8:
        return (
            "⚠️ Minimal 8 GAME diperlukan.\n"
            f"Data valid sekarang: {len(seq)}"
        )

    result = adaptive_engine(seq)

    p_b = result["p"]
    p_k = 1.0 - p_b

    # Technical tie-break only; 50:50 means no edge.
    prediction = "B" if p_b >= 0.5 else "K"

    last_side, streak = get_streak(seq)

    h = calculate_entropy(seq)
    auto = autocorrelation(seq)
    rng_p = monte_carlo_test(seq)

    tested = [
        (name, data["loss"])
        for name, data in result["scores"].items()
        if data["loss"] is not None
    ]

    if tested:
        best_name, best_loss = min(
            tested, key=lambda item: item[1]
        )
        best_text = f"{best_name}: {best_loss:.3f}"
    else:
        best_text = "Belum cukup pengujian"

    majority_text = (
        f"{result['majority_loss']:.3f}"
        if result["majority_loss"] is not None
        else "N/A"
    )

    random_text = (
        f"{result['random_loss']:.3f}"
        if result["random_loss"] is not None
        else "N/A"
    )

    eligible_text = (
        ", ".join(result["eligible"])
        if result["eligible"]
        else "Tidak ada model yang lolos"
    )

    rng_text = (
        f"{rng_p:.3f}"
        if rng_p is not None
        else "Data kurang"
    )

    lines = [
        "👑 DADUGO GG GAMING V1000 DEWA",
        "━━━━━━━━━━━━━━━━━━━━",
        f"GAME terbaca: {len(seq)}/20",
        f"B: {seq.count('B')} | K: {seq.count('K')}",
        "",
        "🎯 PREDIKSI AKHIR",
        f"➡️ {prediction}",
        f"Skor model B: {p_b * 100:.1f}%",
        f"Skor model K: {p_k * 100:.1f}%",
        f"Status: {result['signal']}",
        "",
        "🧠 MODEL INTELLIGENCE",
        f"Model lolos pengujian: {eligible_text}",
        f"Model terbaik: {best_text}",
        "",
        "⚖️ PERBANDINGAN BACKTEST",
        f"Mayoritas: {majority_text}",
        f"Netral 50:50: {random_text}",
        "",
        "🎲 RNG STATISTICAL LAB",
        f"Entropy: {h:.3f} bit",
        f"Autocorrelation: {auto:.3f}",
        f"Runs: {count_runs(seq)}",
        f"Monte Carlo p-value: {rng_text}",
        "",
        "🔎 PATTERN SCANNER",
        f"Streak terakhir: {last_side} x{streak}",
        f"20 hasil: {' '.join(seq)}",
        "",
        "⚙️ ENGINE",
        "Anti-Majority + Markov + Transition",
        "Streak + Alternation + Cycle Scanner",
        "Walk-forward + Adaptive Ensemble",
        f"Monte Carlo: {SIMULATIONS:,} simulasi",
        "",
        "⚠️ CATATAN PENTING",
        "Skor bukan peluang menang terkalibrasi.",
        "Hasil netral berarti belum ada keunggulan terbukti.",
        "Simulasi tidak membongkar RNG Telegram."
    ]

    return "\n".join(lines)


# =========================================================
# 9. TELEGRAM
# =========================================================

def send_message(chat_id, message):
    if not BOT_TOKEN:
        return False

    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/sendMessage"
    )

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status == 200
    except Exception:
        return False


def process_update(update):
    message = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
    )

    if not message:
        return

    chat_id = message.get("chat", {}).get("id")
    text = message.get("text") or message.get("caption") or ""

    if not chat_id or not text:
        return

    if text.strip().lower().startswith("/start"):
        send_message(
            chat_id,
            "👑 DADUGO V1000 DEWA AKTIF\n\n"
            "Kirim maksimal 20 baris GAME B/K.\n"
            "Bot akan membaca dan menganalisis otomatis."
        )
        return

    games = parse_history(text)

    if not games:
        if "GAME" in text.upper():
            send_message(
                chat_id,
                "⚠️ Format tidak terbaca.\n\n"
                "Contoh:\n"
                "GAME 573 : B 2-0 31.14\n"
                "GAME 574 : K 2-1 7.20"
            )
        return

    send_message(chat_id, analyze(games))


# =========================================================
# 10. VERCEL WEBHOOK
# =========================================================

class handler(BaseHTTPRequestHandler):

    def reply(self, status, payload):
        data = json.dumps(payload).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200, {
            "status": "Dadugo V1000 DEWA aktif",
            "storage": "none",
            "max_games": MAX_GAMES
        })

    def do_POST(self):
        if WEBHOOK_SECRET:
            received = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if received != WEBHOOK_SECRET:
                self.reply(403, {"ok": False})
                return

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > 1000000:
                self.reply(400, {"ok": False})
                return

            raw = self.rfile.read(length)
            update = json.loads(raw.decode("utf-8"))

            process_update(update)

            self.reply(200, {"ok": True})

        except Exception:
            self.reply(200, {"ok": True})

    def log_message(self, fmt, *args):
        return
