import os
import re
import json
import zlib
import base64
import math
import logging
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler

# =========================================================
# DADUGO V10000+++++
# Symmetric Pattern Research Engine
# =========================================================

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MARKER = "DADUGO_V10000_DATA:"

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)(?:\s+.*)?$",
    re.I
)

logging.basicConfig(level=logging.INFO)


# =========================================================
# TELEGRAM API
# =========================================================

def tg(method, data):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram API gagal")

    return result.get("result")


def send(chat, message, reply=None, force=False):
    data = {
        "chat_id": chat,
        "text": message
    }

    if reply:
        data["reply_to_message_id"] = reply

    if force:
        data["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Contoh: 253"
        }

    return tg("sendMessage", data)


# =========================================================
# HISTORY PARSER
# =========================================================

def parse_history(raw_text):
    games = []
    ids = set()
    errors = []

    for line in raw_text.splitlines():
        if not re.match(r"^\s*GAME\b", line, re.I):
            continue

        match = GAME_RE.fullmatch(line)

        if not match:
            errors.append(line.strip())
            continue

        game_id = int(match.group(1))
        result = match.group(2).upper()

        if game_id in ids:
            return None, f"GAME {game_id} terduplikasi."

        ids.add(game_id)

        games.append({
            "id": game_id,
            "result": result
        })

    if errors:
        return None, (
            "Format GAME salah:\n" +
            "\n".join(errors[:5])
        )

    if len(games) < 20:
        return None, (
            f"Hanya terbaca {len(games)} GAME. "
            "Minimal 20 diperlukan."
        )

    games.sort(key=lambda item: item["id"])

    for i in range(1, len(games)):
        if games[i]["id"] <= games[i - 1]["id"]:
            return None, "Urutan GAME tidak valid."

    return games[-20:], None


# =========================================================
# TEMPORARY HISTORY ENCODING
# =========================================================

def encode_history(games):
    raw = json.dumps(
        games,
        separators=(",", ":")
    ).encode("utf-8")

    compressed = zlib.compress(raw, 9)

    return base64.urlsafe_b64encode(
        compressed
    ).decode("ascii")


def decode_history(message):
    if not message or MARKER not in message:
        return None

    try:
        token = message.split(MARKER, 1)[1].split()[0]

        compressed = base64.urlsafe_b64decode(
            token.encode("ascii")
        )

        games = json.loads(
            zlib.decompress(compressed).decode("utf-8")
        )

        if not isinstance(games, list) or len(games) != 20:
            return None

        for game in games:
            if not isinstance(game, dict):
                return None

            if game.get("result") not in ("B", "K"):
                return None

            if not isinstance(game.get("id"), int):
                return None

        return games

    except Exception:
        return None


# =========================================================
# BASIC STATISTICS
# =========================================================

def mean(values):
    return sum(values) / len(values) if values else 0.0


def entropy(sequence):
    if not sequence:
        return 0.0

    counts = Counter(sequence)
    total = len(sequence)

    return -sum(
        (count / total) * math.log2(count / total)
        for count in counts.values()
        if count
    )


def autocorrelation(sequence, lag=1):
    values = [
        1.0 if value == "B" else 0.0
        for value in sequence
    ]

    if len(values) <= lag + 2:
        return None

    left = values[:-lag]
    right = values[lag:]

    ml = mean(left)
    mr = mean(right)

    numerator = sum(
        (a - ml) * (b - mr)
        for a, b in zip(left, right)
    )

    denominator = math.sqrt(
        sum((x - ml) ** 2 for x in left) *
        sum((x - mr) ** 2 for x in right)
    )

    if denominator == 0:
        return None

    return numerator / denominator


# =========================================================
# MARKOV CONTEXT ENGINE
# =========================================================

def context_model(sequence, order):
    """
    Mencari konteks terakhir yang pernah muncul.
    Menghitung hasil setelah konteks tersebut.
    Tidak menggunakan mayoritas total B/K.
    """

    if len(sequence) <= order:
        return None, 0

    context = tuple(sequence[-order:])
    following = []

    for index in range(len(sequence) - order):
        observed = tuple(
            sequence[index:index + order]
        )

        if observed == context:
            following.append(sequence[index + order])

    support = len(following)

    if support == 0:
        return None, 0

    b_count = following.count("B")

    # Bayesian smoothing dengan prior simetris 50/50.
    raw_probability = (
        b_count + 2
    ) / (
        support + 4
    )

    # Dukungan kecil otomatis ditarik mendekati 50/50.
    reliability = support / (support + 4)

    probability = (
        0.5 +
        (raw_probability - 0.5) * reliability
    )

    return probability, support


