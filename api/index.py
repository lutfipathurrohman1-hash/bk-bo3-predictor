import os
import re
import json
import zlib
import base64
import math
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MARKER = "DADUGO_V5000_DATA:"
GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)(?:\s+.*)?$",
    re.I
)


# ---------------- TELEGRAM ----------------

def tg(method, data):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram API error")

    return result.get("result")


def send(chat, message, reply=None, force=False):
    data = {"chat_id": chat, "text": message}

    if reply:
        data["reply_to_message_id"] = reply

    if force:
        data["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Kirim angka dadu, contoh 253"
        }

    return tg("sendMessage", data)


# ---------------- HISTORY READER ----------------

def parse_history(text):
    games = []
    seen = set()
    errors = []

    for line in text.splitlines():
        if not re.match(r"^\s*GAME\b", line, re.I):
            continue

        m = GAME_RE.fullmatch(line)

        if not m:
            errors.append(line.strip())
            continue

        gid = int(m.group(1))
        result = m.group(2).upper()

        if gid in seen:
            return None, f"GAME {gid} terduplikasi."

        seen.add(gid)
        games.append({"id": gid, "result": result})

    if errors:
        return None, "Format GAME salah:\n" + "\n".join(errors[:5])

    if len(games) < 20:
        return None, f"Hanya terbaca {len(games)} GAME. Perlu minimal 20."

    games.sort(key=lambda x: x["id"])

    # Ambil 20 GAME terbaru.
    return games[-20:], None


def encode_history(games):
    raw = json.dumps(games, separators=(",", ":")).encode()
    compressed = zlib.compress(raw, 9)
    return base64.urlsafe_b64encode(compressed).decode()


def decode_history(text):
    if not text or MARKER not in text:
        return None

    try:
        token = text.split(MARKER, 1)[1].split()[0]
        raw = base64.urlsafe_b64decode(token.encode())
        games = json.loads(zlib.decompress(raw))

        if not isinstance(games, list) or len(games) != 20:
            return None

        if any(
            not isinstance(g, dict)
            or g.get("result") not in ("B", "K")
            or not isinstance(g.get("id"), int)
            for g in games
        ):
            return None

        return games
    except Exception:
        return None


# ---------------- BASIC MATH ----------------

def mean(values):
    return sum(values) / len(values) if values else 0.0


def variance(values):
    if len(values) < 2:
        return 0.0
    m = mean(values)
    return sum((x - m) ** 2 for x in values) / len(values)


def clamp(x, low=0.05, high=0.95):
    return max(low, min(high, x))


def entropy_binary(values):
    if not values:
        return 0.0

    p = sum(values) / len(values)

    if p <= 0 or p >= 1:
        return 0.0

    return -p * math.log2(p) - (1 - p) * math.log2(1 - p)


def autocorrelation(values, lag=1):
    if len(values) <= lag + 2:
        return None

    a = values[:-lag]
    b = values[lag:]

    ma = mean(a)
    mb = mean(b)

    numerator = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    denominator = math.sqrt(
        sum((x - ma) ** 2 for x in a)
        * sum((y - mb) ** 2 for y in b)
    )

    if denominator == 0:
        return None

    return numerator / denominator


# ---------------- TECHNICAL INDICATORS ----------------

def ema(values, period):
    if not values:
        return []

    alpha = 2 / (period + 1)
    result = [values[0]]

    for value in values[1:]:
        result.append(alpha * value + (1 - alpha) * result[-1])

    return result


