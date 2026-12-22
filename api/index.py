import os
import re
import json
import zlib
import base64
import urllib.request
import urllib.error
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler

# ============================================================
# DADUGO V900000+++++
# HISTORY 50 + ANGKA AWAL + END + BO3 + ADAPTIVE STATISTICAL AI
# Vercel: api/index.py
# ============================================================

VERSION = "DADUGO V900000+++++"
MARKER = "DADUGO_V900000_STATE:"
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MAX_HISTORY = 50
MIN_HISTORY = 5

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：]\s*([BK])\s+(\d+)\s*[-–]\s*(\d+)",
    re.I | re.M
)

DICE_RE = re.compile(r"^\s*([1-6]{2,3})\s*$")


# ============================================================
# TELEGRAM
# ============================================================

def telegram(method, payload):
    if not BOT_TOKEN:
        return None

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def send_message(chat_id, text, reply_to=None, force_reply=False):
    payload = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_to:
        payload["reply_to_message_id"] = reply_to

    if force_reply:
        payload["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Masukkan angka dadu, contoh 246"
        }

    return telegram("sendMessage", payload)


# ============================================================
# HISTORY PARSER
# ============================================================

def parse_history(text):
    games = []
    seen = set()

    for match in GAME_RE.finditer(text or ""):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        score_a = int(match.group(3))
        score_b = int(match.group(4))

        if game_id <= 0:
            continue

        if result not in ("B", "K"):
            continue

        if (score_a, score_b) not in ((2, 0), (2, 1)):
            continue

        if game_id in seen:
            continue

        seen.add(game_id)

        games.append({
            "id": game_id,
            "result": result,
            "score": f"{score_a}-{score_b}"
        })

    games.sort(key=lambda x: x["id"])

    return games[-MAX_HISTORY:]


# ============================================================
# STATE ENCODING
# ============================================================

def encode_state(games):
    payload = json.dumps(
        games,
        separators=(",", ":")
    ).encode("utf-8")

    compressed = zlib.compress(payload, 9)

    return base64.urlsafe_b64encode(compressed).decode("ascii")


def decode_state(token):
    try:
        if not token or len(token) > 10000:
            return None

        compressed = base64.urlsafe_b64decode(token.encode("ascii"))
        raw = zlib.decompress(compressed)

        if len(raw) > 50000:
            return None

        games = json.loads(raw.decode("utf-8"))

        if not isinstance(games, list):
            return None

        if not MIN_HISTORY <= len(games) <= MAX_HISTORY:
            return None

        ids = []

        for game in games:
            if not isinstance(game, dict):
                return None

            game_id = int(game["id"])
            result = game["result"]
            score = game["score"]

            if game_id <= 0 or result not in ("B", "K"):
                return None

            if score not in ("2-0", "2-1"):
                return None

            ids.append(game_id)

        if ids != sorted(set(ids)):
            return None

        return games

    except Exception:
        return None


# ============================================================
# STATISTICAL FUNCTIONS
# ============================================================

def clamp(value, low=0.02, high=0.98):
    return max(low, min(high, value))


def smooth_probability(values, prior=0.5, strength=4):
    if not values:
        return prior

    b_count = values.count("B")
    k_count = values.count("K")

    return (b_count + prior * strength) / (
        len(values) + strength
    )


def brier_score(rows):
    if not rows:
        return 0.25

    total = 0.0

    for probability, actual in rows:
        target = 1.0 if actual == "B" else 0.0
        total += (probability - target) ** 2

    return total / len(rows)


# ============================================================
# MODEL 1: RECENT FREQUENCY
# ============================================================

def recent_model(seq, window):
    data = seq[-window:]
    return smooth_probability(data, 0.5, 3)


# ============================================================
# MODEL 2: MARKOV
# ============================================================

def markov_model(seq, order):
    if len(seq) <= order:
        return 0.5

    context = tuple(seq[-order:])
    matches = []

    for i in range(order, len(seq)):
        previous = tuple(seq[i-order:i])

        if previous == context:
            matches.append(seq[i])

    if len(matches) < 2:
        return 0.5

    return smooth_probability(matches, 0.5, 4)