def markov_lab(sequence):
    output = []

    for order in range(1, 6):
        probability, support = context_model(
            sequence,
            order
        )

        output.append({
            "order": order,
            "probability": probability,
            "support": support
        })

    return output


# =========================================================
# PATTERN DNA ENGINE
# =========================================================

def pattern_dna(sequence):
    """
    Mencari pola yang sama dan memeriksa hasil setelahnya.
    Pola tanpa hasil lanjutan tidak dianggap sinyal.
    """

    results = []

    for size in range(2, 7):
        if len(sequence) <= size:
            continue

        current = tuple(sequence[-size:])
        following = []

        for index in range(len(sequence) - size):
            found = tuple(
                sequence[index:index + size]
            )

            if found == current:
                following.append(
                    sequence[index + size]
                )

        if following:
            results.append({
                "pattern": "".join(current),
                "support": len(following),
                "b": following.count("B"),
                "k": following.count("K")
            })

    return results


# =========================================================
# STREAK ANALYSIS
# =========================================================

def streak_info(sequence):
    if not sequence:
        return "-", 0

    last = sequence[-1]
    count = 0

    for value in reversed(sequence):
        if value != last:
            break

        count += 1

    return last, count


def streak_followup(sequence):
    """
    Mengamati hasil setelah streak dengan panjang sama
    atau lebih panjang pada data sebelumnya.
    """

    last, length = streak_info(sequence)
    following = []

    for index in range(len(sequence) - length):
        segment = sequence[index:index + length]

        if len(set(segment)) != 1:
            continue

        if segment[0] != last:
            continue

        # Hanya ambil streak yang benar-benar dimulai.
        if index > 0 and sequence[index - 1] == last:
            continue

        following.append(sequence[index + length])

    if not following:
        return None, 0

    b = following.count("B")
    n = len(following)

    probability = (b + 2) / (n + 4)

    return probability, n


# =========================================================
# REGIME & RNG DIAGNOSTICS
# =========================================================

def change_point(sequence):
    if len(sequence) < 12:
        return None

    first = sequence[:10]
    recent = sequence[10:]

    p1 = first.count("B") / len(first)
    p2 = recent.count("B") / len(recent)

    difference = p2 - p1

    if abs(difference) >= 0.30:
        return difference

    return None


def run_statistics(sequence):
    if not sequence:
        return {
            "runs": 0,
            "longest": 0,
            "switches": 0
        }

    runs = 1
    longest = 1
    current = 1

    for index in range(1, len(sequence)):
        if sequence[index] == sequence[index - 1]:
            current += 1
        else:
            runs += 1
            current = 1

        longest = max(longest, current)

    return {
        "runs": runs,
        "longest": longest,
        "switches": runs - 1
    }


def rng_diagnostics(sequence):
    return {
        "entropy": entropy(sequence),
        "lag1": autocorrelation(sequence, 1),
        "lag2": autocorrelation(sequence, 2),
        "lag3": autocorrelation(sequence, 3),
        "runs": run_statistics(sequence),
        "change": change_point(sequence)
    }


# =========================================================
# DICE NUMBER LAB
# =========================================================

def dice_lab(dice):
    digits = [int(char) for char in dice]
    counts = Counter(digits)

    pairs = []

    if len(digits) >= 2:
        pairs.append(
            f"{digits[0]}{digits[1]}"
        )

    triplet = None

    if len(digits) == 3:
        triplet = "".join(map(str, digits))

    return {
        "digits": digits,
        "counts": counts,
        "pairs": pairs,
        "triplet": triplet,
        "sum": sum(digits),
        "unique": len(set(digits))
    }


# =========================================================
# TECHNICAL ANALOGY LAB
# =========================================================

def ema(values, period):
    if not values:
        return []

    alpha = 2 / (period + 1)
    result = [values[0]]

    for value in values[1:]:
        result.append(
            alpha * value +
            (1 - alpha) * result[-1]
        )

    return result


