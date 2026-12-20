import os
import re
import json
import base64
import zlib
import urllib.request
import urllib.error
from collections import Counter

from http.server import BaseHTTPRequestHandler


BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)(?:\s+.*)?$",
    re.IGNORECASE
)

DATA_MARKER = "DADUGO_DATA:"


def telegram(method, data):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    body = json.dumps(data).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram API gagal")

    return result.get("result")


def send_message(chat_id, text, reply_to=None):
    data = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_to:
        data["reply_to_message_id"] = reply_to

    return telegram("sendMessage", data)


def parse_history(text):
    games = []
    malformed = []
    seen = set()

    for line in text.splitlines():
        if not re.match(r"^\s*GAME\b", line, re.IGNORECASE):
            continue

        match = GAME_RE.fullmatch(line)

        if not match:
            malformed.append(line.strip())
            continue

        game_id = int(match.group(1))
        result = match.group(2).upper()

        if game_id in seen:
            return None, f"Nomor GAME {game_id} terduplikasi."

        seen.add(game_id)

        games.append({
            "id": game_id,
            "result": result
        })

    if malformed:
        return None, (
            "Ada baris GAME yang formatnya salah:\n"
            + "\n".join(malformed[:5])
        )

    if not games:
        return None, "History GAME tidak ditemukan."

    games.sort(key=lambda x: x["id"])

    if len(games) < 20:
        return None, (
            f"Baru terbaca {len(games)} GAME. "
            "Kirim 20 GAME yang lengkap."
        )

    # Gunakan 20 GAME dengan nomor terbesar.
    games = games[-20:]

    return games, None


def encode_history(games):
    raw = json.dumps(games, separators=(",", ":")).encode()
    compressed = zlib.compress(raw, 9)
    return base64.urlsafe_b64encode(compressed).decode()


def decode_history(prompt):
    match = re.search(
        re.escape(DATA_MARKER) + r"([A-Za-z0-9_-]+)",
        prompt or ""
    )

    if not match:
        return None

    try:
        raw = base64.urlsafe_b64decode(match.group(1))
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


def analyze_dice(dice):
    digits = [int(x) for x in dice]
    counts = Counter(digits)

    return {
        "digits": digits,
        "counts": counts,
        "length": len(digits)
    }


def calculate_prediction(games):
    seq = [g["result"] for g in games]
    n = len(seq)

    b_count = seq.count("B")
    k_count = seq.count("K")

    # Model 1: frekuensi keseluruhan dengan prior netral.
    p_frequency = (b_count + 1) / (n + 2)

    # Model 2: jendela terbaru.
    recent = seq[-8:]
    p_recent = (recent.count("B") + 1) / (len(recent) + 2)

    # Model 3: transisi setelah hasil terakhir.
    last = seq[-1]
    transitions = []

    for i in range(n - 1):
        if seq[i] == last:
            transitions.append(seq[i + 1])

    if len(transitions) >= 3:
        p_transition = (
            transitions.count("B") + 1
        ) / (len(transitions) + 2)
        transition_weight = 0.25
    else:
        p_transition = 0.5
        transition_weight = 0.0

    # Model 4: Markov orde 2 dengan dukungan minimum.
    pairs = []
    for i in range(n - 2):
        if seq[i:i + 2] == seq[-2:]:
            pairs.append(seq[i + 2])

    if len(pairs) >= 2:
        p_markov2 = (pairs.count("B") + 1) / (len(pairs) + 2)
        markov_weight = 0.15
    else:
        p_markov2 = 0.5
        markov_weight = 0.0

    # Model ensemble. Bobot model yang minim data tidak digunakan.
    base_weights = {
        "frequency": 0.25,
        "recent": 0.35,
        "transition": transition_weight,
        "markov2": markov_weight
    }

    total_weight = sum(base_weights.values())

    p_b = (
        p_frequency * base_weights["frequency"]
        + p_recent * base_weights["recent"]
        + p_transition * base_weights["transition"]
        + p_markov2 * base_weights["markov2"]
    ) / total_weight

    p_k = 1 - p_b

    prediction = "B" if p_b >= p_k else "K"

    # Streak terakhir.
    streak = 1
    for i in range(n - 2, -1, -1):
        if seq[i] == seq[-1]:
            streak += 1
        else:
            break

    # Distribusi pola berulang.
    patterns = Counter()
    for size in range(2, 7):
        for i in range(n - size + 1):
            patterns[seq[i:i + size]] += 1

    repeated = [
        ("".join(pattern), count)
        for pattern, count in patterns.items()
        if count >= 2
    ]
    repeated.sort(key=lambda x: (-x[1], x[0]))

    return {
        "prediction": prediction,
        "p_b": p_b * 100,
        "p_k": p_k * 100,
        "b_count": b_count,
        "k_count": k_count,
        "last": last,
        "streak": streak,
        "recent": "".join(recent),
        "transitions": len(transitions),
        "markov_support": len(pairs),
        "patterns": repeated[:5]
    }


