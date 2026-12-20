
import os
import re
import json
import zlib
import base64
import math
import urllib.request
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

VERSION = "V300000+++++"
MARKER = "DADUGO_V300000_DATA:"
MAX_GAMES = 20

GAME_RE = re.compile(
    r"GAME\s*(\d+)\s*[:：\-]\s*([BK])\b",
    re.IGNORECASE
)


# ==========================================
# TELEGRAM
# ==========================================

def telegram(method, data):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    body = urllib.parse.urlencode(data).encode()

    req = urllib.request.Request(url, data=body)

    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode())


def send_message(chat_id, message, reply_markup=None):
    data = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true"
    }

    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)

    return telegram("sendMessage", data)


# ==========================================
# HISTORY PARSER
# ==========================================

def parse_history(raw):
    games = {}

    for line in raw.splitlines():
        match = GAME_RE.search(line)

        if not match:
            continue

        game_id = match.group(1)
        result = match.group(2).upper()

        games[game_id] = {
            "id": game_id,
            "result": result
        }

    result = list(games.values())
    result.sort(key=lambda x: int(x["id"]))

    return result[-MAX_GAMES:]


# ==========================================
# DATA MARKER
# ==========================================

def encode_data(data):
    raw = json.dumps(
        data,
        separators=(",", ":")
    ).encode()

    compressed = zlib.compress(raw, 9)

    return MARKER + base64.urlsafe_b64encode(
        compressed
    ).decode()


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
        raw = base64.urlsafe_b64decode(
            match.group(1)
        )

        return json.loads(
            zlib.decompress(raw).decode()
        )
    except Exception:
        return None


# ==========================================
# MATEMATIKA DASAR
# ==========================================

def clamp(x, low=0.05, high=0.95):
    return max(low, min(high, x))


def sigmoid(x):
    if x > 30:
        return 1.0
    if x < -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def prob_b(values, alpha=2.0):
    if not values:
        return 0.5

    b = values.count("B")
    k = len(values) - b

    return (b + alpha) / (
        len(values) + 2 * alpha
    )


def brier_score(pairs):
    if not pairs:
        return None

    return sum(
        (p - (1 if actual == "B" else 0)) ** 2
        for p, actual in pairs
    ) / len(pairs)


# ==========================================
# RECENT PATTERN ENGINE
# ==========================================

def recent_model(seq, window):
    data = seq[-window:]

    if len(data) < 4:
        return None

    return prob_b(data, alpha=3.0)


def transition_model(seq):
    if len(seq) < 6:
        return None

    context = seq[-1]
    following = []

    for i in range(len(seq) - 1):
        if seq[i] == context:
            following.append(seq[i + 1])

    if len(following) < 3:
        return None

    return prob_b(following, alpha=3.0)


# ==========================================
# MARKOV
# ==========================================

def markov_model(seq, order):
    if len(seq) <= order + 3:
        return None

    context = tuple(seq[-order:])
    following = []

    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            following.append(seq[i])

    if len(following) < 3:
        return None

    return prob_b(following, alpha=3.5)


# ==========================================
# DNA / N-GRAM
# ==========================================

def dna_model(seq, size):
    if len(seq) <= size + 3:
        return None

    context = tuple(seq[-size:])
    following = []

    for i in range(size, len(seq)):
        if tuple(seq[i-size:i]) == context:
            following.append(seq[i])

    if len(following) < 3:
        return None

    return prob_b(following, alpha=4.0)


# ==========================================
# STREAK ANALYSIS
# ==========================================

def current_streak(seq):
    if not seq:
        return 0

    color = seq[-1]
    count = 0

    for value in reversed(seq):
        if value != color:
            break
        count += 1

    return count


def streak_model(seq):
    if len(seq) < 7:
        return None

    current_color = seq[-1]
    target_length = current_streak(seq)
    following = []

    i = 0

    while i < len(seq) - 1:
        color = seq[i]
        start = i

        while (
            i + 1 < len(seq)
            and seq[i + 1] == color
        ):
            i += 1

        length = i - start + 1

        if (
            color == current_color
            and length == target_length
            and i + 1 < len(seq)
        ):
            following.append(seq[i + 1])

        i += 1

    if len(following) < 3:
        return None

    return prob_b(following, alpha=3.5)


