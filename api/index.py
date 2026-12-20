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

# =========================================================
# DADUGO V100000+++++
# =========================================================

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()

VERSION = "V100000+++++"
MARKER = "DADUGO_V100000_DATA:"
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
# TELEGRAM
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
# TIME ENGINE
# =========================================================

def now_wita():
    return datetime.now(WITA)

def format_time(timestamp):
    return datetime.fromtimestamp(
        timestamp, WITA
    ).strftime("%d-%m-%Y %H:%M:%S WITA")

def time_session(created_at, received_at):
    elapsed = max(0, int(received_at - created_at))

    return {
        "elapsed": elapsed,
        "created": format_time(created_at),
        "received": format_time(received_at),
        "remaining": max(0, TIME_LIMIT - elapsed)
    }

# =========================================================
# HISTORY ENCODING
# =========================================================

def encode_payload(games, created_at):
    payload = {
        "version": VERSION,
        "games": games,
        "created_at": created_at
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
        compressed = base64.urlsafe_b64decode(
            encoded.encode("ascii")
        )

        raw = zlib.decompress(compressed)
        payload = json.loads(raw.decode("utf-8"))

        games = payload.get("games")
        created_at = float(payload.get("created_at"))

        if not isinstance(games, list):
            return None

        if not MIN_HISTORY <= len(games) <= MAX_HISTORY:
            return None

        clean = []

        for item in games:
            if (
                isinstance(item, list)
                and len(item) == 2
                and str(item[1]).upper() in ("B", "K")
            ):
                clean.append([
                    str(item[0]),
                    str(item[1]).upper()
                ])

        if len(clean) < MIN_HISTORY:
            return None

        return {
            "games": clean,
            "created_at": created_at
        }

    except Exception:
        return None

# =========================================================
# HISTORY PARSER
# =========================================================

def parse_history(text):
    parsed = []

    for line in text.splitlines():
        match = GAME_RE.match(line)

        if not match:
            continue

        game_id = match.group(1)
        result = match.group(2).upper()

        parsed.append([game_id, result])

    # Hilangkan ID game duplikat.
    unique = {}

    for game_id, result in parsed:
        unique[game_id] = result

    games = [
        [game_id, result]
        for game_id, result in unique.items()
    ]

    return games[-MAX_HISTORY:]

def to_binary(games):
    return [
        1 if result == "B" else 0
        for _, result in games
    ]

# =========================================================
# BASIC HELPERS
# =========================================================

def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))

def smooth(values, strength=4.0):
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

    denominator = sum(
        (x - mean) ** 2 for x in seq
    )

    if denominator == 0:
        return 0.0

    numerator = sum(
        (seq[i] - mean) * (seq[i - lag] - mean)
        for i in range(lag, len(seq))
    )

    return numerator / denominator

def run_count(seq):
    if not seq:
        return 0

    return 1 + sum(
        seq[i] != seq[i - 1]
        for i in range(1, len(seq))
    )

def pattern_count(seq, size):
    counts = Counter(
        tuple(seq[i:i + size])
        for i in range(len(seq) - size + 1)
    )

    return sum(
        count >= 2
        for count in counts.values()
    )

def opposite(value):
    return 1 - value

# =========================================================
# RECENT TREND AND FREQUENCY
# =========================================================

def recent_model(seq, window):
    values = seq[-window:]

    if len(values) < 3:
        return 0.5, 0

    raw = smooth(values, 4)
    reliability = len(values) / (len(values) + 5)

    probability = (
        0.5 + (raw - 0.5) * reliability
    )

    return probability, len(values)

# =========================================================
# MARKOV ORDER 1-5
# =========================================================

def markov_model(seq, order):
    if len(seq) <= order:
        return 0.5, 0

    context = tuple(seq[-order:])
    following = []

    for i in range(order, len(seq)):
        previous = tuple(seq[i - order:i])

        if previous == context:
            following.append(seq[i])

    if not following:
        return 0.5, 0

    raw = smooth(following, 4)
    reliability = len(following) / (len(following) + 4)

    probability = (
        0.5 + (raw - 0.5) * reliability
    )

    return probability, len(following)

