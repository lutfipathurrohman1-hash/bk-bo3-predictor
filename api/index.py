
import os
import re
import json
import time
import math
import zlib
import base64
import urllib.request
from datetime import datetime, timezone, timedelta
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()

VERSION = "V12000"
MARKER = "DADUGO_V12000_DATA:"
MAX_HISTORY = 20
MIN_HISTORY = 8
TIME_LIMIT = 180
WITA = timezone(timedelta(hours=8))

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：\-]\s*([BK])\b",
    re.IGNORECASE
)

MARKER_RE = re.compile(
    re.escape(MARKER) + r"([A-Za-z0-9_\-=]+)"
)


# =========================================================
# TELEGRAM API
# =========================================================

def telegram(method, payload):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram API error.")

    return result


def send_message(chat_id, text, reply_to=None, force_reply=False):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True
    }

    if reply_to:
        payload["reply_to_message_id"] = reply_to

    if force_reply:
        payload["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Kirim angka dadu 2 atau 3 digit"
        }

    telegram("sendMessage", payload)


# =========================================================
# TIME
# =========================================================

def now_wita():
    return datetime.now(WITA)


def format_time(timestamp):
    dt = datetime.fromtimestamp(timestamp, WITA)
    return dt.strftime("%H:%M:%S WITA")


# =========================================================
# HISTORY DATA
# =========================================================

def encode_payload(games, created_at):
    payload = {
        "games": games,
        "created_at": created_at,
        "version": VERSION
    }

    raw = json.dumps(
        payload,
        separators=(",", ":")
    ).encode("utf-8")

    compressed = zlib.compress(raw, 9)

    return base64.urlsafe_b64encode(
        compressed
    ).decode("ascii")


def decode_payload(text):
    match = MARKER_RE.search(text or "")

    if not match:
        return None

    try:
        encoded = match.group(1)
        compressed = base64.urlsafe_b64decode(encoded)
        raw = zlib.decompress(compressed)
        payload = json.loads(raw.decode("utf-8"))

        games = payload.get("games")
        created_at = float(payload.get("created_at"))

        if not isinstance(games, list):
            return None

        if not MIN_HISTORY <= len(games) <= MAX_HISTORY:
            return None

        if not isinstance(created_at, (int, float)):
            return None

        clean = []

        for game in games:
            if (
                isinstance(game, list)
                and len(game) == 2
                and str(game[1]).upper() in ("B", "K")
            ):
                clean.append([
                    str(game[0]),
                    str(game[1]).upper()
                ])

        if len(clean) < MIN_HISTORY:
            return None

        return {
            "games": clean,
            "created_at": created_at
        }

    except Exception:
        return None


def parse_history(text):
    games = []

    for line in text.splitlines():
        match = GAME_RE.match(line)

        if match:
            game_id = match.group(1)
            result = match.group(2).upper()
            games.append([game_id, result])

    # Buang ID duplikat, pertahankan kemunculan terakhir.
    unique = {}

    for game_id, result in games:
        unique[game_id] = result

    result = [
        [game_id, outcome]
        for game_id, outcome in unique.items()
    ]

    return result[-MAX_HISTORY:]


def to_binary(games):
    return [
        1 if result == "B" else 0
        for _, result in games
    ]


# =========================================================
# STATISTICS
# =========================================================

def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def smooth(values, strength=3.0):
    if not values:
        return 0.5

    return (
        sum(values) + 0.5 * strength
    ) / (
        len(values) + strength
    )


def streak_info(seq):
    if not seq:
        return None, 0

    last = seq[-1]
    count = 0

    for value in reversed(seq):
        if value != last:
            break
        count += 1

    return last, count


def entropy(seq):
    if not seq:
        return 0.0

    p = sum(seq) / len(seq)

    if p <= 0 or p >= 1:
        return 0.0

    return -(
        p * math.log2(p)
        + (1 - p) * math.log2(1 - p)
    )


def autocorrelation(seq, lag):
    if len(seq) <= lag + 2:
        return None

    mean = sum(seq) / len(seq)
    denominator = sum((x - mean) ** 2 for x in seq)

    if denominator == 0:
        return 0.0

    numerator = sum(
        (seq[i] - mean) * (seq[i - lag] - mean)
        for i in range(lag, len(seq))
    )

    return numerator / denominator


def repeated_patterns(seq, size):
    counts = Counter(
        tuple(seq[i:i + size])
        for i in range(len(seq) - size + 1)
    )

    return sum(1 for count in counts.values() if count >= 2)


