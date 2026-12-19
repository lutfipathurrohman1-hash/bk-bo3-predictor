import os
import re
import json
import math
import random
import hashlib
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

MAX_GAMES = 20
SIMULATIONS = 5000

PATTERN = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)",
    re.I | re.M
)


# =====================================================
# PARSER
# =====================================================

def parse_history(text):
    games = {}

    for m in PATTERN.finditer(text or ""):
        games[int(m.group(1))] = m.group(2).upper()

    return sorted(games.items())[-MAX_GAMES:]


# =====================================================
# BASIC MODELS
# =====================================================

def clamp(p):
    return max(0.02, min(0.98, p))


def frequency(seq):
    return (seq.count("B") + 1) / (len(seq) + 2)


def recency(seq):
    if not seq:
        return 0.5

    weights = [0.8 + 1.8 * (i + 1) / len(seq) for i in range(len(seq))]
    total = sum(weights)

    return (
        sum(w for x, w in zip(seq, weights) if x == "B") + 1
    ) / (total + 2)


def transition(seq):
    if len(seq) < 2:
        return frequency(seq)

    last = seq[-1]
    b = k = 0

    for i in range(len(seq) - 1):
        if seq[i] == last:
            if seq[i + 1] == "B":
                b += 1
            else:
                k += 1

    prior = frequency(seq)
    return (b + prior * 3) / (b + k + 3)


def markov(seq, order):
    if len(seq) <= order:
        return frequency(seq)

    context = tuple(seq[-order:])
    b = k = 0

    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            if seq[i] == "B":
                b += 1
            else:
                k += 1

    prior = frequency(seq)
    support = b + k

    return (b + prior * (3 + order)) / (support + 3 + order)


