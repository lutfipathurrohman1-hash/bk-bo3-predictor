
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

VERSION = "V400000+++++"
MARKER = "DADUGO_V400000_DATA:"
MAX_GAMES = 20

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：\-]\s*([BK])\b(.*)$",
    re.IGNORECASE
)
DICE_RE = re.compile(
    r"\bDICE\s*[:=]\s*([1-6]{2,3})\b",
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
# PARSER
# ==========================================

def parse_history(raw):
    games = {}

    for line in raw.splitlines():
        match = GAME_RE.match(line)

        if not match:
            continue

        game_id = match.group(1)
        result = match.group(2).upper()
        remainder = match.group(3)

        dice_match = DICE_RE.search(remainder)
        dice = dice_match.group(1) if dice_match else None

        games[game_id] = {
            "id": game_id,
            "result": result,
            "dice": dice
        }

    result = list(games.values())
    result.sort(key=lambda x: int(x["id"]))

    return result[-MAX_GAMES:]


# ==========================================
# STATE
# ==========================================

def encode_data(data):
    raw = json.dumps(data, separators=(",", ":")).encode()
    compressed = zlib.compress(raw, 9)
    return MARKER + base64.urlsafe_b64encode(compressed).decode()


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
        raw = base64.urlsafe_b64decode(match.group(1))
        return json.loads(zlib.decompress(raw).decode())
    except Exception:
        return None


# ==========================================
# MATH
# ==========================================

def clamp(x, low=0.02, high=0.98):
    return max(low, min(high, x))


def probability_b(values, alpha=2.0):
    if not values:
        return 0.5

    b = values.count("B")
    return (b + alpha) / (len(values) + 2 * alpha)


def brier(pairs):
    if not pairs:
        return None

    return sum(
        (p - (1.0 if actual == "B" else 0.0)) ** 2
        for p, actual in pairs
    ) / len(pairs)


def current_streak(seq):
    if not seq:
        return 0

    color = seq[-1]
    count = 0

    for x in reversed(seq):
        if x != color:
            break
        count += 1

    return count


# ==========================================
# SEQUENCE MODELS
# ==========================================

def recent_model(seq, window):
    data = seq[-window:]

    if len(data) < 4:
        return None

    return probability_b(data, 2.5)


def markov_model(seq, order):
    if len(seq) <= order + 3:
        return None

    context = tuple(seq[-order:])
    outcomes = []

    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            outcomes.append(seq[i])

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, 3.5)


def dna_model(seq, size):
    if len(seq) <= size + 3:
        return None

    context = tuple(seq[-size:])
    outcomes = []

    for i in range(size, len(seq)):
        if tuple(seq[i-size:i]) == context:
            outcomes.append(seq[i])

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, 4.0)


def transition_model(seq):
    if len(seq) < 6:
        return None

    last = seq[-1]
    outcomes = [
        seq[i + 1]
        for i in range(len(seq) - 1)
        if seq[i] == last
    ]

    if len(outcomes) < 4:
        return None

    return probability_b(outcomes, 3.5)


def streak_model(seq):
    if len(seq) < 7:
        return None

    color = seq[-1]
    target = current_streak(seq)
    outcomes = []

    i = 0

    while i < len(seq) - 1:
        run_color = seq[i]
        start = i

        while i + 1 < len(seq) and seq[i + 1] == run_color:
            i += 1

        length = i - start + 1

        if run_color == color and length == target:
            outcomes.append(seq[i + 1])

        i += 1

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, 3.5)


def sequence_model(seq):
    if len(seq) < 7:
        return None

    context = tuple(seq[-2:])
    outcomes = []

    for i in range(2, len(seq)):
        if tuple(seq[i-2:i]) == context:
            outcomes.append(seq[i])

    if len(outcomes) < 3:
        return None

    return probability_b(outcomes, 3.5)


# ==========================================
# DICE FEATURES
# ==========================================

def dice_features(raw):
    if not raw or not re.fullmatch(r"[1-6]{2,3}", raw):
        return None

    digits = [int(x) for x in raw]

    return {
        "n": len(digits),
        "sum": sum(digits),
        "odd": sum(x % 2 for x in digits),
        "first": digits[0],
        "last": digits[-1],
        "pattern": "".join(
            "O" if x % 2 else "E" for x in digits
        )
    }