# ============================================================
# MODEL 3: DNA PATTERN
# ============================================================

def dna_model(seq, size):
    if len(seq) <= size:
        return 0.5

    pattern = tuple(seq[-size:])
    matches = []

    for i in range(size, len(seq)):
        if tuple(seq[i-size:i]) == pattern:
            matches.append(seq[i])

    if len(matches) < 2:
        return 0.5

    return smooth_probability(matches, 0.5, 4)


# ============================================================
# MODEL 4: TRANSITION
# ============================================================

def transition_model(seq):
    if len(seq) < 3:
        return 0.5

    last = seq[-1]
    following = []

    for i in range(len(seq) - 1):
        if seq[i] == last:
            following.append(seq[i + 1])

    if len(following) < 2:
        return 0.5

    return smooth_probability(following, 0.5, 4)


# ============================================================
# MODEL 5: STREAK
# ============================================================

def streak_model(seq):
    if not seq:
        return 0.5

    last = seq[-1]
    streak = 0

    for value in reversed(seq):
        if value != last:
            break
        streak += 1

    if streak >= 4:
        # Streak panjang tidak otomatis dianggap akan berlanjut.
        return 0.5

    if streak == 3:
        return 0.5

    if streak == 2:
        return 0.5

    return 0.5


# ============================================================
# MODEL 6: ALTERNATION
# ============================================================

def alternation_model(seq):
    if len(seq) < 4:
        return 0.5

    recent = seq[-8:]
    changes = 0
    total = 0

    for i in range(1, len(recent)):
        total += 1

        if recent[i] != recent[i - 1]:
            changes += 1

    if total == 0:
        return 0.5

    rate = changes / total

    if rate > 0.75:
        return 0.5

    if rate < 0.25:
        return 0.5

    return 0.5


# ============================================================
# WALK-FORWARD TEST
# ============================================================

def model_functions(seq):
    return {
        "RECENT_5": recent_model(seq, 5),
        "RECENT_10": recent_model(seq, 10),
        "RECENT_20": recent_model(seq, 20),
        "RECENT_50": recent_model(seq, 50),
        "MARKOV_1": markov_model(seq, 1),
        "MARKOV_2": markov_model(seq, 2),
        "MARKOV_3": markov_model(seq, 3),
        "DNA_2": dna_model(seq, 2),
        "DNA_3": dna_model(seq, 3),
        "TRANSITION": transition_model(seq),
        "STREAK": streak_model(seq),
        "ALTERNATION": alternation_model(seq)
    }


def walk_forward(seq):
    if len(seq) < 12:
        return {}

    results = defaultdict(list)

    start = max(8, len(seq) - 35)

    for target_index in range(start, len(seq)):
        training = seq[:target_index]
        actual = seq[target_index]

        predictions = model_functions(training)

        for name, probability in predictions.items():
            results[name].append((probability, actual))

    return {
        name: brier_score(rows)
        for name, rows in results.items()
    }


# ============================================================
# ADAPTIVE ENSEMBLE
# ============================================================

def ensemble_prediction(seq):
    predictions = model_functions(seq)
    scores = walk_forward(seq)

    weights = {}
    weighted_sum = 0.0
    total_weight = 0.0

    for name, probability in predictions.items():
        score = scores.get(name, 0.25)

        # Model yang performanya lebih baik mendapat bobot lebih.
        skill = max(0.0, 0.25 - score)

        # Model yang belum memiliki hasil pengujian cukup
        # tidak diberi bobot besar.
        sample_factor = min(1.0, len(seq) / 25.0)

        weight = skill * sample_factor

        weights[name] = weight

        weighted_sum += probability * weight
        total_weight += weight

    if total_weight > 0:
        probability_b = weighted_sum / total_weight
    else:
        probability_b = smooth_probability(seq, 0.5, 12)

    probability_b = clamp(probability_b)

    return probability_b, predictions, scores, weights


# ============================================================
# END + BO3 RULES
# ============================================================

