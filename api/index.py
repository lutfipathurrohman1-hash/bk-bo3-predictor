import os
import re
import json
import zlib
import base64
import math
import urllib.request
import urllib.parse
from http.server import BaseHTTPRequestHandler
from collections import Counter

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

VERSION = "V200000+++++"
MARKER = "DADUGO_V200000_DATA:"
MAX_GAMES = 20


# =========================
# TELEGRAM API
# =========================

def telegram(method, data):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    payload = urllib.parse.urlencode(data).encode()

    req = urllib.request.Request(url, data=payload)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode())


def send_message(chat_id, text, reply_markup=None, reply_to=None):
    data = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true"
    }

    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)

    if reply_to:
        data["reply_to_message_id"] = reply_to

    return telegram("sendMessage", data)


# =========================
# PARSER HISTORY
# =========================

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：\-]\s*([BK])\b",
    re.IGNORECASE
)


def parse_history(raw):
    games = []

    for line in raw.splitlines():
        match = GAME_RE.search(line.strip())

        if not match:
            continue

        game_id = match.group(1)
        result = match.group(2).upper()

        games.append({
            "id": game_id,
            "result": result
        })

    # Hilangkan duplikat berdasarkan ID game.
    unique = {}
    for game in games:
        unique[game["id"]] = game

    games = list(unique.values())

    # Urutkan berdasarkan nomor game.
    games.sort(key=lambda x: int(x["id"]))

    return games[-MAX_GAMES:]


# =========================
# MARKER DATA
# =========================

def encode_data(data):
    raw = json.dumps(data, separators=(",", ":")).encode()
    compressed = zlib.compress(raw, 9)
    encoded = base64.urlsafe_b64encode(compressed).decode()
    return MARKER + encoded


def decode_data(text):
    if not text:
        return None

    match = re.search(
        re.escape(MARKER) + r"([A-Za-z0-9_\-=]+)",
        text
    )

    if not match:
        return None

    try:
        compressed = base64.urlsafe_b64decode(match.group(1))
        raw = zlib.decompress(compressed)
        return json.loads(raw.decode())
    except Exception:
        return None


# =========================
# STATISTIK DASAR
# =========================

def clamp(value, low=0.05, high=0.95):
    return max(low, min(high, value))


def probability_b(values, alpha=1.0):
    if not values:
        return 0.5

    b = sum(1 for x in values if x == "B")
    k = len(values) - b

    return (b + alpha) / (len(values) + 2 * alpha)


def brier_score(predictions):
    if not predictions:
        return None

    return sum(
        (p - (1.0 if actual == "B" else 0.0)) ** 2
        for p, actual in predictions
    ) / len(predictions)


# =========================
# MODEL-MODEL POLA
# =========================

def recent_model(seq, window):
    data = seq[-window:]

    if len(data) < 3:
        return None

    return probability_b(data, alpha=2.0)


def markov_model(seq, order):
    if len(seq) <= order + 2:
        return None

    context = tuple(seq[-order:])
    next_results = []

    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            next_results.append(seq[i])

    # Jangan percaya pola yang cuma muncul sekali.
    if len(next_results) < 3:
        return None

    # Smoothing lebih kuat untuk sampel kecil.
    return probability_b(next_results, alpha=3.0)


def dna_model(seq, size):
    if len(seq) <= size + 2:
        return None

    context = tuple(seq[-size:])
    matches = []

    for i in range(size, len(seq)):
        if tuple(seq[i-size:i]) == context:
            matches.append(seq[i])

    if len(matches) < 3:
        return None

    return probability_b(matches, alpha=3.5)