# =========================================================
# AI PATTERN COMPONENTS
# =========================================================

def recent_model(seq, window):
    values = seq[-window:]

    if len(values) < 3:
        return 0.5, 0

    probability = smooth(values, 4)
    reliability = len(values) / (len(values) + 5)

    return (
        0.5 + (probability - 0.5) * reliability,
        len(values)
    )


def markov_model(seq, order):
    if len(seq) <= order:
        return 0.5, 0

    context = tuple(seq[-order:])
    following = []

    for i in range(order, len(seq)):
        if tuple(seq[i - order:i]) == context:
            following.append(seq[i])

    if not following:
        return 0.5, 0

    probability = smooth(following, 4)
    reliability = len(following) / (len(following) + 4)

    return (
        0.5 + (probability - 0.5) * reliability,
        len(following)
    )


def dna_model(seq, size):
    if len(seq) <= size:
        return 0.5, 0

    context = tuple(seq[-size:])
    following = []

    for i in range(size, len(seq)):
        if tuple(seq[i - size:i]) == context:
            following.append(seq[i])

    if len(following) < 2:
        return 0.5, len(following)

    probability = smooth(following, 5)
    reliability = len(following) / (len(following) + 5)

    return (
        0.5 + (probability - 0.5) * reliability,
        len(following)
    )


def streak_model(seq):
    last, length = streak_info(seq)

    if last is None:
        return 0.5, 0

    following = []

    for i in range(1, len(seq)):
        if seq[i - 1] != last:
            continue

        run = 1
        j = i - 2

        while j >= 0 and seq[j] == last:
            run += 1
            j -= 1

        if run == length:
            following.append(seq[i])

    if len(following) < 2:
        return 0.5, len(following)

    probability = smooth(following, 4)
    reliability = len(following) / (len(following) + 5)

    return (
        0.5 + (probability - 0.5) * reliability,
        len(following)
    )


def period_model(seq):
    candidates = []

    for lag in range(2, min(9, len(seq) - 2)):
        matches = sum(
            seq[i] == seq[i - lag]
            for i in range(lag, len(seq))
        )

        total = len(seq) - lag

        if total >= 5:
            candidates.append((matches / total, lag, total))

    if not candidates:
        return 0.5, 0, None

    rate, lag, support = max(candidates)

    if rate < 0.70:
        return 0.5, support, lag

    predicted = seq[-lag]
    strength = min(0.25, (rate - 0.5) * 0.5)

    probability = (
        0.5 + strength if predicted == 1
        else 0.5 - strength
    )

    return probability, support, lag


# =========================================================
# ENSEMBLE PREDICTION
# =========================================================

def predict(seq):
    models = [
        ("Recent 5", recent_model(seq, 5), 0.18),
        ("Recent 10", recent_model(seq, 10), 0.12),
        ("Markov 1", markov_model(seq, 1), 0.16),
        ("Markov 2", markov_model(seq, 2), 0.13),
        ("Markov 3", markov_model(seq, 3), 0.09),
        ("DNA 3", dna_model(seq, 3), 0.10),
        ("DNA 4", dna_model(seq, 4), 0.08),
        ("Streak", streak_model(seq), 0.07)
    ]

    total_weight = 0.0
    total_score = 0.0
    active = []

    for name, (probability, support), weight in models:
        if support <= 0:
            continue

        adjusted_weight = weight * min(1.0, support / 3.0)

        total_weight += adjusted_weight
        total_score += probability * adjusted_weight

        active.append((name, probability, support))

    period_probability, period_support, period_lag = period_model(seq)

    if period_support >= 5 and period_probability != 0.5:
        weight = 0.05
        total_weight += weight
        total_score += period_probability * weight

        active.append((
            "Period",
            period_probability,
            period_support
        ))

    if total_weight <= 0:
        probability = 0.5
    else:
        probability = total_score / total_weight

    # Kurangi keyakinan karena sampel pendek.
    sample_factor = min(1.0, len(seq) / 25.0)

    probability = 0.5 + (
        probability - 0.5
    ) * sample_factor

    return clamp(probability), active, period_lag


# =========================================================
# WALK-FORWARD TEST
# =========================================================

def brier(predictions):
    if not predictions:
        return None

    return sum(
        (p - actual) ** 2
        for p, actual in predictions
    ) / len(predictions)