# ==========================================
# ALTERNATION / SEQUENCE STRUCTURE
# ==========================================

def sequence_model(seq):
    if len(seq) < 6:
        return None

    context = tuple(seq[-2:])
    following = []

    for i in range(2, len(seq)):
        if tuple(seq[i-2:i]) == context:
            following.append(seq[i])

    if len(following) < 3:
        return None

    return prob_b(following, alpha=3.5)


def alternation_rate(seq):
    if len(seq) < 2:
        return 0

    changes = sum(
        1 for i in range(1, len(seq))
        if seq[i] != seq[i-1]
    )

    return changes / (len(seq) - 1)


# ==========================================
# ENSEMBLE
# ==========================================

def raw_ensemble(seq):
    models = []

    recent_weights = {
        5: 1.0,
        8: 0.8,
        12: 0.55,
        20: 0.3
    }

    for window, weight in recent_weights.items():
        p = recent_model(seq, window)

        if p is not None:
            models.append((
                f"Recent-{window}",
                p,
                weight
            ))

    for order in (1, 2, 3):
        p = markov_model(seq, order)

        if p is not None:
            models.append((
                f"Markov-{order}",
                p,
                0.65
            ))

    for size in (2, 3, 4):
        p = dna_model(seq, size)

        if p is not None:
            models.append((
                f"DNA-{size}",
                p,
                0.55
            ))

    p = transition_model(seq)

    if p is not None:
        models.append((
            "Transition",
            p,
            0.55
        ))

    p = streak_model(seq)

    if p is not None:
        models.append((
            "Streak",
            p,
            0.45
        ))

    p = sequence_model(seq)

    if p is not None:
        models.append((
            "Sequence",
            p,
            0.5
        ))

    if not models:
        return 0.5, []

    total_weight = sum(
        weight for _, _, weight in models
    )

    combined = sum(
        p * weight
        for _, p, weight in models
    ) / total_weight

    return clamp(combined), models


# ==========================================
# WALK-FORWARD TEST
# ==========================================

def walk_forward(seq):
    tests = []

    for end in range(8, len(seq)):
        train = seq[:end]
        actual = seq[end]

        model_p, _ = raw_ensemble(train)

        last = train[-1]

        last_p = 0.65 if last == "B" else 0.35
        flip_p = 0.35 if last == "B" else 0.65

        majority_p = prob_b(train, alpha=2.0)

        tests.append({
            "actual": actual,
            "model": model_p,
            "last": last_p,
            "flip": flip_p,
            "majority": majority_p,
            "neutral": 0.5
        })

    if len(tests) < 5:
        return None

    model_pairs = [
        (x["model"], x["actual"])
        for x in tests
    ]

    baselines = {}

    for name in ("last", "flip", "majority", "neutral"):
        pairs = [
            (x[name], x["actual"])
            for x in tests
        ]

        baselines[name] = brier_score(pairs)

    return {
        "count": len(tests),
        "model": brier_score(model_pairs),
        "baselines": baselines
    }


# ==========================================
# CONFIDENCE SHRINKAGE
# ==========================================

def validated_prediction(seq):
    p, models = raw_ensemble(seq)
    test = walk_forward(seq)

    if test is None:
        p = 0.5 + (p - 0.5) * 0.25
        status = "BUKTI TERBATAS"

    else:
        baseline = min(test["baselines"].values())

        if test["model"] >= baseline:
            p = 0.5 + (p - 0.5) * 0.20
            status = "BELUM MENGALAHKAN BASELINE"
        else:
            improvement = baseline - test["model"]

            factor = min(
                0.65,
                0.25 + improvement * 4
            )

            p = 0.5 + (p - 0.5) * factor
            status = "LULUS UJI INTERNAL"

    return clamp(p), models, test, status