def dice_feature_key(feature, level):
    if level == "exact":
        return (
            feature["n"],
            feature["sum"]
        )

    if level == "parity":
        return (
            feature["n"],
            feature["odd"],
            feature["pattern"]
        )

    if level == "range":
        return (
            feature["n"],
            feature["sum"] // 3
        )

    return None


def dice_link_model(games, current_dice):
    current = dice_features(current_dice)

    if not current:
        return None, "Tidak ada angka dadu"

    valid = [
        g for g in games
        if g.get("dice") and dice_features(g["dice"])
    ]

    if len(valid) < 8:
        return None, "Pasangan history dadu belum cukup"

    # Gunakan kategori paling spesifik yang memiliki sampel cukup.
    for level, minimum in (
        ("exact", 5),
        ("parity", 6),
        ("range", 7)
    ):
        key = dice_feature_key(current, level)
        outcomes = []

        for game in valid:
            feature = dice_features(game["dice"])

            if dice_feature_key(feature, level) == key:
                outcomes.append(game["result"])

        if len(outcomes) >= minimum:
            return probability_b(outcomes, 5.0), (
                f"{level}, {len(outcomes)} contoh"
            )

    return None, "Belum ditemukan hubungan dadu yang cukup"


# ==========================================
# ALL MODEL PREDICTIONS
# ==========================================

def model_predictions(seq, games=None, current_dice=None):
    models = {}

    for window in (5, 8, 12, 20):
        p = recent_model(seq, window)
        if p is not None:
            models[f"Recent-{window}"] = p

    for order in (1, 2, 3):
        p = markov_model(seq, order)
        if p is not None:
            models[f"Markov-{order}"] = p

    for size in (2, 3, 4):
        p = dna_model(seq, size)
        if p is not None:
            models[f"DNA-{size}"] = p

    for name, function in (
        ("Transition", transition_model),
        ("Streak", streak_model),
        ("Sequence", sequence_model)
    ):
        p = function(seq)
        if p is not None:
            models[name] = p

    if games is not None and current_dice:
        p, _ = dice_link_model(games, current_dice)

        if p is not None:
            models["Dice-link"] = p

    return models


# ==========================================
# BASELINES
# ==========================================

def baseline_predictions(seq):
    if not seq:
        return {}

    last = seq[-1]

    return {
        "Baseline-last": 0.65 if last == "B" else 0.35,
        "Baseline-flip": 0.35 if last == "B" else 0.65,
        "Baseline-majority": probability_b(seq, 2.0),
        "Baseline-neutral": 0.5
    }


# ==========================================
# WALK-FORWARD MODEL TEST
# ==========================================

def walk_forward(games):
    results = {}
    seq = [g["result"] for g in games]

    for end in range(8, len(seq)):
        train_games = games[:end]
        train_seq = seq[:end]
        actual = seq[end]
        target_dice = games[end].get("dice")

        predictions = model_predictions(
            train_seq,
            train_games,
            target_dice
        )

        predictions.update(
            baseline_predictions(train_seq)
        )

        for name, p in predictions.items():
            results.setdefault(name, []).append(
                (p, actual)
            )

    scores = {
        name: brier(pairs)
        for name, pairs in results.items()
        if len(pairs) >= 5
    }

    return scores, results


# ==========================================
# WEIGHTED ENSEMBLE
# ==========================================