def technical_lab(sequence):
    values = [
        1.0 if value == "B" else 0.0
        for value in sequence
    ]

    e3 = ema(values, 3)
    e8 = ema(values, 8)

    changes = [
        values[index] - values[index - 1]
        for index in range(1, len(values))
    ]

    recent = changes[-7:]

    gains = [
        max(value, 0)
        for value in recent
    ]

    losses = [
        max(-value, 0)
        for value in recent
    ]

    avg_gain = mean(gains)
    avg_loss = mean(losses)

    if avg_loss == 0:
        rsi = 100 if avg_gain > 0 else 50
    else:
        rsi = 100 - (
            100 / (1 + avg_gain / avg_loss)
        )

    roc = None

    if len(values) >= 6:
        roc = values[-1] - values[-6]

    return {
        "rsi": rsi,
        "ema3": e3[-1],
        "ema8": e8[-1],
        "macd": e3[-1] - e8[-1],
        "roc": roc
    }


# =========================================================
# MAIN PREDICTION ENGINE
# =========================================================

def model_probability(sequence):
    """
    Symmetric ensemble.

    Tidak memakai:
    - Total B/K sebagai prediktor.
    - Sisi hasil terakhir sebagai aturan otomatis.
    - Aturan wajib membalik streak.
    - Angka dadu terbaru sebagai hubungan palsu.

    Hanya menggunakan pola historis dengan dukungan.
    """

    if len(sequence) < 8:
        return 0.5

    evidence = []

    # Markov adaptif orde 1-5.
    for order in range(1, 6):
        probability, support = context_model(
            sequence,
            order
        )

        if probability is None:
            continue

        if support < 2:
            continue

        # Bobot berdasarkan dukungan dan sedikit
        # preferensi pada konteks yang lebih panjang.
        weight = (
            math.sqrt(support) *
            (1 + order * 0.10)
        )

        evidence.append((
            probability - 0.5,
            weight
        ))

    # Pattern DNA: pola terakhir dan hasil lanjutannya.
    dna = pattern_dna(sequence)

    for item in dna:
        support = item["support"]

        if support < 2:
            continue

        raw = (
            item["b"] + 2
        ) / (
            support + 4
        )

        reliability = support / (support + 4)

        probability = (
            0.5 +
            (raw - 0.5) * reliability
        )

        weight = math.sqrt(support) * 0.75

        evidence.append((
            probability - 0.5,
            weight
        ))

    # Streak hanya digunakan jika ada contoh historis.
    streak_probability, streak_support = (
        streak_followup(sequence)
    )

    if streak_probability is not None and streak_support >= 2:
        evidence.append((
            streak_probability - 0.5,
            math.sqrt(streak_support) * 0.60
        ))

    if not evidence:
        return 0.5

    total_weight = sum(
        weight for _, weight in evidence
    )

    if total_weight <= 0:
        return 0.5

    deviation = sum(
        signal * weight
        for signal, weight in evidence
    ) / total_weight

    # Batasi kekuatan sinyal agar sampel kecil
    # tidak menghasilkan keyakinan berlebihan.
    deviation = max(
        -0.20,
        min(0.20, deviation)
    )

    return 0.5 + deviation


# =========================================================
# WALK-FORWARD VALIDATION
# =========================================================

def walk_forward(sequence):
    predictions = []
    actual = []

    for index in range(8, len(sequence)):
        training = sequence[:index]

        probability = model_probability(training)

        predictions.append(probability)
        actual.append(
            1 if sequence[index] == "B" else 0
        )

    if not actual:
        return None

    brier = mean([
        (p - y) ** 2
        for p, y in zip(predictions, actual)
    ])

    baseline = mean([
        (0.5 - y) ** 2
        for y in actual
    ])

    correct = 0

    for p, y in zip(predictions, actual):
        if p > 0.5 and y == 1:
            correct += 1
        elif p < 0.5 and y == 0:
            correct += 1
        elif p == 0.5:
            # Netral tidak dihitung sebagai kemenangan.
            pass

    return {
        "count": len(actual),
        "brier": brier,
        "baseline": baseline,
        "correct": correct,
        "accuracy": correct / len(actual),
        "predicted_b": sum(p > 0.5 for p in predictions),
        "predicted_k": sum(p < 0.5 for p in predictions),
        "neutral": sum(p == 0.5 for p in predictions)
    }


# =========================================================
# FINAL ANALYSIS
# =========================================================