# ==========================================
# DICE PATTERN ENGINE
# ==========================================

def theoretical_sum_distribution(number_of_dice):
    distribution = {0: 1}

    for _ in range(number_of_dice):
        new_distribution = {}

        for old_sum, count in distribution.items():
            for face in range(1, 7):
                total = old_sum + face

                new_distribution[total] = (
                    new_distribution.get(total, 0) + count
                )

        distribution = new_distribution

    return distribution


def dice_analysis(raw):
    digits = [int(x) for x in raw]
    n = len(digits)

    counts = Counter(digits)

    total = sum(digits)
    odd = sum(x % 2 for x in digits)
    even = n - odd

    pairs = [
        f"{digits[i]}{digits[i+1]}"
        for i in range(n - 1)
    ]

    differences = [
        digits[i+1] - digits[i]
        for i in range(n - 1)
    ]

    repeated = [
        str(face)
        for face, count in counts.items()
        if count > 1
    ]

    distribution = theoretical_sum_distribution(n)
    total_combinations = 6 ** n

    sum_probability = (
        distribution.get(total, 0)
        / total_combinations
    )

    return {
        "digits": digits,
        "counts": counts,
        "sum": total,
        "odd": odd,
        "even": even,
        "pairs": pairs,
        "differences": differences,
        "repeated": repeated,
        "sum_probability": sum_probability,
        "min": min(digits),
        "max": max(digits)
    }


# ==========================================
# REPORT
# ==========================================

def build_report(games, dice):
    seq = [x["result"] for x in games]

    p, models, test, status = validated_prediction(seq)

    # Hanya satu pilihan final.
    choice = "B" if p >= 0.5 else "K"

    signal = abs(p - 0.5) * 200

    d = dice_analysis(dice)

    counts = d["counts"]

    last5 = "".join(seq[-5:])
    last10 = "".join(seq[-10:])

    model_text = []

    for name, value, weight in models:
        direction = (
            "B" if value > 0.5
            else "K" if value < 0.5
            else "NETRAL"
        )

        model_text.append(
            f"• {name}: {direction} "
            f"({value * 100:.1f}%)"
        )

    if not model_text:
        model_text = [
            "• Belum ada pola dengan sampel cukup."
        ]

    if test:
        baseline_text = "\n".join(
            f"• {name}: {score:.4f}"
            for name, score in test["baselines"].items()
        )

        test_text = (
            f"Data uji: {test['count']} game\n"
            f"Brier model: {test['model']:.4f}\n"
            f"Baseline:\n{baseline_text}"
        )
    else:
        test_text = (
            "Belum cukup data untuk pengujian."
        )

    face_text = " | ".join(
        f"{face}: {counts.get(face, 0)}x"
        for face in range(1, 7)
    )

    pair_text = (
        ", ".join(d["pairs"])
        if d["pairs"] else "-"
    )

    diff_text = (
        ", ".join(map(str, d["differences"]))
        if d["differences"] else "-"
    )

    repeat_text = (
        ", ".join(d["repeated"])
        if d["repeated"] else "Tidak ada"
    )

    return (
        f"🧠 <b>DADUGO {VERSION}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📚 History: <b>{len(seq)} game</b>\n"
        f"Game terakhir: {games[-1]['id']}\n"
        f"Total B: {seq.count('B')} | "
        f"Total K: {seq.count('K')}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🔬 <b>RECENT PATTERN</b>\n"
        f"Recent-5: <code>{last5}</code>\n"
        f"Recent-10: <code>{last10}</code>\n"
        f"Streak terakhir: {current_streak(seq)}\n"
        f"Rasio pergantian: "
        f"{alternation_rate(seq) * 100:.1f}%\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎲 <b>DICE INTELLIGENCE</b>\n"
        f"Angka: <code>{dice}</code>\n"
        f"Jumlah: {d['sum']}\n"
        f"Digit ganjil: {d['odd']}\n"
        f"Digit genap: {d['even']}\n"
        f"Digit terkecil-terbesar: "
        f"{d['min']}-{d['max']}\n"
        f"Frekuensi sisi: {face_text}\n"
        f"Pasangan: {pair_text}\n"
        f"Selisih berurutan: {diff_text}\n"
        f"Digit berulang: {repeat_text}\n"
        f"Peluang teoritis jumlah ini: "
        f"{d['sum_probability'] * 100:.2f}%\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🧬 <b>AI PATTERN ENGINE</b>\n"
        + "\n".join(model_text)
        + "\n━━━━━━━━━━━━━━━━━━\n"
        f"🧪 <b>WALK-FORWARD VALIDATION</b>\n"
        f"{test_text}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Status: <b>{status}</b>\n"
        f"Skor arah model: "
        f"{p * 100:.1f}% B / "
        f"{(1-p) * 100:.1f}% K\n"
        f"Indikasi sinyal: {signal:.1f}/100\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>PILIHAN FINAL: {choice}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ Skor model bukan jaminan peluang menang. "
        f"Analisis dadu bersifat deskriptif, bukan "
        f"pembongkar RNG."
    )