def backtest(seq):
    model = []
    follow_last = []
    reverse_last = []
    majority = []
    neutral = []

    start = max(8, len(seq) // 2)

    for i in range(start, len(seq)):
        train = seq[:i]
        actual = seq[i]

        probability, _, _ = predict(train)

        last_p = 0.75 if train[-1] else 0.25
        reverse_p = 0.75 if not train[-1] else 0.25

        rate = sum(train) / len(train)

        if rate > 0.5:
            majority_p = 0.75
        elif rate < 0.5:
            majority_p = 0.25
        else:
            majority_p = 0.5

        model.append((probability, actual))
        follow_last.append((last_p, actual))
        reverse_last.append((reverse_p, actual))
        majority.append((majority_p, actual))
        neutral.append((0.5, actual))

    return {
        "count": len(model),
        "model": brier(model),
        "last": brier(follow_last),
        "reverse": brier(reverse_last),
        "majority": brier(majority),
        "neutral": brier(neutral)
    }


# =========================================================
# DICE
# =========================================================

def dice_analysis(raw):
    if not re.fullmatch(r"\d{2,3}", raw or ""):
        return None

    digits = [int(x) for x in raw]

    return {
        "raw": raw,
        "digits": digits,
        "sum": sum(digits),
        "counts": Counter(digits),
        "pairs": [
            raw[i:i + 2]
            for i in range(len(raw) - 1)
        ]
    }


# =========================================================
# REPORT
# =========================================================

def analyze(games, dice_text, created_at, received_at):
    seq = to_binary(games)

    probability, active_models, period_lag = predict(seq)
    tests = backtest(seq)

    last, streak = streak_info(seq)

    b_count = sum(seq)
    k_count = len(seq) - b_count

    # Selalu keluarkan arah B/K jika history valid.
    # Jika skornya tepat netral, gunakan pemecah seri
    # yang transparan, bukan klaim keunggulan statistik.
    if probability > 0.5:
        prediction = "B"
    elif probability < 0.5:
        prediction = "K"
    else:
        prediction = "K" if seq[-1] == 1 else "B"

    signal_strength = abs(probability - 0.5) * 200

    dice = dice_analysis(dice_text)

    current_time = format_time(received_at)
    history_time = format_time(created_at)
    elapsed = max(0, int(received_at - created_at))

    lines = [
        f"🧠 DADUGO {VERSION}",
        "━━━━━━━━━━━━━━━━━━━━",
        "📊 ANALISIS SELURUH HISTORY",
        f"Jumlah game: {len(games)}",
        f"Besar: {b_count} | Kecil: {k_count}",
        f"Urutan: {' '.join('B' if x else 'K' for x in seq)}",
        f"5 terbaru: {' '.join('B' if x else 'K' for x in seq[-5:])}",
        f"10 terbaru: {' '.join('B' if x else 'K' for x in seq[-10:])}",
        f"Streak terakhir: {'B' if last else 'K'} x{streak}",
        "",
        "🔬 AI PATTERN ANALYZER",
        f"Model aktif: {len(active_models)}",
        f"DNA pola 2: {repeated_patterns(seq, 2)}",
        f"DNA pola 3: {repeated_patterns(seq, 3)}",
        f"DNA pola 4: {repeated_patterns(seq, 4)}",
        f"DNA pola 5: {repeated_patterns(seq, 5)}",
        f"Entropy: {entropy(seq):.3f}",
        f"Autokorelasi lag 1: {autocorrelation(seq, 1):.3f}" if autocorrelation(seq, 1) is not None else "Autokorelasi lag 1: data kurang",
        f"Autokorelasi lag 2: {autocorrelation(seq, 2):.3f}" if autocorrelation(seq, 2) is not None else "Autokorelasi lag 2: data kurang",
        f"Periode kandidat: {period_lag if period_lag else 'belum terdeteksi'}",
        "",
        "🧪 WALK-FORWARD TEST",
        f"Jumlah tes: {tests['count']}",
        f"Model: {tests['model']:.4f}" if tests["model"] is not None else "Model: -",
        f"Ikuti terakhir: {tests['last']:.4f}" if tests["last"] is not None else "Ikuti terakhir: -",
        f"Kebalikan terakhir: {tests['reverse']:.4f}" if tests["reverse"] is not None else "Kebalikan terakhir: -",
        f"Mayoritas: {tests['majority']:.4f}" if tests["majority"] is not None else "Mayoritas: -",
        f"Netral 50:50: {tests['neutral']:.4f}" if tests["neutral"] is not None else "Netral 50:50: -",
        "",
        "🎲 ANALISIS ANGKA DADU"
    ]

    if dice:
        counts = ", ".join(
            f"{digit}:{count}"
            for digit, count in sorted(dice["counts"].items())
        )

        lines.extend([
            f"Angka: {dice['raw']}",
            f"Digit: {' '.join(map(str, dice['digits']))}",
            f"Jumlah digit: {dice['sum']}",
            f"Frekuensi: {counts}",
            f"Pasangan: {', '.join(dice['pairs'])}"
        ])
    else:
        lines.append("Angka dadu tidak valid.")

    lines.extend([
        "",
        "⏰ ANALISIS WAKTU SESI",
        f"History diterima: {history_time}",
        f"Angka dadu diterima: {current_time}",
        f"Jarak waktu: {elapsed} detik",
        "Batas pengiriman: 180 detik",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🎯 ARAH PREDIKSI: {prediction}",
        f"Skor arah model: {signal_strength:.1f}/100",
        f"Skor mentah B: {probability * 100:.1f}%",
        f"Skor mentah K: {(1 - probability) * 100:.1f}%",
        "",
        "Skor bukan peluang menang yang terjamin.",
        "Prediksi selalu ditampilkan untuk history valid, tetapi kekuatan sinyal bisa lemah.",
        "Data dadu belum membuktikan hubungan dengan hasil B/K.",
        "Waktu sesi bukan pola jam setiap GAME.",
        "RNG bisa tetap acak."
    ])

    return "\n".join(lines)


# =========================================================
# UPDATE HANDLER
# =========================================================

def process_update(update):
    message = update.get("message") or update.get("edited_message")

    if not message:
        return

    chat_id = message.get("chat", {}).get("id")

    if not chat_id:
        return

    text = (message.get("text") or "").strip()

    if not text:
        return

    message_id = message.get("message_id")

    if text.startswith("/start"):
        send_message(
            chat_id,
            f"🎲 DADUGO {VERSION} AKTIF\n\n"
            "Kirim 8 sampai 20 history.\n"
            "Format contoh:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Setelah itu balas pesan bot dengan angka dadu 2 atau 3 digit.\n"
            "Batas waktu: 3 menit sejak history diterima."
        )
        return

    # Tahap kedua: angka dadu sebagai Reply.
    reply = message.get("reply_to_message")

    if reply:
        payload = decode_payload(reply.get("text", ""))

        if payload:
            received_at = time.time()
            created_at = payload["created_at"]
            elapsed = received_at - created_at

            if elapsed > TIME_LIMIT:
                send_message(
                    chat_id,
                    "⌛ WAKTU HABIS!\n\n"
                    "Batas 3 menit sejak history diterima sudah lewat.\n"
                    "Kirim ulang 20 history terbaru untuk memulai sesi baru."
                )
                return

            if not re.fullmatch(r"\d{2,3}", text):
                send_message(
                    chat_id,
                    "⚠️ Angka dadu harus 2 atau 3 digit.\n"
                    "Contoh: 26 atau 253.\n"
                    "Balas kembali pesan permintaan angka dadu."
                )
                return

            report = analyze(
                payload["games"],
                text,
                created_at,
                received_at
            )

            send_message(chat_id, report)
            return

    # Tahap pertama: baca history.
    games = parse_history(text)

    if len(games) < MIN_HISTORY:
        send_message(
            chat_id,
            "⚠️ History belum valid.\n\n"
            "Kirim minimal 8 dan maksimal 20 baris.\n"
            "Contoh:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Pastikan setiap baris memiliki GAME dan huruf B/K."
        )
        return

    created_at = time.time()
    marker = MARKER + encode_payload(games, created_at)

    prompt = (
        f"✅ {len(games)} HISTORY BERHASIL DIBACA\n\n"
        "🧠 AI mulai menganalisis seluruh history.\n"
        "⏰ Batas waktu pengiriman dadu: 3 MENIT.\n\n"
        "Sekarang kirim angka dadu terakhir (2 atau 3 digit).\n"
        "Contoh: 26 atau 253.\n\n"
        "⚠️ WAJIB tekan Reply/Balas pada pesan ini.\n"
        "Jika lewat 180 detik, sesi akan kedaluwarsa.\n\n"
        f"{marker}"
    )

    send_message(
        chat_id,
        prompt,
        reply_to=message_id,
        force_reply=True
    )


# =========================================================
# VERCEL HANDLER
# =========================================================

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = json.dumps({
            "status": "Bot webhook aktif",
            "version": VERSION,
            "time_limit_seconds": TIME_LIMIT
        }).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if WEBHOOK_SECRET:
            secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if secret != WEBHOOK