def end_rule(end, score):
    """
    Bobot aturan END dari tabel pengguna.

    FIX bukan jaminan hasil 100%.
    Angka persentase adalah bobot awal, bukan akurasi terbukti.
    """

    rules = {
        (1, "2-0"): (0.10, "K"),
        (1, "2-1"): (0.90, "B"),

        (2, "2-0"): (0.15, "K FIX"),
        (2, "2-1"): (0.60, "K 60%"),

        (3, "2-0"): (0.90, "B"),
        (3, "2-1"): (0.90, "K"),

        (4, "2-0"): (0.60, "B 60% / K 40%"),
        (4, "2-1"): (0.80, "B FIX 80%"),

        (5, "2-0"): (0.90, "K"),
        (5, "2-1"): (0.70, "B FIX 70%"),

        (6, "2-0"): (0.80, "K FIX 80%"),
        (6, "2-1"): (60 / 110, "K 60% / B 50%")
    }

    probability_b, label = rules.get(
        (end, score),
        (0.5, "NETRAL")
    )

    note = ""

    if end == 3 and score == "2-0":
        note = "Catatan tabel: kemungkinan END 6"

    if end == 5 and score == "2-0":
        note = "Catatan tabel: kemungkinan dadu N 1"

    return probability_b, label, note


# ============================================================
# DICE ANALYSIS
# ============================================================

def analyze_dice(dice):
    digits = [int(x) for x in dice]

    first = digits[0]
    last = digits[-1]

    middle = digits[1:-1]

    counts = Counter(digits)

    even_count = sum(1 for x in digits if x % 2 == 0)
    odd_count = len(digits) - even_count

    return {
        "digits": digits,
        "first": first,
        "middle": middle,
        "end": last,
        "sum": sum(digits),
        "even": even_count,
        "odd": odd_count,
        "counts": counts
    }


# ============================================================
# FINAL PREDICTION
# ============================================================

def predict(games, dice):
    seq = [game["result"] for game in games]

    last_score = games[-1]["score"]

    dice_info = analyze_dice(dice)

    p_history, model_predictions, scores, weights = (
        ensemble_prediction(seq)
    )

    p_end, end_label, end_note = end_rule(
        dice_info["end"],
        last_score
    )

    # END mendapat bobot tambahan, tetapi tidak menggantikan
    # seluruh analisis history.
    #
    # Angka awal ditampilkan sebagai fitur konteks.
    # Belum diberi bobot prediksi karena belum ada pasangan
    # historis angka dadu + hasil B/K untuk melatih hubungan.
    history_weight = 0.70
    end_weight = 0.30

    final_probability = (
        p_history * history_weight
        + p_end * end_weight
    )

    final_probability = clamp(final_probability)

    final_pick = "B" if final_probability >= 0.5 else "K"

    confidence = max(
        final_probability,
        1 - final_probability
    ) * 100

    model_rows = []

    for name, probability in model_predictions.items():
        model_rows.append(
            f"{name}: B {probability*100:.1f}% / "
            f"K {(1-probability)*100:.1f}%"
        )

    report = [
        f"🎲 {VERSION}",
        "",
        f"History dianalisis: {len(games)}",
        f"GAME terakhir: {games[-1]['id']}",
        f"Skor BO3 terakhir: {last_score}",
        "",
        "📌 PEMBACAAN DADU",
        f"Angka: {dice}",
        f"Angka awal: {dice_info['first']}",
        f"Angka tengah: {''.join(map(str, dice_info['middle'])) or '-'}",
        f"END: {dice_info['end']}",
        f"Jumlah digit: {dice_info['sum']}",
        f"Genap: {dice_info['even']} | Ganjil: {dice_info['odd']}",
        "",
        "📊 ANALISIS END + BO3",
        f"END {dice_info['end']} + BO3 {last_score}",
        f"Aturan: {end_label}"
    ]

    if end_note:
        report.append(end_note)

    report.extend([
        "",
        "🧠 ANALISIS HISTORY",
        f"Model history: B {p_history*100:.1f}% / "
        f"K {(1-p_history)*100:.1f}%",
        f"Bobot gabungan: History {history_weight*100:.0f}% "
        f"+ END {end_weight*100:.0f}%",
        "",
        "📈 MODEL STATISTIK"
    ])

    report.extend(model_rows)

    report.extend([
        "",
        "🎯 HASIL FINAL",
        f"PILIHAN: {final_pick}",
        f"Keyakinan model: {confidence:.1f}%",
        "",
        "Catatan: persentase adalah estimasi model, bukan jaminan.",
        "Angka awal dicatat sebagai konteks; belum memiliki",
        "bobot prediksi karena belum tersedia data pasangan historis."
    ])

    return "\n".join(report)