def rsi(values, period=7):
    if len(values) <= period:
        return None

    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = mean(gains[-period:])
    avg_loss = mean(losses[-period:])

    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def technical_indicators(seq):
    values = [1.0 if x == "B" else 0.0 for x in seq]

    e3 = ema(values, 3)
    e5 = ema(values, 5)
    e8 = ema(values, 8)

    r = rsi(values, 7)

    # ROC atas urutan biner, bukan harga.
    roc = None
    if len(values) > 5 and values[-6] != 0:
        roc = (values[-1] - values[-6]) / values[-6] * 100

    # MACD sederhana: EMA 3 - EMA 8.
    macd = e3[-1] - e8[-1]

    # Deviasi terhadap rata-rata 8 hasil terakhir.
    recent = values[-8:]
    avg = mean(recent)
    sd = math.sqrt(variance(recent))

    zscore = None
    if sd > 0:
        zscore = (values[-1] - avg) / sd

    # Indikator teknis hanya sinyal eksplorasi.
    signal = 0.0

    if e3[-1] > e8[-1]:
        signal += 0.25
    elif e3[-1] < e8[-1]:
        signal -= 0.25

    if macd > 0:
        signal += 0.20
    elif macd < 0:
        signal -= 0.20

    if r is not None:
        if r > 65:
            signal -= 0.10
        elif r < 35:
            signal += 0.10

    p = clamp(0.5 + signal)

    return {
        "rsi": r,
        "ema3": e3[-1],
        "ema5": e5[-1],
        "ema8": e8[-1],
        "macd": macd,
        "roc": roc,
        "zscore": zscore,
        "signal": signal,
        "probability": p
    }


# ---------------- PATTERN DNA ----------------

def ngram_analysis(seq):
    results = []

    for size in range(2, 9):
        patterns = Counter(
            tuple(seq[i:i + size])
            for i in range(len(seq) - size + 1)
        )

        repeated = [
            (''.join(pattern), count)
            for pattern, count in patterns.items()
            if count >= 2
        ]

        repeated.sort(key=lambda x: (-x[1], x[0]))

        for pattern, count in repeated[:2]:
            results.append((pattern, count))

    results.sort(key=lambda x: (-x[1], -len(x[0])))
    return results[:8]


# ---------------- MARKOV ----------------

def markov_analysis(seq, order):
    if len(seq) <= order:
        return None, 0

    context = tuple(seq[-order:])
    outcomes = []

    for i in range(len(seq) - order):
        if tuple(seq[i:i + order]) == context:
            outcomes.append(seq[i + order])

    if len(outcomes) < 2:
        return None, len(outcomes)

    # Bayesian smoothing dengan prior netral.
    probability = (outcomes.count("B") + 1) / (len(outcomes) + 2)
    return probability, len(outcomes)


# ---------------- CHANGE POINT ----------------

def change_point(seq):
    values = [1 if x == "B" else 0 for x in seq]

    if len(values) < 10:
        return None

    first = values[:10]
    second = values[10:]

    difference = mean(second) - mean(first)

    if abs(difference) >= 0.30:
        return difference

    return None


# ---------------- BACKTEST ----------------

def predict_probability(history):
    if len(history) < 6:
        return 0.5

    seq = history
    n = len(seq)

    p_frequency = (seq.count("B") + 1) / (n + 2)

    recent = seq[-8:]
    p_recent = (recent.count("B") + 1) / (len(recent) + 2)

    p_markov, support = markov_analysis(seq, 1)
    p_markov = p_markov if p_markov is not None else 0.5

    tech = technical_indicators(seq)["probability"]

    weights = [
        (p_frequency, 0.25),
        (p_recent, 0.35),
        (p_markov, 0.20 if support >= 3 else 0),
        (tech, 0.10)
    ]

    total = sum(w for _, w in weights)

    return sum(p * w for p, w in weights) / total


def auc_score(labels, scores):
    positives = sum(labels)
    negatives = len(labels) - positives

    if positives == 0 or negatives == 0:
        return None

    pairs = []
    for label, score in zip(labels, scores):
        pairs.append((score, label))

    pairs.sort(key=lambda x: x[0])

    rank_sum = 0
    i = 0

    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1

        average_rank = (i + 1 + j + 1) / 2

        for k in range(i, j + 1):
            if pairs[k][1] == 1:
                rank_sum += average_rank

        i = j + 1

    return (
        rank_sum - positives * (positives + 1) / 2
    ) / (positives * negatives)


def walk_forward(seq):
    predictions = []
    labels = []

    # Prediksi historis hanya menggunakan data sebelum target.
    for i in range(8, len(seq)):
        p = predict_probability(seq[:i])
        predictions.append(p)
        labels.append(1 if seq[i] == "B" else 0)

    if not labels:
        return None

    brier = mean([
        (p - y) ** 2
        for p, y in zip(predictions, labels)
    ])

    baseline = mean([
        (0.5 - y) ** 2
        for y in labels
    ])

    auc = auc_score(labels, predictions)

    return {
        "count": len(labels),
        "brier": brier,
        "baseline": baseline,
        "auc": auc
    }