def streak_model(seq):
    if len(seq) < 5:
        return None

    last = seq[-1]
    length = 1

    for i in range(len(seq) - 2, -1, -1):
        if seq[i] == last:
            length += 1
        else:
            break

    outcomes = []

    # Cari streak historis dengan panjang yang sama.
    i = 0

    while i < len(seq) - 1:
        color = seq[i]
        start = i

        while i + 1 < len(seq) and seq[i + 1] == color:
            i += 1

        run_length = i - start + 1

        # Hanya gunakan streak yang sudah selesai.
        if i + 1 < len(seq):
            if color == last and run_length == length:
                outcomes.append(seq[i + 1])

        i += 1

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, alpha=3.0)


def transition_model(seq):
    if len(seq) < 5:
        return None

    last = seq[-1]
    outcomes = []

    for i in range(len(seq) - 1):
        if seq[i] == last:
            outcomes.append(seq[i + 1])

    if len(outcomes) < 4:
        return None

    return probability_b(outcomes, alpha=3.0)


def alternation_model(seq):
    if len(seq) < 6:
        return None

    context = tuple(seq[-2:])
    outcomes = []

    for i in range(2, len(seq)):
        if tuple(seq[i-2:i]) == context:
            outcomes.append(seq[i])

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, alpha=3.0)