# ============================================================
# MESSAGE HANDLER
# ============================================================

def process_message(message):
    chat = message.get("chat", {})
    chat_id = chat.get("id")

    if not chat_id:
        return

    text = message.get("text", "") or ""
    message_id = message.get("message_id")

    if text.startswith("/start"):
        send_message(
            chat_id,
            f"{VERSION}\n\n"
            "Kirim history GAME B/K maksimal 50 baris.\n"
            "Format:\n"
            "GAME 675 : K 2-0\n"
            "GAME 676 : B 2-1\n\n"
            "Setelah history diterima, bot akan meminta angka dadu.\n"
            "Contoh angka dadu: 246\n\n"
            "Angka awal = 2\n"
            "Angka tengah = 4\n"
            "END = 6\n\n"
            "Skor BO3 diambil dari GAME terakhir.\n"
            "Tidak perlu DICE= pada setiap history."
        )
        return

    # Jika pesan merupakan balasan ke prompt yang berisi state.
    reply = message.get("reply_to_message") or {}
    reply_text = reply.get("text", "") or ""

    if MARKER in reply_text:
        token_match = re.search(
            re.escape(MARKER) + r"([A-Za-z0-9_\-=]+)",
            reply_text
        )

        if not token_match:
            send_message(chat_id, "Data history pada prompt tidak valid.")
            return

        games = decode_state(token_match.group(1))

        if not games:
            send_message(
                chat_id,
                "History tidak valid atau data prompt rusak. "
                "Silakan kirim ulang history."
            )
            return

        dice_match = DICE_RE.fullmatch(text.strip())

        if not dice_match:
            send_message(
                chat_id,
                "Format angka dadu tidak valid.\n"
                "Masukkan 2 atau 3 digit angka 1-6.\n"
                "Contoh: 23 atau 246."
            )
            return

        dice = dice_match.group(1)

        result = predict(games, dice)
        send_message(chat_id, result)
        return

    # Pesan history baru.
    games = parse_history(text)

    if len(games) < MIN_HISTORY:
        send_message(
            chat_id,
            "History belum valid.\n"
            f"Kirim minimal {MIN_HISTORY} dan maksimal "
            f"{MAX_HISTORY} GAME.\n\n"
            "Contoh:\n"
            "GAME 675 : K 2-0\n"
            "GAME 676 : B 2-1"
        )
        return

    token = encode_state(games)

    prompt = (
        f"History diterima: {len(games)} GAME.\n"
        f"GAME terakhir: {games[-1]['id']}\n"
        f"Skor BO3: {games[-1]['score']}\n\n"
        "Sekarang balas pesan ini dengan angka dadu 2 atau 3 digit.\n"
        "Contoh: 246\n\n"
        "Jangan kirim history lagi.\n\n"
        f"{MARKER}{token}"
    )

    send_message(
        chat_id,
        prompt,
        reply_to=message_id,
        force_reply=True
    )


# ============================================================
# VERCEL HANDLER
# ============================================================

class handler(BaseHTTPRequestHandler):

    def send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_json(200, {
            "status": "Bot webhook aktif",
            "version": VERSION,
            "max_history": MAX_HISTORY
        })

    def do_POST(self):
        if WEBHOOK_SECRET:
            received_secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token",
                ""
            )

            if received_secret != WEBHOOK_SECRET:
                self.send_json(403, {"error": "Forbidden"})
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))

            if length <= 0 or length > 1000000:
                self.send_json(400, {"error": "Invalid body"})
                return

            raw = self.rfile.read(length)
            update = json.loads(raw.decode("utf-8"))

            message = (
                update.get("message")
                or update.get("edited_message")
            )

            if message:
                process_message(message)

            self.send_json(200, {"ok": True})

        except Exception:
            self.send_json(200, {"ok": True})

    def log_message(self, format, *args):
        return