def repeat_pattern(seq):
    candidates = []

    for size in range(2, min(6, len(seq) // 2) + 1):
        current = tuple(seq[-size:])
        previous = tuple(seq[-2*size:-size])

        if current == previous:
            candidates.append(size)

    if not candidates:
        return frequency(seq)

    size = min(candidates)
    pattern = tuple(seq[-size:])
    b = k = 0

    for i in range(size, len(seq)):
        if tuple(seq[i-size:i]) == pattern:
            if seq[i] == "B":
                b += 1
            else:
                k += 1

    prior = frequency(seq)
    return (b + prior * 4) / (b + k + 4)


def get_models(seq):
    return {
        "frequency": frequency(seq),
        "recency": recency(seq),
        "transition": transition(seq),
        "markov1": markov(seq, 1),
        "markov2": markov(seq, 2),
        "markov3": markov(seq, 3),
        "pattern": repeat_pattern(seq),
    }


# =====================================================
# WALK-FORWARD VALIDATION
# =====================================================

def validate_models(seq):
    names = list(get_models(seq).keys())
    errors = {name: [] for name in names}

    # Each prediction only sees earlier results.
    for i in range(8, len(seq)):
        training = seq[:i]
        actual = 1 if seq[i] == "B" else 0

        predictions = get_models(training)

        for name, p in predictions.items():
            errors[name].append((p - actual) ** 2)

    scores = {}

    for name in names:
        values = errors[name]

        # If there are too few tests, do not pretend
        # that the model has proven predictive ability.
        if len(values) < 5:
            scores[name] = None
        else:
            scores[name] = sum(values) / len(values)

    return scores


# =====================================================
# RANDOMNESS DIAGNOSTICS
# =====================================================

def runs_count(seq):
    if not seq:
        return 0

    return 1 + sum(
        seq[i] != seq[i-1]
        for i in range(1, len(seq))
    )


def longest_streak(seq):
    if not seq:
        return "-", 0

    side = seq[-1]
    count = 0

    for x in reversed(seq):
        if x != side:
            break
        count += 1

    return side, count


def entropy(seq):
    if not seq:
        return 0

    counts = Counter(seq)
    total = len(seq)

    return -sum(
        (v / total) * math.log2(v / total)
        for v in counts.values()
    )


def autocorr(seq):
    n = len(seq)

    if n < 5:
        return 0

    values = [1 if x == "B" else 0 for x in seq]
    mean = sum(values) / n

    den = sum((x - mean) ** 2 for x in values)

    if den == 0:
        return 0

    num = sum(
        (values[i] - mean) * (values[i-1] - mean)
        for i in range(1, n)
    )

    return num / den


def rng_test(seq):
    n = len(seq)
    b = seq.count("B")
    k = seq.count("K")
    observed = runs_count(seq)

    if n < 8 or b == 0 or k == 0:
        return None

    expected = 1 + (2 * b * k / n)

    seed = int(
        hashlib.sha256("".join(seq).encode()).hexdigest()[:16],
        16
    )
    rng = random.Random(seed)

    pool = ["B"] * b + ["K"] * k
    extreme = 0

    for _ in range(SIMULATIONS):
        sample = pool[:]
        rng.shuffle(sample)

        simulated = runs_count(sample)

        if abs(simulated - expected) >= abs(observed - expected):
            extreme += 1

    return (extreme + 1) / (SIMULATIONS + 1)


# =====================================================
# ADAPTIVE ENSEMBLE
# =====================================================

def predict(seq):
    models = get_models(seq)
    scores = validate_models(seq)

    valid = {
        name: score
        for name, score in scores.items()
        if score is not None
    }

    if len(valid) >= 2:
        # Lower Brier loss gets more weight.
        weights = {
            name: 1 / (0.12 + score)
            for name, score in valid.items()
        }

        total = sum(weights.values())

        ensemble = sum(
            models[name] * weights[name]
            for name in weights
        ) / total

        best_loss = min(valid.values())
        baseline = 0.25

        # Compare against a neutral 50:50 reference.
        # Tiny samples cannot create strong confidence.
        tests = len(next(iter(
            [validate_models(seq).values()]
        ))) if False else len(seq) - 8

        if tests < 8:
            shrink = 0.15
        else:
            shrink = 0.35

        # Stronger shrinkage when historical skill is weak.
        if best_loss >= baseline:
            shrink = 0.10

        probability = 0.5 + (ensemble - 0.5) * shrink

    else:
        # Insufficient validation: neutral estimate.
        probability = 0.5
        best_loss = None

    probability = clamp(probability)

    # A deterministic tie-break is used when evidence is neutral.
    # It is not a claim that either side is more likely.
    side = "B" if probability >= 0.5 else "K"

    return {
        "side": side,
        "p": probability,
        "models": models,
        "scores": scores,
        "best_loss": best_loss,
    }


# =====================================================
# ANALYSIS REPORT
# =====================================================

def analyze(games):
    seq = [side for _, side in games]

    if len(seq) < 8:
        return "⚠️ Minimal 8 GAME diperlukan untuk analisis."

    result = predict(seq)
    p = result["p"]

    b_count = seq.count("B")
    k_count = seq.count("K")

    side, streak = longest_streak(seq)

    rng_p = rng_test(seq)
    h = entropy(seq)
    auto = autocorr(seq)

    if abs(p - 0.5) < 0.015:
        signal = "Netral / sangat lemah"
    elif abs(p - 0.5) < 0.04:
        signal = "Lemah"
    elif abs(p - 0.5) < 0.08:
        signal = "Sedang"
    else:
        signal = "Relatif kuat menurut model"

    if rng_p is None:
        rng_label = "Data belum cukup"
    elif rng_p < 0.05:
        rng_label = "Pola runs tidak biasa"
    else:
        rng_label = "Tidak ada penyimpangan runs yang kuat"

    scores = result["scores"]
    tested = {
        name: value
        for name, value in scores.items()
        if value is not None
    }

    if tested:
        best = min(tested, key=tested.get)
        best_text = f"{best} ({tested[best]:.3f})"
    else:
        best_text = "Belum cukup sampel"

    lines = [
        "🧠 DADUGO AI V100+++++",
        "━━━━━━━━━━━━━━━━━━",
        f"Data valid: {len(seq)}/20",
        f"B: {b_count} | K: {k_count}",
        "",
        "🎯 PREDIKSI MODEL",
        f"➡️ {result['side']}",
        f"Skor B: {p*100:.1f}%",
        f"Skor K: {(1-p)*100:.1f}%",
        f"Sinyal: {signal}",
        "",
        "🔬 AUDIT MODEL",
        f"Model backtest terbaik: {best_text}",
        "Model: frequency, recency, transition, Markov 1-3, pattern",
        "",
        "🎲 RNG DIAGNOSTICS",
        f"Entropy: {h:.3f} bit",
        f"Autocorrelation: {auto:.3f}",
        f"Runs teramati: {runs_count(seq)}",
        f"Monte Carlo p-value: {rng_p:.3f}" if rng_p is not None else "Monte Carlo: data kurang",
        f"Interpretasi: {rng_label}",
        "",
        "📈 RIWAYAT TERAKHIR",
        f"Streak: {side} x{streak}",
        " ".join(seq[-10:]),
        "",
        "⚠️ PENTING",
        "Skor model bukan peluang menang terkalibrasi.",
        "Tidak ada metode ini yang dapat membongkar RNG Telegram.",
        "Jika hasil independen, history tidak memberi keunggulan prediksi.",
    ]

    return "\n".join(lines)


# =====================================================
# TELEGRAM
# =====================================================

def send_message(chat_id, text):
    if not BOT_TOKEN:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    data = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True
    }).encode()

    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"}
    )

    try:
        urllib.request.urlopen(req, timeout=12).read()
    except Exception:
        pass


def process_update(update):
    msg = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
    )

    if not msg:
        return

    chat_id = msg.get("chat", {}).get("id")
    text = msg.get("text") or msg.get("caption") or ""

    if not chat_id or not text:
        return

    if text.strip().lower().startswith("/start"):
        send_message(
            chat_id,
            "🧠 DADUGO AI V100+++++ AKTIF\n\n"
            "Kirim history GAME B/K maksimal 20 baris."
        )
        return

    games = parse_history(text)

    if not games:
        if "GAME" in text.upper():
            send_message(
                chat_id,
                "Format tidak terbaca.\n"
                "Contoh: GAME 573 : B 2-0 31.14"
            )
        return

    send_message(chat_id, analyze(games))


# =====================================================
# VERCEL HANDLER
# =====================================================

class handler(BaseHTTPRequestHandler):

    def reply(self, status, payload):
        data = json.dumps(payload).encode()

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200, {
            "status": "Dadugo AI V100+++++ aktif",
            "storage": "none",
            "max_games": MAX_GAMES
        })

    def do_POST(self):
        if WEBHOOK_SECRET:
            token = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )
            if token != WEBHOOK_SECRET:
                self.reply(403, {"ok": False})
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))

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