def period_model(seq):
    if len(seq) < 10:
        return None

    candidates = []

    for lag in range(2, min(7, len(seq) // 2 + 1)):
        matches = []

        for i in range(lag, len(seq) - 1):
            if seq[i] == seq[i - lag]:
                matches.append(seq[i + 1])

        if len(matches) >= 4:
            p = probability_b(matches, alpha=4.0)
            candidates.append((len(matches), p))

    if not candidates:
        return None

    # Pilih bukti dengan jumlah sampel paling banyak.
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


# =========================
# ENSEMBLE
# =========================

def raw_ensemble(seq):
    models = []

    # Bobot sengaja dibatasi agar model yang mirip
    # tidak mendominasi hasil secara berlebihan.
    recent_weights = {
        5: 1.2,
        8: 1.0,
        12: 0.7,
        20: 0.4
    }

    for window, weight in recent_weights.items():
        p = recent_model(seq, window)
        if p is not None:
            models.append((f"Recent-{window}", p, weight))

    for order in (1, 2, 3):
        p = markov_model(seq, order)
        if p is not None:
            models.append((f"Markov-{order}", p, 0.8))

    for size in (2, 3, 4, 5):
        p = dna_model(seq, size)
        if p is not None:
            models.append((f"DNA-{size}", p, 0.65))

    p = streak_model(seq)
    if p is not None:
        models.append(("Streak", p, 0.65))

    p = transition_model(seq)
    if p is not None:
        models.append(("Transition", p, 0.7))

    p = alternation_model(seq)
    if p is not None:
        models.append(("Alternation", p, 0.6))

    p = period_model(seq)
    if p is not None:
        models.append(("Period", p, 0.35))

    if not models:
        return 0.5, []

    total_weight = sum(weight for _, _, weight in models)

    result = sum(
        p * weight for _, p, weight in models
    ) / total_weight

    return clamp(result), models


# =========================
# BACKTEST TANPA DATA MASA DEPAN
# =========================

def walk_forward(seq):
    tests = []

    # Butuh minimal 8 data sebelum menguji hasil berikutnya.
    for end in range(8, len(seq)):
        train = seq[:end]
        actual = seq[end]

        p, _ = raw_ensemble(train)

        last = train[-1]
        last_p = 0.75 if last == "B" else 0.25
        flip_p = 0.25 if last == "B" else 0.75
        majority_p = probability_b(train, alpha=1.0)

        tests.append({
            "actual": actual,
            "model": p,
            "last": last_p,
            "flip": flip_p,
            "majority": majority_p,
            "random": 0.5
        })

    if len(tests) < 5:
        return None

    actual_pairs = [
        (x["model"], x["actual"]) for x in tests
    ]

    baseline_pairs = {
        "last": [(x["last"], x["actual"]) for x in tests],
        "flip": [(x["flip"], x["actual"]) for x in tests],
        "majority": [(x["majority"], x["actual"]) for x in tests],
        "random": [(x["random"], x["actual"]) for x in tests]
    }

    model_score = brier_score(actual_pairs)

    baseline_scores = {
        name: brier_score(pairs)
        for name, pairs in baseline_pairs.items()
    }

    best_baseline = min(baseline_scores.values())

    return {
        "count": len(tests),
        "model": model_score,
        "baselines": baseline_scores,
        "best_baseline": best_baseline
    }


def validated_probability(seq):
    p, models = raw_ensemble(seq)
    backtest = walk_forward(seq)

    if backtest is None:
        # Bukti terlalu sedikit: tarik prediksi mendekati 50%.
        p = 0.5 + (p - 0.5) * 0.35
        status = "DATA UJI MASIH SEDIKIT"
    else:
        model_score = backtest["model"]
        best = backtest["best_baseline"]

        # Jika kalah dari baseline, kurangi kekuatan prediksi.
        if model_score >= best:
            p = 0.5 + (p - 0.5) * 0.25
            status = "MODEL BELUM MENGALAHKAN BASELINE"
        else:
            # Keunggulan kecil tidak dianggap bukti kuat.
            improvement = best - model_score
            factor = min(0.85, 0.35 + improvement * 5)
            p = 0.5 + (p - 0.5) * factor
            status = "MODEL LULUS UJI INTERNAL"

    return clamp(p), models, backtest, status


# =========================
# ANALISIS DADU
# =========================

def analyze_dice(raw):
    digits = [int(x) for x in raw]

    counts = Counter(digits)

    pairs = []
    for i in range(len(digits) - 1):
        pairs.append(str(digits[i]) + str(digits[i + 1]))

    triplets = []
    if len(digits) == 3:
        triplets.append("".join(map(str, digits)))

    return {
        "digits": digits,
        "sum": sum(digits),
        "odd": sum(1 for x in digits if x % 2),
        "even": sum(1 for x in digits if x % 2 == 0),
        "counts": counts,
        "pairs": pairs,
        "triplets": triplets
    }


# =========================
# FORMAT HASIL
# =========================

def build_report(games, dice):
    seq = [x["result"] for x in games]
    p, models, backtest, status = validated_probability(seq)

    # Pilihan selalu B atau K.
    choice = "B" if p >= 0.5 else "K"
    other = "K" if choice == "B" else "B"

    strength = abs(p - 0.5) * 200

    dice_data = analyze_dice(dice)
    counts = dice_data["counts"]

    b_count = seq.count("B")
    k_count = seq.count("K")

    last_five = "".join(seq[-5:])
    last_ten = "".join(seq[-10:])

    model_lines = []
    for name, prob, weight in models:
        direction = "B" if prob > 0.5 else "K" if prob < 0.5 else "NETRAL"
        model_lines.append(
            f"• {name}: {direction} ({prob * 100:.1f}%)"
        )

    if not model_lines:
        model_lines.append("• Belum ada pola yang cukup kuat.")

    if backtest:
        baseline_text = "\n".join(
            f"• {name}: {score:.4f}"
            for name, score in backtest["baselines"].items()
        )

        test_text = (
            f"Jumlah pengujian: {backtest['count']}\n"
            f"Brier model: {backtest['model']:.4f}\n"
            f"Brier baseline:\n{baseline_text}"
        )
    else:
        test_text = "Data belum cukup untuk pengujian walk-forward."

    digit_text = ", ".join(
        f"{digit}={counts.get(digit, 0)}"
        for digit in range(1, 7)
    )

    return (
        f"🧠 <b>DADUGO {VERSION}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📚 History dianalisis: <b>{len(seq)} game</b>\n"
        f"📊 B: {b_count} | K: {k_count}\n"
        f"🔎 5 terakhir: <code>{last_five}</code>\n"
        f"🔎 10 terakhir: <code>{last_ten}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎲 <b>ANALISIS DADU</b>\n"
        f"Angka: <code>{dice}</code>\n"
        f"Jumlah digit: {dice_data['sum']}\n"
        f"Digit ganjil: {dice_data['odd']}\n"
        f"Digit genap: {dice_data['even']}\n"
        f"Frekuensi digit: {digit_text}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🧬 <b>ANALISIS POLA</b>\n"
        + "\n".join(model_lines)
        + "\n━━━━━━━━━━━━━━━━━━\n"
        f"🧪 <b>UJI MODEL</b>\n"
        f"{test_text}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📌 Status: <b>{status}</b>\n"
        f"Skor arah model: {p * 100:.1f}% B / {(1-p) * 100:.1f}% K\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>PILIHAN: {choice}</b>\n"
        f"Alternatif: {other}\n"
        f"Indikasi model: {strength:.1f}/100\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ Skor ini bukan peluang menang yang terjamin. "
        f"Hasil dadu acak tidak dapat dipastikan dari history."
    )


# =========================
# PROSES PESAN TELEGRAM
# =========================

def process_update(update):
    message = update.get("message") or update.get("edited_message")

    if not message:
        return

    chat_id = message["chat"]["id"]
    text = message.get("text", "").strip()

    if not text:
        return

    if text.startswith("/start"):
        send_message(
            chat_id,
            f"🤖 <b>DADUGO {VERSION} AKTIF</b>\n\n"
            "Kirim history game dalam bentuk teks.\n"
            "Contoh:\n"
            "<code>GAME 264 : B 2-0 3.00\n"
            "GAME 265 : K 0-2 2.00</code>\n\n"
            "Setelah history diterima, bot akan meminta angka dadu terbaru."
        )
        return

    # Jika pesan merupakan balasan terhadap prompt angka dadu.
    replied = message.get("reply_to_message")
    if replied:
        saved = decode_data(replied.get("text", ""))

        if saved and saved.get("games"):
            dice = re.sub(r"\D", "", text)

            if len(dice) not in (2, 3):
                send_message(
                    chat_id,
                    "❌ Angka dadu harus terdiri dari 2 atau 3 digit. "
                    "Balas ulang pesan permintaan angka dadu."
                )
                return

            if any(int(x) < 1 or int(x) > 6 for x in dice):
                send_message(
                    chat_id,
                    "❌ Setiap digit dadu harus bernilai 1 sampai 6."
                )
                return

            report = build_report(saved["games"], dice)
            send_message(chat_id, report)
            return

    # Pesan biasa dianggap sebagai history baru.
    games = parse_history(text)

    if len(games) < 5:
        send_message(
            chat_id,
            "❌ History belum valid.\n\n"
            "Kirim minimal 5 baris dengan format:\n"
            "<code>GAME 264 : B 2-0 3.00</code>\n"
            "<code>GAME 265 : K 0-2 2.00</code>\n\n"
            "Huruf B/K harus ada pada setiap baris."
        )
        return

    saved = {"games": games}
    marker = encode_data(saved)

    prompt = (
        "🎲 <b>HISTORY DITERIMA</b>\n"
        f"Jumlah game: {len(games)}\n"
        f"Game terakhir: <b>{games[-1]['id']}</b> "
        f"({games[-1]['result']})\n\n"
        "Sekarang balas pesan ini dengan angka dadu terbaru "
        "(2 atau 3 digit).\n\n"
        f"<tg-spoiler>{marker}</tg-spoiler>"
    )

    send_message(
        chat_id,
        prompt,
        reply_markup={"force_reply": True, "selective": True}
    )


# =========================
# VERCEL HANDLER
# =========================

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(
            b'{"status":"Dadugo V200000 aktif"}'
        )

    def do_POST(self):
        try:
            if WEBHOOK_SECRET:
                secret = self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token", ""
                )
                if secret != WEBHOOK_SECRET:
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"ok":false}')
                    return

            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            update = json.loads(body.decode("utf-8"))

            process_update(update)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        except Exception as error:
            print("DADUGO ERROR:", repr(error))

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":false}')

    def log_message(self, format, *args):
        return