# ---------------- RUN / RNG TESTS ----------------

def rng_tests(seq):
    values = [1 if x == "B" else 0 for x in seq]

    runs = 1
    for i in range(1, len(values)):
        if values[i] != values[i - 1]:
            runs += 1

    ac1 = autocorrelation(values, 1)
    ent = entropy_binary(values)

    return {
        "runs": runs,
        "entropy": ent,
        "autocorrelation": ac1
    }


# ---------------- DICE DATA ----------------

def dice_analysis(dice):
    digits = [int(x) for x in dice]
    counts = Counter(digits)

    return {
        "digits": digits,
        "counts": counts
    }


# ---------------- FINAL ENGINE ----------------

def analyze(games, dice):
    seq = [g["result"] for g in games]

    b = seq.count("B")
    k = seq.count("K")

    # Ensemble base models.
    p_frequency = (b + 1) / (len(seq) + 2)

    recent = seq[-8:]
    p_recent = (recent.count("B") + 1) / (len(recent) + 2)

    p_markov = {}
    for order in range(1, 6):
        p, support = markov_analysis(seq, order)
        p_markov[order] = (p, support)

    p1, s1 = p_markov[1]
    p2, s2 = p_markov[2]

    tech = technical_indicators(seq)

    # Markov hanya dipakai jika dukungan data cukup.
    weighted = [
        (p_frequency, 0.25),
        (p_recent, 0.35),
        (tech["probability"], 0.10)
    ]

    if p1 is not None and s1 >= 3:
        weighted.append((p1, 0.20))

    if p2 is not None and s2 >= 2:
        weighted.append((p2, 0.10))

    total = sum(w for _, w in weighted)
    pb = sum(p * w for p, w in weighted) / total
    pk = 1 - pb

    prediction = "B" if pb >= 0.5 else "K"

    # Streak
    streak = 1
    for i in range(len(seq) - 2, -1, -1):
        if seq[i] == seq[-1]:
            streak += 1
        else:
            break

    patterns = ngram_analysis(seq)
    rng = rng_tests(seq)
    validation = walk_forward(seq)
    cp = change_point(seq)
    dice = dice_analysis(dice)

    digit_counts = dice["counts"]

    lines = [
        "🎲 DADUGO V5000 ADAPTIVE ENGINE",
        "",
        "✅ DATA BERHASIL DIPROSES",
        f"History: {len(games)}/20",
        f"GAME {games[0]['id']} - {games[-1]['id']}",
        f"B: {b} | K: {k}",
        "",
        "🎲 DICE NUMBER LAB",
        f"Angka mentah: {''.join(map(str, dice['digits']))}",
        f"Jumlah digit: {len(dice['digits'])}",
        "Frekuensi digit: " + " | ".join(
            f"{i}:{digit_counts.get(i, 0)}"
            for i in range(1, 7)
        ),
        "",
        "🧬 PATTERN DNA",
        f"8 hasil terbaru: {''.join(recent)}"
    ]

    if patterns:
        lines += [
            f"{p} muncul {c} kali"
            for p, c in patterns[:5]
        ]
    else:
        lines.append("Belum ada pengulangan pola kuat.")

    lines += [
        "",
        "📈 TECHNICAL LAB",
        f"RSI-7: {tech['rsi']:.1f}" if tech["rsi"] is not None else "RSI-7: data kurang",
        f"EMA-3: {tech['ema3']:.3f}",
        f"EMA-5: {tech['ema5']:.3f}",
        f"EMA-8: {tech['ema8']:.3f}",
        f"MACD: {tech['macd']:.3f}",
        f"ROC-5: {tech['roc']:.1f}%" if tech["roc"] is not None else "ROC-5: data kurang",
        f"Z-Score: {tech['zscore']:.3f}" if tech["zscore"] is not None else "Z-Score: tidak tersedia",
        "",
        "🔗 MARKOV LAB"
    ]

    for order in range(1, 6):
        p, support = p_markov[order]
        if p is None:
            lines.append(f"Orde {order}: dukungan {support}, belum cukup")
        else:
            lines.append(
                f"Orde {order}: B {p * 100:.1f}% / K {(1-p) * 100:.1f}% "
                f"(data {support})"
            )

    lines += [
        "",
        "🧪 RNG & RANDOMNESS LAB",
        f"Jumlah runs: {rng['runs']}",
        f"Entropy: {rng['entropy']:.3f} bit",
        (
            f"Autokorelasi lag-1: {rng['autocorrelation']:.3f}"
            if rng["autocorrelation"] is not None
            else "Autokorelasi: tidak tersedia"
        ),
        (
            f"Change point indikasi: {cp:+.2f}"
            if cp is not None
            else "Change point: tidak terdeteksi"
        ),
        "",
        "🧠 WALK-FORWARD VALIDATION"
    ]

    if validation:
        lines.append(f"Prediksi diuji: {validation['count']}")

        if validation["count"] >= 8:
            lines.append(f"Brier Score: {validation['brier']:.3f}")
            lines.append(f"Baseline Brier: {validation['baseline']:.3f}")
        else:
            lines.append("Sampel terlalu sedikit untuk evaluasi kuat.")

        if validation["auc"] is not None and validation["count"] >= 8:
            lines.append(f"ROC-AUC: {validation['auc']:.3f}")
        else:
            lines.append("ROC-AUC: belum cukup data.")
    else:
        lines.append("Belum cukup data untuk backtest.")

    lines += [
        "",
        "📊 MODEL ENSEMBLE",
        f"Skor B: {pb * 100:.1f}%",
        f"Skor K: {pk * 100:.1f}%",
        "",
        "🔮 PREDIKSI BERIKUTNYA",
        f"{prediction} - {'BESAR' if prediction == 'B' else 'KECIL'}",
        "",
        "Catatan:",
        "RSI, EMA, MACD, ROC dan indikator lain diterapkan "
        "pada urutan B/K sebagai eksperimen statistik.",
        "Skor bukan peluang menang terkalibrasi dan bukan jaminan.",
        "Satu angka dadu terbaru belum cukup untuk menguji "
        "hubungan historis angka dengan B/K."
    ]

    return "\n".join(lines)