def final_prediction(games, current_dice):
    seq = [g["result"] for g in games]

    current_models = model_predictions(
        seq,
        games,
        current_dice
    )

    current_baselines = baseline_predictions(seq)

    scores, tested = walk_forward(games)

    candidates = {}
    details = []

    # Neutral Brier score is 0.25.
    # Models that fail to beat it receive no positive weight.
    for name, p in current_models.items():
        score = scores.get(name)

        if score is None:
            continue

        skill = 0.25 - score

        if skill <= 0:
            continue

        sample_count = len(tested.get(name, []))

        # Shrink weight for small backtest samples.
        reliability = sample_count / (sample_count + 15.0)
        weight = skill * reliability

        if weight > 0:
            candidates[name] = (p, weight)
            details.append((name, p, score, sample_count))

    # Baselines are evaluated separately too.
    for name, p in current_baselines.items():
        score = scores.get(name)

        if score is None:
            continue

        skill = 0.25 - score

        if skill <= 0:
            continue

        sample_count = len(tested.get(name, []))
        reliability = sample_count / (sample_count + 15.0)
        weight = skill * reliability

        if weight > 0:
            candidates[name] = (p, weight)
            details.append((name, p, score, sample_count))

    if candidates:
        total_weight = sum(x[1] for x in candidates.values())

        combined = sum(
            p * weight
            for p, weight in candidates.values()
        ) / total_weight

        # Avoid excessive confidence from a tiny test.
        n = len(seq)
        shrink = n / (n + 20.0)

        combined = 0.5 + (combined - 0.5) * shrink

        status = "ADA MODEL YANG MENGALAHKAN BASELINE"
    else:
        combined = 0.5
        status = "BELUM ADA MODEL YANG TERBUKTI UNGGUL"

    # User requested one final B/K choice.
    # Exact tie uses the last observed result, but is marked weak.
    if combined > 0.5:
        choice = "B"
    elif combined < 0.5:
        choice = "K"
    else:
        choice = seq[-1]

    strength = abs(combined - 0.5) * 200

    return {
        "choice": choice,
        "probability": combined,
        "strength": strength,
        "status": status,
        "details": details,
        "scores": scores,
        "current_models": current_models,
        "baselines": current_baselines
    }


# ==========================================
# DICE RNG DIAGNOSTICS
# ==========================================

def theoretical_sum_distribution(n):
    dist = {0: 1}

    for _ in range(n):
        new = {}

        for old_sum, count in dist.items():
            for face in range(1, 7):
                new[old_sum + face] = (
                    new.get(old_sum + face, 0) + count
                )

        dist = new

    return dist


def dice_rng_diagnostics(games, current_dice):
    current = dice_features(current_dice)
    if not current:
        return {}

    valid = [
        g for g in games
        if g.get("dice") and dice_features(g["dice"])
    ]

    faces = []

    for game in valid:
        faces.extend(
            int(x) for x in game["dice"]
        )

    faces.extend(int(x) for x in current_dice)

    counts = Counter(faces)
    n = len(faces)

    if n:
        expected = n / 6.0
        chi_square = sum(
            (counts.get(face, 0) - expected) ** 2 / expected
            for face in range(1, 7)
        )
    else:
        chi_square = None

    entropy = 0.0

    for face in range(1, 7):
        amount = counts.get(face, 0)

        if amount:
            p = amount / n
            entropy -= p * math.log2(p)

    normalized_entropy = (
        entropy / math.log2(6)
        if n else 0
    )

    dist = theoretical_sum_distribution(current["n"])
    total_combinations = 6 ** current["n"]

    sum_probability = (
        dist.get(current["sum"], 0) / total_combinations
    )

    return {
        "count": n,
        "counts": counts,
        "chi": chi_square,
        "entropy": normalized_entropy,
        "sum_probability": sum_probability,
        "paired_games": len(valid)
    }


# ==========================================
# REPORT
# ==========================================