# =========================================================
# PATTERN DNA / N-GRAM 2-6
# =========================================================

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

    raw = smooth(following, 5)
    reliability = len(following) / (len(following) + 5)

    probability = (
        0.5 + (raw - 0.5) * reliability
    )

    return probability, len(following)

# =========================================================
# STREAK AND REVERSAL
# =========================================================

def streak_model(seq):
    last, current_length = streak_info(seq)

    if last is None:
        return 0.5, 0

    following = []

    for i in range(1, len(seq)):
        if seq[i - 1] != last:
            continue

        length = 1
        j = i - 2

        while j >= 0 and seq[j] == last:
            length += 1
            j -= 1

        if length == current_length:
            following.append(seq[i])

    if len(following) < 2:
        return 0.5, len(following)

    raw = smooth(following, 4)
    reliability = len(following) / (len(following) + 5)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(following)
    )

def alternation_model(seq):
    if len(seq) < 5:
        return 0.5, 0

    matches = []

    for i in range(2, len(seq)):
        previous_pair = tuple(seq[i - 2:i])

        if previous_pair == tuple(seq[-2:]):
            matches.append(seq[i])

    if len(matches) < 2:
        return 0.5, len(matches)

    raw = smooth(matches, 4)
    reliability = len(matches) / (len(matches) + 5)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(matches)
    )

# =========================================================
# PERIOD / CYCLE
# =========================================================

def period_model(seq):
    candidates = []

    for lag in range(2, min(10, len(seq) - 2)):
        total = len(seq) - lag

        if total < 5:
            continue

        matches = sum(
            seq[i] == seq[i - lag]
            for i in range(lag, len(seq))
        )

        candidates.append((
            matches / total,
            lag,
            total
        ))

    if not candidates:
        return 0.5, 0, None

    rate, lag, support = max(candidates)

    if rate < 0.70:
        return 0.5, support, lag

    expected = seq[-lag]
    strength = min(0.22, (rate - 0.5) * 0.45)

    probability = (
        0.5 + strength
        if expected == 1
        else 0.5 - strength
    )

    return probability, support, lag

# =========================================================
# GAP / WAITING-TIME PATTERN
# =========================================================

def gap_model(seq):
    if len(seq) < 6:
        return 0.5, 0

    last = seq[-1]
    current_gap = 0

    for value in reversed(seq):
        if value == last:
            break
        current_gap += 1

    historical_gaps = []
    gap = 0

    for value in seq:
        if value == last:
            historical_gaps.append(gap)
            gap = 0
        else:
            gap += 1

    if len(historical_gaps) < 3:
        return 0.5, len(historical_gaps)

    average_gap = sum(historical_gaps) / len(historical_gaps)

    # Perbandingan deskriptif, bukan hukum RNG.
    if current_gap > average_gap * 1.5:
        probability = 0.52 if last == 0 else 0.48
    elif current_gap < average_gap * 0.5:
        probability = 0.48 if last == 0 else 0.52
    else:
        probability = 0.5

    return probability, len(historical_gaps)

# =========================================================
# GAME ID LAST-DIGIT PATTERN
# =========================================================

def game_id_model(games):
    if len(games) < 6:
        return 0.5, 0

    try:
        endings = [
            int(game_id[-1])
            for game_id, _ in games
        ]

        results = [
            1 if result == "B" else 0
            for _, result in games
        ]

        current_digit = endings[-1]
        following = []

        for i in range(len(endings) - 1):
            if endings[i] == current_digit:
                following.append(results[i + 1])

        if len(following) < 2:
            return 0.5, len(following)

        raw = smooth(following, 5)
        reliability = len(following) / (len(following) + 5)

        return (
            0.5 + (raw - 0.5) * reliability,
            len(following)
        )

    except Exception:
        return 0.5, 0

# =========================================================
# MASTER ENSEMBLE
# =========================================================