def analyze(games, dice):
    sequence = [
        game["result"]
        for game in games
    ]

    b_count = sequence.count("B")
    k_count = sequence.count("K")

    probability = model_probability(sequence)

    # NETRAL jika sinyal tidak cukup kuat.
    if probability >= 0.56:
        prediction = "B"
    elif probability <= 0.44:
        prediction = "K"
    else:
        prediction = "NETRAL"

    confidence = abs(probability - 0.5) * 200

    last, streak = streak_info(sequence)

    markov_results = markov_lab(sequence)
    dna_results = pattern_dna(sequence)

    structure = rng_diagnostics(sequence)
    technical = technical_lab(sequence)

    validation = walk_forward(sequence)
    dice_data = dice_lab(dice)

    digit_counts = dice_data["counts"]

    lines = [
        "🎲 DADUGO V10000+++++",
        "ADVANCED PATTERN & RNG RESEARCH",
        "",
        "✅ HISTORY VALID",
        f"Total GAME: {len(games)}/20",
        f"GAME {games[0]['id']} - {games[-1]['id']}",
        f"B: {b_count} | K: {k_count}",
        "",
        "🎲 DICE NUMBER ENGINE",
        f"Angka terbaru: {dice}",
        f"Jumlah digit: {len(dice)}",
        f"Jumlah angka: {dice_data['sum']}",
        f"Digit unik: {dice_data['unique']}",
        "Frekuensi digit: " + " | ".join(
            f"{number}:{digit_counts.get(number, 0)}"
            for number in range(1, 7)
        ),
        f"Pasangan: {dice_data['pairs']}",
        f"Triplet: {dice_data['triplet'] or '-'}",
        "",
        "🧬 PATTERN DNA"
    ]

    if dna_results:
        for item in dna_results:
            lines.append(
                f"{item['pattern']} → "
                f"B:{item['b']} K:{item['k']} "
                f"(n={item['support']})"
            )
    else:
        lines.append(
            "Belum ditemukan pola berulang dengan hasil lanjutan."
        )

    lines += [
        "",
        "🔗 MARKOV ADAPTIVE ENGINE"
    ]

    for item in markov_results:
        p = item["probability"]

        if p is None:
            lines.append(
                f"Orde {item['order']}: "
                f"belum ada pola pendukung"
            )
        else:
            lines.append(
                f"Orde {item['order']}: "
                f"B {p * 100:.1f}% / "
                f"K {(1 - p) * 100:.1f}% "
                f"(n={item['support']})"
            )

    lines += [
        "",
        "🔄 STREAK ANALYSIS",
        f"Streak terakhir: {last} x{streak}"
    ]

    streak_p, streak_n = streak_followup(sequence)

    if streak_p is not None:
        lines.append(
            f"Contoh historis setelah streak: {streak_n}"
        )
        lines.append(
            f"Distribusi lanjutan: "
            f"B {streak_p * 100:.1f}% / "
            f"K {(1 - streak_p) * 100:.1f}%"
        )
    else:
        lines.append(
            "Belum ada cukup contoh streak pembanding."
        )

    lines += [
        "",
        "🧪 RNG DIAGNOSTICS",
        f"Entropy: {structure['entropy']:.3f} bit",
        f"Run count: {structure['runs']['runs']}",
        f"Longest run: {structure['runs']['longest']}",
        f"Pergantian B/K: {structure['runs']['switches']}"
    ]

    for lag in (1, 2, 3):
        value = structure[f"lag{lag}"]

        lines.append(
            f"Autokorelasi lag-{lag}: "
            f"{value:.3f}" if value is not None
            else f"Autokorelasi lag-{lag}: tidak tersedia"
        )

    if structure["change"] is not None:
        lines.append(
            f"Perubahan distribusi indikatif: "
            f"{structure['change']:+.2f}"
        )
    else:
        lines.append(
            "Change point: tidak terdeteksi"
        )

    lines += [
        "",
        "📈 TECHNICAL ANALOGY LAB",
        f"RSI-7: {technical['rsi']:.1f}",
        f"EMA-3: {technical['ema3']:.3f}",
        f"EMA-8: {technical['ema8']:.3f}",
        f"MACD: {technical['macd']:.3f}",
        (
            f"ROC-5: {technical['roc']:.3f}"
            if technical["roc"] is not None
            else "ROC: data kurang"
        ),
        "",
        "🧠 WALK-FORWARD VALIDATION"
    ]

    if validation:
        lines += [
            f"Prediksi diuji: {validation['count']}",
            f"Benar: {validation['correct']}",
            f"Accuracy: {validation['accuracy'] * 100:.1f}%",
            f"Brier Score: {validation['brier']:.3f}",
            f"Baseline 50/50: {validation['baseline']:.3f}",
            (
                "Prediksi B/K/Netral: "
                f"{validation['predicted_b']}/"
                f"{validation['predicted_k']}/"
                f"{validation['neutral']}"
            )
        ]

        if validation["count"] < 12:
            lines.append(
                "Peringatan: sampel pengujian masih kecil."
            )
    else:
        lines.append(
            "Data pengujian belum cukup."
        )

    lines += [
        "",
        "🛡️ ANTI-MAJORITY CHECK",
        "Total B/K tidak digunakan sebagai prediktor.",
        "Tidak ada aturan otomatis mengikuti hasil terakhir.",
        "Tidak ada aturan otomatis membalik streak.",
        "",
        "📊 MODEL SCORE",
        f"B: {probability * 100:.1f}%",
        f"K: {(1 - probability) * 100:.1f}%",
        f"Kekuatan sinyal: {confidence:.1f}%",
        "",
        "🔮 HASIL AKHIR"
    ]

    if prediction == "B":
        lines.append("B — BESAR")
    elif prediction == "K":
        lines.append("K — KECIL")
    else:
        lines.append(
            "NETRAL — bukti pola belum cukup kuat."
        )

    lines += [
        "",
        "⚠️ CATATAN PENTING",
        "Skor model bukan probabilitas kemenangan terkalibrasi.",
        "20 history terlalu sedikit untuk memastikan pola RNG.",
        "Angka dadu terbaru hanya dianalisis secara deskriptif.",
        "Hubungan dadu dan B/K memerlukan data pasangan historis.",
        "Analisis ini tidak membongkar RNG Telegram.",
        "Tidak ada jaminan hasil prediksi."
    ]

    return "\n".join(lines)