# ==========================================
# MESSAGE HANDLER
# ==========================================

def process_update(update):
    message = (
        update.get("message")
        or update.get("edited_message")
    )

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
            "Kirim 20 history game dalam bentuk teks.\n"
            "Contoh:\n"
            "<code>GAME 264 : B 2-0 3.00\n"
            "GAME 265 : K 0-2 2.00</code>\n\n"
            "Bot akan meminta angka dadu setelah "
            "history diterima."
        )
        return

    # Angka dadu wajib dibalas ke prompt bot.
    replied = message.get("reply_to_message")

    if replied:
        saved = decode_data(
            replied.get("text", "")
        )

        if saved and saved.get("games"):
            dice = re.sub(r"\D", "", text)

            if len(dice) not in (2, 3):
                send_message(
                    chat_id,
                    "❌ Masukkan 2 atau 3 digit dadu."
                )
                return

            if any(int(x) not in range(1, 7) for x in dice):
                send_message(
                    chat_id,
                    "❌ Setiap angka dadu harus 1 sampai 6."
                )
                return

            report = build_report(
                saved["games"],
                dice
            )

            send_message(chat_id, report)
            return

    games = parse_history(text)

    if len(games) < 5:
        send_message(
            chat_id,
            "❌ History tidak valid atau kurang dari 5 game.\n\n"
            "Gunakan format:\n"
            "<code>GAME 264 : B 2-0 3.00</code>\n"
            "<code>GAME 265 : K 0-2 2.00</code>"
        )
        return

    saved = {"games": games}
    marker = encode_data(saved)

    prompt = (
        "✅ <b>HISTORY DITERIMA</b>\n"
        f"Jumlah: {len(games)} game\n"
        f"Game terakhir: <b>{games[-1]['id']}</b>\n"
        f"Hasil terakhir: <b>{games[-1]['result']}</b>\n\n"
        "🎲 Sekarang balas pesan ini dengan "
        "angka dadu terbaru (2 atau 3 digit).\n\n"
        f"<tg-spoiler>{marker}</tg-spoiler>"
    )

    send_message(
        chat_id,
        prompt,
        reply_markup={
            "force_reply": True,
            "selective": True
        }
    )


# ==========================================
# VERCEL
# ==========================================

class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/json"
        )
        self.end_headers()
        self.wfile.write(
            b'{"status":"Dadugo V300000 aktif"}'
        )

    def do_POST(self):
        try:
            if WEBHOOK_SECRET:
                secret = self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token",
                    ""
                )

                if secret != WEBHOOK_SECRET:
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"ok":false}')
                    return

            length = int(
                self.headers.get("Content-Length", 0)
            )

            body = self.rfile.read(length)
            update = json.loads(body.decode("utf-8"))

            process_update(update)

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/json"
            )
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        except Exception as error:
            print("DADUGO ERROR:", repr(error))

            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/json"
            )
            self.end_headers()
            self.wfile.write(b'{"ok":false}')

    def log_message(self, format, *args):
        return
        