def predict(seq, games):
    models = [
        ("Recent 5", recent_model(seq, 5), 0.12),
        ("Recent 10", recent_model(seq, 10), 0.10),

        ("Markov 1", markov_model(seq, 1), 0.12),
        ("Markov 2", markov_model(seq, 2), 0.10),
        ("Markov 3", markov_model(seq, 3), 0.08),
        ("Markov 4", markov_model(seq, 4), 0.05),
        ("Markov 5", markov_model(seq, 5), 0.04),

        ("DNA 2", dna_model(seq, 2), 0.08),
        ("DNA 3", dna_model(seq, 3), 0.08),
        ("DNA 4", dna_model(seq, 4), 0.06),
        ("DNA 5", dna_model(seq, 5), 0.04),
        ("DNA 6", dna_model(seq, 6), 0.03),

        ("Streak", streak_model(seq), 0.06),
        ("Alternation", alternation_model(seq), 0.04),
        ("Gap", gap_model(seq), 0.03),
        ("Game ID ending", game_id_model(games), 0.03)
    ]

    total_weight = 0.0
    total_score = 0.0
    active = []

    for name, (probability, support), weight in models:
        if support <= 0:
            continue

        adjusted_weight = weight * min(
            1.0,
            support / 3.0
        )

        total_weight += adjusted_weight
        total_score += probability * adjusted_weight

        active.append({
            "name": name,
            "probability": probability,
            "support": support
        })

    period_probability, period_support, period_lag = (
        period_model(seq)
    )

    if period_support >= 5 and period_probability != 0.5:
        weight = 0.04
        total_weight += weight
        total_score += period_probability * weight

        active.append({
            "name": "Period",
            "probability": period_probability,
            "support": period_support
        })

    if total_weight:
        probability = total_score / total_weight
    else:
        probability = 0.5

    # Regularisasi untuk history pendek.
    sample_factor = min(1.0, len(seq) / 25.0)

    probability = 0.5 + (
        probability - 0.5
    ) * sample_factor

    return clamp(probability), active, period_lag

# =========================================================
# BACKTEST CHRONOLOGICAL
# =========================================================

def brier(items):
    if not items:
        return None

    return sum(
        (probability - actual) ** 2
        for probability, actual in items
    ) / len(items)