# =========================================================
# TELEGRAM MESSAGE FLOW
# =========================================================

def handle(update):
    message = (
        update.get("message") or
        update.get("edited_message")
    )

    if not message:
        return

    chat = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    if not text:
        return

    if text.startswith("/start"):
        send(
            chat,
            "🎲 DADUGO V10000+++++ AKTIF\n\n"
            "1. Kirim 20 history GAME.\n"
            "2. Bot meminta angka dadu terakhir.\n"
            "3. BALAS pesan bot dengan 2 atau 3 digit.\n"
            "4. Bot menjalankan analisis lengkap.\n\n"
            "Contoh angka: 26 atau 253\n\n"
            "Prediksi tidak dijamin benar."
        )
        return

    if text.startswith("/cancel"):
        send(
            chat,
            "Proses dibatalkan.\n"
            "Kirim history baru untuk memulai lagi."
        )
        return

    # Tahap kedua: angka dadu harus membalas prompt.
    reply = message.get("reply_to_message")

    if reply:
        games = decode_history(
            reply.get("text", "")
        )

        if games:
            if not re.fullmatch(r"[1-6]{2,3}", text):
                send(
                    chat,
                    "❌ ANGKA DADU TIDAK VALID\n\n"
                    "Kirim 2 atau 3 digit.\n"
                    "Setiap digit harus 1 sampai 6.\n\n"
                    "Contoh: 26 atau 253",
                    message["message_id"]
                )
                return

            send(
                chat,
                analyze(games, text)
            )
            return

    # Tahap pertama: baca history.
    games, error = parse_history(text)

    if error:
        send(
            chat,
            "❌ HISTORY BELUM VALID\n\n" + error
        )
        return

    b_count = sum(
        game["result"] == "B"
        for game in games
    )

    k_count = sum(
        game["result"] == "K"
        for game in games
    )

    prompt = (
        "✅ HISTORY BERHASIL DIBACA: 20/20\n"
        f"GAME {games[0]['id']} - GAME {games[-1]['id']}\n"
        f"B: {b_count} | K: {k_count}\n\n"
        "👇 BALAS PESAN INI DENGAN ANGKA DADU TERAKHIR.\n"
        "Contoh: 26 atau 253\n\n"
        "Belum ada prediksi.\n\n"
        + MARKER + encode_history(games)
    )

    send(
        chat,
        prompt,
        force=True
    )


# =========================================================
# VERCEL WEBHOOK
# =========================================================

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = json.dumps({
            "status": "Bot webhook aktif",
            "engine": "Dadugo V10000+++++"
        }).encode("utf-8")

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/json"
        )
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if WEBHOOK_SECRET:
            supplied = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token",
                ""
            )

            if supplied != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > 100000:
                raise ValueError("Request tidak valid")

            raw = self.rfile.read(length)

            update = json.loads(
                raw.decode("utf-8")
            )

            handle(update)

        except Exception:
            logging.exception(
                "Dadugo webhook error"
            )

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/json"
        )
        self.end_headers()
        self.wfile.write(b'{"ok":true}')