def make_report(games, dice):
    result = calculate_prediction(games)
    dice_info = analyze_dice(dice)

    b = result["b_count"]
    k = result["k_count"]

    prediction = result["prediction"]
    label = "BESAR" if prediction == "B" else "KECIL"

    patterns = result["patterns"]

    if patterns:
        pattern_text = "\n".join(
            f"• {p} muncul {c} kali"
            for p, c in patterns
        )
    else:
        pattern_text = "Belum ada pola berulang yang kuat."

    digit_counts = dice_info["counts"]
    digit_text = " | ".join(
        f"{digit}: {digit_counts.get(digit, 0)}x"
        for digit in range(1, 7)
    )

    lines = [
        "🎲 DADUGO DUAL ENGINE V3000",
        "",
        "✅ DATA BERHASIL DIBACA",
        f"History: {len(games)}/20 GAME",
        f"Rentang: GAME {games[0]['id']} - {games[-1]['id']}",
        f"B: {b} | K: {k}",
        "",
        "🎲 DATA ANGKA DADU",
        f"Angka diterima: {dice}",
        f"Jumlah digit: {len(dice)}",
        f"Frekuensi digit: {digit_text}",
        "",
        "🧬 ANALISIS POLA HISTORY",
        f"Urutan terbaru: {result['recent']}",
        f"Hasil terakhir: {result['last']}",
        f"Streak terakhir: {result['streak']}x",
        "",
        "🔬 POLA BERULANG",
        pattern_text,
        "",
        "🧠 MODEL STATISTIK",
        f"Transisi yang diuji: {result['transitions']}",
        f"Dukungan Markov orde 2: {result['markov_support']}",
        f"Skor B: {result['p_b']:.1f}%",
        f"Skor K: {result['p_k']:.1f}%",
        "",
        "🔮 PREDIKSI BERIKUTNYA",
        f"{prediction} - {label}",
        "",
        "Catatan: skor adalah keluaran model, bukan peluang menang "
        "yang terjamin. Angka dadu dicatat sebagai data mentah, "
        "tidak dijumlahkan. Satu hasil angka saja belum cukup "
        "untuk membuktikan hubungan angka dengan B/K."
    ]

    return "\n".join(lines)


def handle_update(update):
    message = update.get("message") or update.get("edited_message")

    if not message:
        return

    chat_id = message["chat"]["id"]
    message_id = message["message_id"]
    text = (message.get("text") or "").strip()

    if not text:
        return

    if text.startswith("/start"):
        send_message(
            chat_id,
            "🎲 DADUGO DUAL ENGINE V3000 AKTIF\n\n"
            "Kirim 20 history GAME dalam satu pesan.\n"
            "Saya akan membaca history dahulu, lalu meminta "
            "angka dadu terakhir."
        )
        return

    # Tahap kedua: angka dadu sebagai balasan terhadap prompt bot.
    reply = message.get("reply_to_message")

    if reply and reply.get("text"):
        games = decode_history(reply["text"])

        if games:
            if not re.fullmatch(r"[1-6]{2,3}", text):
                send_message(
                    chat_id,
                    "❌ Format angka tidak valid.\n"
                    "Kirim 2 atau 3 digit angka dadu, "
                    "masing-masing digit 1 sampai 6.\n"
                    "Contoh: 26 atau 253.",
                    message_id
                )
                return

            report = make_report(games, text)
            send_message(chat_id, report)
            return

    # Tahap pertama: membaca history.
    games, error = parse_history(text)

    if error:
        send_message(
            chat_id,
            "❌ HISTORY BELUM VALID\n\n" + error
        )
        return

    payload = encode_history(games)

    prompt = (
        "✅ HISTORY BERHASIL DIBACA: 20/20\n"
        f"GAME {games[0]['id']} - GAME {games[-1]['id']}\n\n"
        "Sekarang silakan REPLY pesan ini dengan angka dadu "
        "terakhir (2 atau 3 digit).\n\n"
        "Contoh: 26 atau 253\n\n"
        "⚠️ Belum ada prediksi. Prediksi baru keluar setelah "
        "angka dadu diterima.\n\n"
        + DATA_MARKER + payload
    )

    send_message(chat_id, prompt)


class handler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = json.dumps({
            "status": "Bot webhook aktif",
            "engine": "Dadugo Dual Engine V3000"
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
                raise ValueError("Ukuran request tidak valid")

            body = self.rfile.read(length)
            update = json.loads(body.decode("utf-8"))

            handle_update(update)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        except Exception:
            # Jangan membocorkan token atau detail internal.
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