def backtest(games):
    seq = to_binary(games)

    model_results = []
    last_results = []
    reverse_results = []
    majority_results = []
    neutral_results = []

    start = max(8, len(seq) // 2)

    for index in range(start, len(seq)):
        train_seq = seq[:index]
        train_games = games[:index]
        actual = seq[index]

        probability, _, _ = predict(
            train_seq,
            train_games
        )

        last_p = 0.75 if train_seq[-1] == 1 else 0.25
        reverse_p = 0.75 if train_seq[-1] == 0 else 0.25

        rate = sum(train_seq) / len(train_seq)

        if rate > 0.5:
            majority_p = 0.75
        elif rate < 0.5:
            majority_p = 0.25
        else:
            majority_p = 0.5

        model_results.append((probability, actual))
        last_results.append((last_p, actual))
        reverse_results.append((reverse_p, actual))
        majority_results.append((majority_p, actual))
        neutral_results.append((0.5, actual))

    return {
        "count": len(model_results),
        "model": brier(model_results),
        "last": brier(last_results),
        "reverse": brier(reverse_results),
        "majority": brier(majority_results),
        "neutral": brier(neutral_results)
    }

# =========================================================
# DICE ENDING / DIGIT ANALYSIS
# =========================================================

def dice_analysis(raw):
    if not re.fullmatch(r"\d{2,3}", raw or ""):
        return None

    digits = [int(char) for char in raw]

    counts = Counter(digits)

    pairs = [
        raw[i:i + 2]
        for i in range(len(raw) - 1)
    ]

    triples = [
        raw[i:i + 3]
        for i in range(len(raw) - 2)
    ]

    return {
        "raw": raw,
        "digits": digits,
        "sum": sum(digits),
        "first": digits[0],
        "last": digits[-1],
        "even": sum(x % 2 == 0 for x in digits),
        "odd": sum(x % 2 != 0 for x in digits),
        "counts": counts,
        "pairs": pairs,
        "triples": triples
    }

# =========================================================
# FULL ANALYSIS REPORT
# =========================================================

def analyze(games, dice_text, created_at, received_at):
    seq = to_binary(games)

    probability, active, period_lag = predict(seq, games)
    tests = backtest(games)

    last, streak = streak_info(seq)
    dice = dice_analysis(dice_text)
    session = time_session(created_at, received_at)

    # Selalu keluarkan B atau K untuk history valid.
    if probability > 0.5:
        prediction = "B"
    elif probability < 0.5:
        prediction = "K"
    else:
        prediction = "B" if seq[-1] == 0 else "K"

    direction_score = abs(probability - 0.5) * 200

    lines = [
        f"🧠 DADUGO {VERSION}",
        "━━━━━━━━━━━━━━━━━━━━",
        "📊 ANALISIS 20 HISTORY",
        f"Game dianalisis: {len(games)}",
        f"Besar: {sum(seq)} | Kecil: {len(seq) - sum(seq)}",
        f"Urutan: {' '.join('B' if x else 'K' for x in seq)}",
        f"5 terakhir: {' '.join('B' if x else 'K' for x in seq[-5:])}",
        f"10 terakhir: {' '.join('B' if x else 'K' for x in seq[-10:])}",
        f"Streak: {'B' if last else 'K'} x{streak}",
        f"Pergantian hasil: {run_count(seq)}",
        "",
        "🔬 POLA END / EKOR",
        f"Ujung hasil 2: {''.join('B' if x else 'K' for x in seq[-2:])}",
        f"Ujung hasil 3: {''.join('B' if x else 'K' for x in seq[-3:])}",
        f"Ujung hasil 4: {''.join('B' if x else 'K' for x in seq[-4:])}",
        f"Ujung hasil 5: {''.join('B' if x else 'K' for x in seq[-5:])}",
        f"Pengulangan pola 2: {pattern_count(seq, 2)}",
        f"Pengulangan pola 3: {pattern_count(seq, 3)}",
        f"Pengulangan pola 4: {pattern_count(seq, 4)}",
        f"Pengulangan pola 5: {pattern_count(seq, 5)}",
        "",
        "🧬 AI PATTERN ENGINE",
        f"Model aktif: {len(active)}",
        f"Markov orde 1-5: aktif",
        f"DNA ukuran 2-6: aktif",
        f"Streak dan reversal: aktif",
        f"Alternation/zigzag: aktif",
        f"Gap/waiting-time: aktif",
        f"Game ID ending: aktif",
        f"Periode kandidat: {period_lag if period_lag else 'belum ditemukan'}",
        f"Entropy: {entropy(seq):.3f}",
        f"Autokorelasi lag 1: {autocorrelation(seq, 1):.3f}" if autocorrelation(seq, 1) is not None else "Autokorelasi lag 1: data kurang",
        f"Autokorelasi lag 2: {autocorrelation(seq, 2):.3f}" if autocorrelation(seq, 2) is not None else "Autokorelasi lag 2: data kurang",
        f"Autokorelasi lag 3: {autocorrelation(seq, 3):.3f}" if autocorrelation(seq, 3) is not None else "Autokorelasi lag 3: data kurang",
        "",
        "🧪 WALK-FORWARD TEST",
        f"Jumlah pengujian: {tests['count']}",
        f"Model: {tests['model']:.4f}" if tests["model"] is not None else "Model: -",
        f"Ikuti terakhir: {tests['last']:.4f}" if tests["last"] is not None else "Ikuti terakhir: -",
        f"Kebalikan terakhir: {tests['reverse']:.4f}" if tests["reverse"] is not None else "Kebalikan terakhir: -",
        f"Mayoritas: {tests['majority']:.4f}" if tests["majority"] is not None else "Mayoritas: -",
        f"Netral: {tests['neutral']:.4f}" if tests["neutral"] is not None else "Netral: -",
        "",
        "🎲 ANALISIS DADU"
    ]

    if dice:
        counts = ", ".join(
            f"{digit}:{count}"
            for digit, count in sorted(dice["counts"].items())
        )

        lines.extend([
            f"Angka mentah: {dice['raw']}",
            f"Digit: {' '.join(map(str, dice['digits']))}",
            f"Digit awal: {dice['first']}",
            f"Digit akhir: {dice['last']}",
            f"Jumlah digit: {dice['sum']}",
            f"Genap: {dice['even']} | Ganjil: {dice['odd']}",
            f"Frekuensi digit: {counts}",
            f"Pasangan: {', '.join(dice['pairs'])}",
            f"Triplet: {', '.join(dice['triples']) if dice['triples'] else '-'}"
        ])

    lines.extend([
        "",
        "⏰ ANALISIS JAM",
        f"History diterima: {session['created']}",
        f"Dadu diterima: {session['received']}",
        f"Jarak waktu: {session['elapsed']} detik",
        f"Sisa batas sesi: {session['remaining']} detik",
        "Zona waktu: WITA (UTC+8)",
        "Pola jam tiap GAME: perlu timestamp masing-masing game.",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🎯 PREDIKSI: {prediction}",
        f"Skor arah: {direction_score:.1f}/100",
        f"Skor mentah B: {probability * 100:.1f}",
        f"Skor mentah K: {(1 - probability) * 100:.1f}",
        "",
        "Catatan: skor bukan peluang menang.",
        "Pola yang ditemukan belum tentu pola prediktif.",
        "Angka dadu dianalisis terpisah karena belum ada pasangan data dadu dan hasil B/K historis.",
        "RNG bisa tetap acak."
    ])

    return "\n".join(lines)

# =========================================================
# BOT UPDATE
# =========================================================

def process_update(update):
    message = (
        update.get("message")
        or update.get("edited_message")
    )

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
            "Kirim 8 sampai 20 history.\n\n"
            "Contoh:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Bot akan membaca seluruh history.\n"
            "Kemudian balas pesan bot dengan angka dadu 2 atau 3 digit.\n"
            "Batas waktu: 3 menit."
        )
        return

    # TAHAP 2: angka dadu harus membalas pesan prompt.
    reply = message.get("reply_to_message")

    if reply:
        payload = decode_payload(reply.get("text", ""))

        if payload:
            received_at = time.time()
            created_at = payload["created_at"]

            if received_at - created_at > TIME_LIMIT:
                send_message(
                    chat_id,
                    "⌛ SESI KEDALUWARSA\n\n"
                    "Waktu 3 menit telah habis.\n"
                    "Kirim ulang history terbaru untuk memulai sesi baru."
                )
                return

            if not re.fullmatch(r"\d{2,3}", text):
                send_message(
                    chat_id,
                    "⚠️ Angka dadu harus 2 atau 3 digit.\n"
                    "Contoh: 26 atau 253.\n"
                    "Balas pesan permintaan dadu lagi."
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

    # TAHAP 1: terima history.
    games = parse_history(text)

    if len(games) < MIN_HISTORY:
        send_message(
            chat_id,
            "⚠️ HISTORY BELUM VALID\n\n"
            "Kirim minimal 8 dan maksimal 20 game.\n"
            "Format:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Pastikan setiap baris mempunyai ID GAME dan B/K."
        )
        return

    created_at = time.time()
    marker = MARKER + encode_payload(games, created_at)

    prompt = (
        f"✅ {len(games)} HISTORY BERHASIL DIBACA\n\n"
        f"🧠 DADUGO {VERSION}\n"
        "Analisis seluruh pola sedang disiapkan.\n\n"
        "🎲 Sekarang kirim angka dadu 2 atau 3 digit.\n"
        "Contoh: 26 atau 253.\n\n"
        "⏰ Batas waktu 180 detik sejak history diterima.\n"
        "⚠️ WAJIB tekan Reply/Balas pada pesan ini.\n\n"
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
                "X-Telegram-Bot-Api-Secret-Token",
                ""
            )

            if secret != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > 1_000_000:
                raise ValueError("Invalid request size")

            raw = self.rfile.read(length)
            update = json.loads(raw.decode("utf-8"))

            process_update(update)

            body = b'{"ok":true}'

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        except Exception:
            body = b'{"ok":false}'

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format, *args):
        return