# ---------------- BOT FLOW ----------------

def handle(update):
    msg = update.get("message") or update.get("edited_message")

    if not msg:
        return

    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()

    if not text:
        return

    if text.startswith("/start"):
        send(
            chat,
            "🎲 DADUGO V5000 AKTIF\n\n"
            "Kirim 20 history GAME dalam satu pesan.\n"
            "Bot akan membaca history dahulu, lalu meminta angka dadu."
        )
        return

    if text.startswith("/cancel"):
        send(chat, "Proses dibatalkan. Kirim history baru untuk mulai.")
        return

    # Tahap angka dadu: wajib reply ke pesan permintaan bot.
    reply = msg.get("reply_to_message")

    if reply:
        games = decode_history(reply.get("text", ""))

        if games:
            if not re.fullmatch(r"[1-6]{2,3}", text):
                send(
                    chat,
                    "❌ Format angka tidak valid.\n"
                    "Kirim 2 atau 3 digit, setiap digit 1 sampai 6.\n"
                    "Contoh: 26 atau 253.",
                    msg["message_id"]
                )
                return

            send(chat, analyze(games, text))
            return

    # Tahap history.
    games, error = parse_history(text)

    if error:
        send(chat, "❌ HISTORY BELUM VALID\n\n" + error)
        return

    b = sum(g["result"] == "B" for g in games)
    k = sum(g["result"] == "K" for g in games)

    prompt = (
        "✅ HISTORY BERHASIL DIBACA: 20/20\n"
        f"GAME {games[0]['id']} - GAME {games[-1]['id']}\n"
        f"B: {b} | K: {k}\n\n"
        "👇 BALAS PESAN INI DENGAN ANGKA DADU TERAKHIR.\n"
        "Contoh: 26 atau 253\n\n"
        "Belum ada prediksi. Prediksi keluar setelah angka diterima.\n\n"
        + MARKER + encode_history(games)
    )

    send(chat, prompt, force=True)


# ---------------- VERCEL HANDLER ----------------

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = json.dumps({
            "status": "Bot webhook aktif",
            "engine": "Dadugo V5000"
        }).encode()

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if WEBHOOK_SECRET:
            supplied = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if supplied != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 100000:
                raise ValueError("Invalid request")

            update = json.loads(self.rfile.read(length).decode())
            handle(update)

        except Exception:
            pass

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')
