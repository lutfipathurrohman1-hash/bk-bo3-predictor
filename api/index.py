
import os
import re
import json
import math
import zlib
import base64
import urllib.request
import urllib.error
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()

MARKER = "DADUGO_V11000_DATA:"
MAX_HISTORY = 20
MIN_HISTORY = 8

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：\-]\s*([BK])\b",
    re.IGNORECASE
)

MARKER_RE = re.compile(
    re.escape(MARKER) + r"([A-Za-z0-9_\-=]+)"
)


# ---------------------------------------------------------
# TELEGRAM
# ---------------------------------------------------------

def telegram_request(method, payload):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    body = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram API menolak permintaan.")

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

    telegram_request("sendMessage", payload)


# ---------------------------------------------------------
# HISTORY ENCODING
# ---------------------------------------------------------

def encode_history(games):
    raw = json.dumps(
        games,
        separators=(",", ":")
    ).encode("utf-8")

    compressed = zlib.compress(raw, 9)

    return base64.urlsafe_b64encode(
        compressed
    ).decode("ascii")


def decode_history(text):
    if not text:
        return None

    match = MARKER_RE.search(text)
    if not match:
        return None

    try:
        compressed = base64.urlsafe_b64decode(
            match.group(1).encode("ascii")
        )
        raw = zlib.decompress(compressed)
        games = json.loads(raw.decode("utf-8"))

        if not isinstance(games, list):
            return None

        if not 1 <= len(games) <= MAX_HISTORY:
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

        return clean if clean else None

    except Exception:
        return None


# ---------------------------------------------------------
# HISTORY PARSER
# ---------------------------------------------------------

def parse_history(text):
    games = []

    for line in text.splitlines():
        match = GAME_RE.match(line)

        if not match:
            continue

        game_id = match.group(1)
        result = match.group(2).upper()

        games.append([game_id, result])

    # Hilangkan duplikat berdasarkan ID game.
    unique = {}
    for game_id, result in games:
        unique[game_id] = result

    games = [
        [game_id, result]
        for game_id, result in unique.items()
    ]

    # Ambil maksimal 20 game paling baru sesuai urutan pesan.
    return games[-MAX_HISTORY:]


def to_binary(games):
    return [1 if result == "B" else 0 for _, result in games]


def color(value):
    return "B" if value >= 0.5 else "K"


def opposite(value):
    return 0 if value == 1 else 1


# ---------------------------------------------------------
# STATISTICAL HELPERS
# ---------------------------------------------------------

def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def smoothed_probability(values, prior=0.5, strength=2.0):
    if not values:
        return prior

    total = sum(values)

    return (
        total + prior * strength
    ) / (
        len(values) + strength
    )


def current_streak(seq):
    if not seq:
        return None, 0

    last = seq[-1]
    count = 0

    for value in reversed(seq):
        if value != last:
            break
        count += 1

    return last, count


def binary_entropy(seq):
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

    left = seq[:-lag]
    right = seq[lag:]

    mean = sum(seq) / len(seq)

    numerator = sum(
        (a - mean) * (b - mean)
        for a, b in zip(left, right)
    )

    denominator = sum(
        (x - mean) ** 2
        for x in seq
    )

    if denominator == 0:
        return 0.0

    return numerator / denominator


def run_count(seq):
    if not seq:
        return 0

    return 1 + sum(
        seq[i] != seq[i - 1]
        for i in range(1, len(seq))
    )


def repeated_patterns(seq, size):
    counts = Counter(
        tuple(seq[i:i + size])
        for i in range(len(seq) - size + 1)
    )

    return counts


# ---------------------------------------------------------
# PREDICTION COMPONENTS
# ---------------------------------------------------------

def component_recent(seq, window):
    values = seq[-window:]

    if len(values) < 3:
        return 0.5, 0

    raw = smoothed_probability(values, 0.5, 4.0)
    reliability = len(values) / (len(values) + 5.0)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(values)
    )


def component_markov(seq, order):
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

    raw = smoothed_probability(following, 0.5, 3.0)
    reliability = len(following) / (len(following) + 4.0)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(following)
    )


def component_pattern_dna(seq, size):
    if len(seq) <= size:
        return 0.5, 0

    context = tuple(seq[-size:])
    following = []

    for i in range(size, len(seq)):
        if tuple(seq[i - size:i]) == context:
            following.append(seq[i])

    if len(following) < 2:
        return 0.5, len(following)

    raw = smoothed_probability(following, 0.5, 4.0)
    reliability = len(following) / (len(following) + 5.0)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(following)
    )