def build_report(games, dice):
    seq = [g["result"] for g in games]

    result = final_prediction(games, dice)
    rng = dice_rng_diagnostics(games, dice)
    feature = dice_features(dice)

    last5 = "".join(seq[-5:])
    last10 = "".join(seq[-10:])

    model_lines = []

    for name, p in result["current_models"].items():
        direction = "B" if p > 0.5 else "K" if p < 0.5 else "NETRAL"
        model_lines.append(
            f"• {name}: {direction} ({p * 100:.1f}%)"
        )

    if not model_lines:
        model_lines.append("• Belum ada model aktif.")

    baseline_lines = []

    for name, p in result["baselines"].items():
        direction = "B" if p > 0.5 else "K" if p < 0.5 else "NETRAL"
        baseline_lines.append(
            f"• {name}: {direction} ({p * 100:.1f}%)"
        )

    tested_lines = []

    for name, p, score, count in result["details"]:
        tested_lines.append(
            f"• {name}: Brier {score:.4f}, uji {count}x"
        )

    if not tested_lines:
        tested_lines.append(
            "• Belum ada model/baseline yang terbukti mengungguli netral."
        )

    face_counts = rng.get("counts", Counter())

    face_text = " | ".join(
        f"{face}:{face_counts.get(face, 0)}"
        for face in range(1, 7)
    )

    dice_link, dice_note = dice_link_model(games, dice)

    dice_link_text = (
        f"{dice_link * 100:.1f}% B"
        if dice_link is not None
        else "Belum cukup data"
    )

    return (
        f"🧠 <b>DADUGO {VERSION}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"History: <b>{len(games)} game</b>\n"
        f"Game terakhir: {games[-1]['id']}\n"
        f"B: {seq.count('B')} | K: {seq.count('K')}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🔎 <b>SEQUENCE AI</b>\n"
        f"Recent-5: <code>{last5}</code>\n"
        f"Recent-10: <code>{last10}</code>\n"
        f"Streak: {current_streak(seq)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎲 <b>DICE / RNG ANALYSIS</b>\n"
        f"Angka: <code>{dice}</code>\n"
        f"Jumlah: {feature['sum']}\n"
        f"Ganjil: {feature['odd']}\n"
        f"Genap: {feature['n'] - feature['odd']}\n"
        f"Frekuensi digit dari data berpasangan: {face_text}\n"
        f"Total digit teramati: {rng.get('count', 0)}\n"
        f"Entropy relatif: {rng.get('entropy', 0) * 100:.1f}%\n"
        f"Chi-square deskriptif: {rng.get('chi', 0):.3f}\n"
        f"Peluang teoritis jumlah: "
        f"{rng.get('sum_probability', 0) * 100:.2f}%\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🧬 <b>HUBUNGAN DADU → B/K</b>\n"
        f"Model: {dice_link_text}\n"
        f"Keterangan: {dice_note}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <b>SEMUA MODEL</b>\n"
        + "\n".join(model_lines)
        + "\n━━━━━━━━━━━━━━━━━━\n"
        f"⚖️ <b>BASELINE</b>\n"
        + "\n".join(baseline_lines)
        + "\n━━━━━━━━━━━━━━━━━━\n"
        f"🧪 <b>HASIL PENGUJIAN</b>\n"
        + "\n".join(tested_lines)
        + "\n━━━━━━━━━━━━━━━━━━\n"
        f"Status: <b>{result['status']}</b>\n"
        f"Skor arah: {result['probability'] * 100:.1f}% B / "
        f"{(1-result['probability']) * 100:.1f}% K\n"
        f"Indikasi sinyal: {result['strength']:.1f}/100\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>PILIHAN FINAL: {result['choice']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ Analisis statistik bukan pembongkar RNG. "
        f"Data sedikit tidak dapat menjamin prediksi berikutnya."
    )


# ==========================================
# TELEGRAM FLOW
# ==========================================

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
            "Kirim history game.\n"
            "Jika ingin mengaktifkan analisis hubungan dadu dengan B/K, "
            "tambahkan DICE pada setiap baris yang punya data dadu.\n\n"
            "Contoh:\n"
            "<code>GAME 675 : K DICE=523 2-0 7.46</code>\n"
            "<code>GAME 676 : B DICE=246 2-1 100.00</code>\n\n"
            "Setelah history diterima, balas pesan bot dengan angka dadu terbaru."
        )
        return

    replied = message.get("reply_to_message")

    if replied:
        saved = decode_data(replied.get("text", ""))

        if saved and saved.get("games"):
            dice = re.sub(r"\D", "", text)

            if len(dice) not in (2, 3):
                send_message(
                    chat_id,
                    "❌ Angka dadu harus 2 atau 3 digit."
                )
                return

            if any(int(x) not in range(1, 7) for x in dice):
                send_message(
                    chat_id,
                    "❌ Setiap digit dadu harus 1 sampai 6."
                )
                return

            send_message(
                chat_id,
                build_report(saved["games"], dice)
            )
            return

    games = parse_history(text)

    if len(games) < 5:
        send_message(
            chat_id,
            "❌ History tidak valid atau kurang dari 5 game.\n\n"
            "Gunakan format:\n"
            "<code>GAME 675 : K 2-0 7.46</code>\n"
            "Opsional untuk data dadu historis:\n"
            "<code>GAME 675 : K DICE=523 2-0 7.46</code>"
        )
        return

    marker = encode_data({"games": games})

    prompt = (
        "✅ <b>HISTORY DITERIMA</b>\n"
        f"Jumlah: {len(games)} game\n"
        f"Game terakhir: <b>{games[-1]['id']}</b>\n"
        f"Hasil terakhir: <b>{games[-1]['result']}</b>\n\n"
        "🎲 Balas pesan ini dengan angka dadu terbaru "
        "(2 atau 3 digit).\n\n"
        f"<tg-spoiler>{marker}</tg-spoiler>"
    )

    send_message(
  