def component_streak(seq):
    last, length = current_streak(seq)

    if last is None:
        return 0.5, 0

    following = []

    # Cari streak historis dengan warna dan panjang yang sama.
    for i in range(1, len(seq)):
        previous_color = seq[i - 1]

        run_length = 1
        j = i - 2

        while j >= 0 and seq[j] == previous_color:
            run_length += 1
            j -= 1

        if previous_color == last and run_length == length:
            following.append(seq[i])

    if len(following) < 2:
        return 0.5, len(following)

    raw = smoothed_probability(following, 0.5, 4.0)
    reliability = len(following) / (len(following) + 5.0)

    return (
        0.5 + (raw - 0.5) * reliability,
        len(following)
    )


def component_period(seq):
    candidates = []

    for lag in range(2, min(9, len(seq) - 2)):
        matches = 0
        total = 0

        for i in range(lag, len(seq)):
            total += 1
            if seq[i] == seq[i - lag]:
                matches += 1

        if total >= 5:
            rate = matches / total
            candidates.append((rate, lag, total))

    if not candidates:
        return 0.5, 0, None

    rate, best_lag, support = max(candidates)

    # Jangan gunakan periode yang kecocokannya lemah.
    if rate < 0.70:
        return 0.5, support, best_lag

    predicted = seq[-best_lag]
    strength = min(0.35, (rate - 0.5) * 0.7)

    probability = (
        0.5 + strength
        if predicted == 1
        else 0.5 - strength
    )

    return probability, support, best_lag


def predict_probability(seq):
    components = []

    definitions = [
        ("Recent 5", component_recent(seq, 5), 0.18),
        ("Recent 10", component_recent(seq, 10), 0.12),
        ("Markov 1", component_markov(seq, 1), 0.16),
        ("Markov 2", component_markov(seq, 2), 0.14),
        ("Markov 3", component_markov(seq, 3), 0.10),
        ("DNA 3", component_pattern_dna(seq, 3), 0.10),
        ("DNA 4", component_pattern_dna(seq, 4), 0.08),
        ("Streak", component_streak(seq), 0.07),
    ]

    total_weight = 0.0
    weighted_probability = 0.0

    for name, (probability, support), weight in definitions:
        # Komponen tanpa bukti tidak diberi pengaruh.
        if support <= 0:
            continue

        effective_weight = weight * min(
            1.0,
            support / 3.0
        )

        total_weight += effective_weight
        weighted_probability += (
            probability * effective_weight
        )

        components.append({
            "name": name,
            "probability": probability,
            "support": support
        })

    period_probability, period_support, period_lag = (
        component_period(seq)
    )

    if period_support >= 5 and period_probability != 0.5:
        effective_weight = 0.05
        total_weight += effective_weight
        weighted_probability += (
            period_probability * effective_weight
        )

        components.append({
            "name": "Period",
            "probability": period_probability,
            "support": period_support
        })

    if total_weight <= 0:
        return 0.5, components, period_lag

    probability = weighted_probability / total_weight

    # Shrink hasil ke netral karena sampel hanya 20 history.
    sample_factor = min(1.0, len(seq) / 25.0)
    probability = 0.5 + (
        probability - 0.5
    ) * sample_factor

    return clamp(probability), components, period_lag


# ---------------------------------------------------------
# WALK-FORWARD BACKTEST
# ---------------------------------------------------------

def brier_score(predictions):
    if not predictions:
        return None

    return sum(
        (probability - actual) ** 2
        for probability, actual in predictions
    ) / len(predictions)


def walk_forward_test(seq):
    model_results = []
    last_results = []
    inverse_results = []
    majority_results = []
    neutral_results = []

    start = max(8, len(seq) // 2)

    for index in range(start, len(seq)):
        train = seq[:index]
        actual = seq[index]

        model_probability, _, _ = predict_probability(train)

        last_probability = (
            0.75 if train[-1] == 1 else 0.25
        )

        inverse_probability = (
            0.75 if train[-1] == 0 else 0.25
        )

        majority = (
            sum(train) / len(train)
        )

        majority_probability = (
            0.75 if majority > 0.5
            else 0.25 if majority < 0.5
            else 0.5
        )

        model_results.append((model_probability, actual))
        last_results.append((last_probability, actual))
        inverse_results.append((inverse_probability, actual))
        majority_results.append((majority_probability, actual))
        neutral_results.append((0.5, actual))

    return {
        "count": len(model_results),
        "model": brier_score(model_results),
        "last": brier_score(last_results),
        "inverse": brier_score(inverse_results),
        "majority": brier_score(majority_results),
        "neutral": brier_score(neutral_results)
    }


# ---------------------------------------------------------
# DICE ANALYSIS
# ---------------------------------------------------------

def analyze_dice(dice_text):
    if not re.fullmatch(r"\d{2,3}", dice_text or ""):
        return None

    digits = [int(char) for char in dice_text]

    digit_counts = Counter(digits)

    pairs = [
        dice_text[i:i + 2]
        for i in range(len(dice_text) - 1)
    ]

    return {
        "raw": dice_text,
        "digits": digits,
        "sum": sum(digits),
        "counts": digit_counts,
        "pairs": pairs
    }


# ---------------------------------------------------------
# FULL REPORT
# ---------------------------------------------------------

def analyze(games, dice_text):
    seq = to_binary(games)

    b_count = sum(seq)
    k_count = len(seq) - b_count

    recent5 = seq[-5:]
    recent10 = seq[-10:]

    streak_color, streak_length = current_streak(seq)

    entropy = binary_entropy(seq)
    runs = run_count(seq)

    ac1 = autocorrelation(seq, 1)
    ac2 = autocorrelation(seq, 2)
    ac3 = autocorrelation(seq, 3)

    probability, components, period_lag = (
        predict_probability(seq)
    )

    test = walk_forward_test(seq)

    baselines = [
        value for key, value in test.items()
        if key in ("last", "inverse", "majority", "neutral")
        and value is not None
    ]

    best_baseline = min(baselines) if baselines else None

    enough_test = test["count"] >= 6

    has_edge = (
        enough_test
        and test["model"] is not None
        and best_baseline is not None
        and test["model"] < best_baseline - 0.01
        and abs(probability - 0.5) >= 0.06
    )

    if not has_edge:
        prediction = "NETRAL"
        decision = (
            "Belum ada bukti backtest yang cukup "
            "untuk mengungguli strategi dasar."
        )
    elif probability >= 0.56:
        prediction = "B"
        decision = "Model memiliki keunggulan historis terbatas."
    elif probability <= 0.44:
        prediction = "K"
        decision = "Model memiliki keunggulan historis terbatas."
    else:
        prediction = "NETRAL"
        decision = "Skor model terlalu dekat dengan netral."

    pattern_counts = {}
    for size in range(2, 6):
        counts = repeated_patterns(seq, size)
        repeated = [
            (pattern, count)
            for pattern, count in counts.items()
            if count >= 2
        ]
        pattern_counts[size] = len(repeated)

    dice = analyze_dice(dice_text)

    lines = [
        "🧠 DADUGO V11000 AI ANALYZER",
        "━━━━━━━━━━━━━━━━━━━━",
        f"History dianalisis: {len(games)} game",
        f"Urutan: {' '.join('B' if x else 'K' for x in seq)}",
        "",
        "📊 ANALISIS 20 HISTORY",
        f"Besar: {b_count} | Kecil: {k_count}",
        f"5 terbaru: {' '.join('B' if x else 'K' for x in recent5)}",
        f"10 terbaru: {' '.join('B' if x else 'K' for x in recent10)}",
        f"Streak sekarang: {color(streak_color) if streak_color is not None else '-'} x{streak_length}",
        f"Entropy: {entropy:.3f}",
        f"Pergantian run: {runs}",
        "",
        "🔬 ANALISIS POLA",
        f"Markov/DNA aktif: {len(components)} komponen",
        f"Pola berulang ukuran 2: {pattern_counts[2]}",
        f"Pola berulang ukuran 3: {pattern_counts[3]}",
        f"Pola berulang ukuran 4: {pattern_counts[4]}",
        f"Pola berulang ukuran 5: {pattern_counts[5]}",
        f"Autokorelasi lag 1: {ac1:.3f}" if ac1 is not None else "Autokorelasi lag 1: data kurang",
        f"Autokorelasi lag 2: {ac2:.3f}" if ac2 is not None else "Autokorelasi lag 2: data kurang",
        f"Autokorelasi lag 3: {ac3:.3f}" if ac3 is not None else "Autokorelasi lag 3: data kurang",
        f"Periode kandidat: {period_lag if period_lag else 'belum terdeteksi'}",
        "",
        "🧪 WALK-FORWARD TEST",
        f"Jumlah pengujian: {test['count']}",
        f"Model Brier: {test['model']:.4f}" if test["model"] is not None else "Model Brier: -",
        f"Ikuti hasil terakhir: {test['last']:.4f}" if test["last"] is not None else "Ikuti hasil terakhir: -",
        f"Balik hasil terakhir: {test['inverse']:.4f}" if test["inverse"] is not None else "Balik hasil terakhir: -",
        f"Mayoritas: {test['majority']:.4f}" if test["majority"] is not None else "Mayoritas: -",
        f"Netral 50:50: {test['neutral']:.4f}" if test["neutral"] is not None else "Netral 50:50: -",
        "",
        "🎲 ANALISIS DADU"
    ]

    if dice:
        counts_text = ", ".join(
            f"{digit}:{count}"
            for digit, count in sorted(dice["counts"].items())
        )

        lines.extend([
            f"Angka mentah: {dice['raw']}",
            f"Digit: {' '.join(map(str, dice['digits']))}",
            f"Jumlah digit: {dice['sum']}",
            f"Frekuensi digit: {counts_text}",
            f"Pasangan digit: {', '.join(dice['pairs'])}"
        ])
    else:
        lines.append("Data dadu tidak valid.")

    lines.extend([
        "",
        "⏰ ANALISIS JAM",
        "Timestamp tiap GAME tidak tersedia.",
        "Siklus jam belum bisa diuji secara valid.",
        "",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🎯 HASIL: {prediction}",
        f"Skor model: {probability * 100:.1f}/100",
        decision,
        "",
        "Catatan: skor model bukan peluang menang.",
        "Analisis dadu belum menjadi prediktor B/K karena belum ada pasangan data dadu dan hasil historis.",
        "Hasil dadu/RNG bisa tetap acak."
    ])

    return "\n".join(lines)


# ---------------------------------------------------------
# TELEGRAM UPDATE HANDLER
# ---------------------------------------------------------

def process_update(update):
    message = update.get("message") or update.get("edited_message")

    if not message:
        return

    chat = message.get("chat", {})
    chat_id = chat.get("id")

    if not chat_id:
        return

    text = (message.get("text") or "").strip()
    message_id = message.get("message_id")

    if not text:
        return

    if text.startswith("/start"):
        send_message(
            chat_id,
            "🎲 DADUGO V11000 aktif.\n\n"
            "Kirim maksimal 20 history dengan format:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Setelah itu bot akan meminta angka dadu 2 atau 3 digit.\n"
            "Balas langsung pesan permintaan angka dadu tersebut."
        )
        return

    # Tahap kedua: angka dadu harus berupa balasan ke pesan prompt.
    reply = message.get("reply_to_message")

    if reply:
        reply_text = reply.get("text") or ""
        games = decode_history(reply_text)

        if games:
            if not re.fullmatch(r"\d{2,3}", text):
                send_message(
                    chat_id,
                    "⚠️ Angka dadu harus 2 atau 3 digit angka.\n"
                    "Contoh: 26 atau 253.\n"
                    "Balas kembali pesan permintaan angka dadu."
                )
                return

            report = analyze(games, text)
            send_message(chat_id, report)
            return

    # Tahap pertama: terima history.
    games = parse_history(text)

    if len(games) < MIN_HISTORY:
        send_message(
            chat_id,
            "⚠️ History belum valid atau jumlahnya kurang.\n\n"
            "Kirim minimal 8 dan maksimal 20 baris dengan format:\n"
            "GAME 487 : B 2-0 3.00\n"
            "GAME 486 : K 1-2 2.00\n\n"
            "Huruf B/K harus ada di setiap baris."
        )
        return

    marker = MARKER + encode_history(games)

    prompt = (
        f"✅ {len(games)} history berhasil dibaca.\n"
        "Saya akan menganalisis seluruh history tersebut.\n\n"
        "Sekarang kirim angka dadu terakhir (2 atau 3 digit).\n"
        "Contoh: 26 atau 253.\n\n"
        "⚠️ Tekan Reply/Balas pada pesan ini saat mengirim angka.\n\n"
        f"{marker}"
    )

    send_message(
        chat_id,
        prompt,
        reply_to=message_id,
        force_reply=True
    )


# ---------------------------------------------------------
# VERCEL SERVERLESS HANDLER
# ---------------------------------------------------------

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = json.dumps({
            "status": "Bot webhook aktif",
            "version": "V11000"
        }).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if WEBHOOK_SECRET:
            received_secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )

            if received_secret != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 1_000_000:
                raise ValueError("Ukuran request tidak valid.")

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
