import os
import re
import json
import zlib
import base64
import urllib.request
from http.server import BaseHTTPRequestHandler
from collections import Counter

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "").strip()

VERSION = "DADUGO V500000+++++"
MARKER = "DADUGO_V500000_DATA:"
MAX_GAMES = 20

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*[:：]\s*([BK])\b",
    re.I | re.M
)

DICE_RE = re.compile(
    r"(?:DICE|DADU)\s*[:=]\s*(\d{2,3})",
    re.I
)

MARKER_RE = re.compile(
    re.escape(MARKER) + r"([A-Za-z0-9_-]+)"
)


# =========================================================
# TELEGRAM API
# =========================================================

def telegram(method, payload):
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN belum diatur di Environment Variables Vercel."
        )

    url = "https://api.telegram.org/bot{}/{}".format(
        BOT_TOKEN, method
    )

    data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(
            response.read().decode("utf-8")
        )

    if not result.get("ok"):
        raise RuntimeError("Telegram API menolak permintaan.")

    return result.get("result")


def send_text(chat_id, text, reply_to=None, force_reply=False):
    payload = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_to is not None:
        payload["reply_to_message_id"] = reply_to
        payload["allow_sending_without_reply"] = True

    if force_reply:
        payload["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Balas dengan 2 atau 3 angka dadu"
        }

    return telegram("sendMessage", payload)


# =========================================================
# TEMPORARY STATE
# History disimpan di dalam pesan ForceReply.
# Tidak membutuhkan Redis atau database.
# =========================================================

def encode_state(games):
    raw = json.dumps(
        {
            "v": 500000,
            "games": games
        },
        separators=(",", ":")
    ).encode("utf-8")

    token = base64.urlsafe_b64encode(
        zlib.compress(raw, 9)
    ).decode("ascii").rstrip("=")

    return MARKER + token


def decode_state(text):
    match = MARKER_RE.search(text or "")

    if not match:
        return None

    token = match.group(1)
    token += "=" * ((4 - len(token) % 4) % 4)

    try:
        raw = zlib.decompress(
            base64.urlsafe_b64decode(token.encode("ascii"))
        )

        data = json.loads(raw.decode("utf-8"))
        games = data.get("games")

        if not isinstance(games, list) or not games:
            return None

        clean = []

        for item in games[-MAX_GAMES:]:
            if (
                isinstance(item, dict)
                and item.get("outcome") in ("B", "K")
                and str(item.get("id", "")).isdigit()
            ):
                clean.append({
                    "id": str(item["id"]),
                    "outcome": item["outcome"]
                })

        return clean or None

    except Exception:
        return None


# =========================================================
# HISTORY PARSER
# =========================================================

def parse_history(text):
    found = {}

    for match in GAME_RE.finditer(text or ""):
        game_id = match.group(1)
        outcome = match.group(2).upper()

        found[game_id] = {
            "id": game_id,
            "outcome": outcome
        }

    games = sorted(
        found.values(),
        key=lambda x: int(x["id"])
    )[-MAX_GAMES:]

    return games


# =========================================================
# BASIC STATISTICS
# =========================================================

def clamp(p, lo=0.03, hi=0.97):
    return max(lo, min(hi, p))


def smoothed_rate(values, alpha=1.0, beta=1.0):
    if not values:
        return 0.5

    b = sum(1 for x in values if x == "B")

    return (
        b + alpha
    ) / (
        len(values) + alpha + beta
    )


# =========================================================
# AI MODEL ENSEMBLE
# =========================================================

def model_predictions(seq):
    n = len(seq)
    out = {}

    # Recent windows
    for window in (5, 8, 12, 20):
        out["Recent-{}".format(window)] = smoothed_rate(
            seq[-window:]
        )

    # Markov order 1
    if n >= 2:
        prior = seq[-1]

        pairs = [
            seq[i + 1]
            for i in range(n - 1)
            if seq[i] == prior
        ]

        out["Markov-1"] = (
            smoothed_rate(pairs)
            if pairs else smoothed_rate(seq)
        )
    else:
        out["Markov-1"] = 0.5

    # Markov order 2
    if n >= 3:
        context = tuple(seq[-2:])

        matches = [
            seq[i + 2]
            for i in range(n - 2)
            if tuple(seq[i:i + 2]) == context
        ]

        local = (
            smoothed_rate(matches)
            if matches else smoothed_rate(seq)
        )

        support = len(matches)

        out["Markov-2"] = (
            support * local + 4.0 * smoothed_rate(seq)
        ) / (support + 4.0)

    else:
        out["Markov-2"] = smoothed_rate(seq)

    # DNA / N-gram pattern
    dna_values = []

    for order in (4, 3, 2):
        if n <= order:
            continue

        context = tuple(seq[-order:])

        matches = [
            seq[i + order]
            for i in range(n - order)
            if tuple(seq[i:i + order]) == context
        ]

        if matches:
            dna_values = matches
            break

    if dna_values:
        local = smoothed_rate(dna_values)

        out["DNA-pattern"] = (
            len(dna_values) * local
            + 5.0 * smoothed_rate(seq)
        ) / (len(dna_values) + 5.0)

    else:
        out["DNA-pattern"] = smoothed_rate(seq)

    # Transition
    if n >= 2:
        last = seq[-1]

        after_last = [
            seq[i + 1]
            for i in range(n - 1)
            if seq[i] == last
        ]

        out["Transition"] = (
            smoothed_rate(after_last)
            if after_last else 0.5
        )

    else:
        out["Transition"] = 0.5

    # Exponential recency
    weights = [
        0.86 ** (n - 1 - i)
        for i in range(n)
    ]

    total = sum(weights)

    out["Recency-EW"] = (
        sum(
            w for w, x in zip(weights, seq)
            if x == "B"
        ) + 1.0
    ) / (total + 2.0)

    # Streak AI
    streak = 1

    while (
        streak < n
        and seq[-1 - streak] == seq[-1]
    ):
        streak += 1

    if n >= 2:
        last = seq[-1]

        same_after = [
            seq[i + 1]
            for i in range(n - 1)
            if seq[i] == last
        ]

        transition_p = (
            smoothed_rate(same_after)
            if same_after else 0.5
        )

        shrink = min(
            0.30,
            0.08 * max(0, streak - 1)
        )

        out["Streak-AI"] = (
            (1.0 - shrink) * transition_p
            + shrink * smoothed_rate(seq)
        )

        out["Alternation-AI"] = (
            0.75 * (1.0 - transition_p)
            + 0.25 * smoothed_rate(seq)
        )

    else:
        out["Streak-AI"] = 0.5
        out["Alternation-AI"] = 0.5

    return {
        k: clamp(v)
        for k, v in out.items()
    }


# =========================================================
# BASELINE BENCHMARKS
# Baseline hanya pembanding, bukan anggota ensemble AI.
# =========================================================

def baseline_predictions(seq):
    if not seq:
        return {
            "Last-result": 0.5,
            "Flip-last": 0.5,
            "Majority": 0.5,
            "Neutral": 0.5
        }

    last_p = (
        0.80 if seq[-1] == "B"
        else 0.20
    )

    return {
        "Last-result": last_p,
        "Flip-last": 1.0 - last_p,
        "Majority": smoothed_rate(seq),
        "Neutral": 0.5
    }


# =========================================================
# WALK-FORWARD BACKTEST
# Target tidak pernah dimasukkan ke data pelatihan.
# =========================================================

def brier(probabilities, outcomes):
    if not outcomes:
        return None

    return sum(
        (
            p - (1.0 if y == "B" else 0.0)
        ) ** 2
        for p, y in zip(probabilities, outcomes)
    ) / len(outcomes)


def walk_forward(seq):
    model_rows = {}
    base_rows = {}
    actual = []

    start = min(
        8,
        max(5, len(seq) - 1)
    )

    for end in range(start, len(seq)):
        train = seq[:end]
        target = seq[end]

        # Prediksi hanya menggunakan train.
        mp = model_predictions(train)
        bp = baseline_predictions(train)

        for name, p in mp.items():
            model_rows.setdefault(name, []).append(p)

        for name, p in bp.items():
            base_rows.setdefault(name, []).append(p)

        actual.append(target)

    model_metrics = {}
    base_metrics = {}

    for name, values in model_rows.items():
        model_metrics[name] = {
            "brier": brier(values, actual),
            "n": len(actual)
        }

    for name, values in base_rows.items():
        base_metrics[name] = {
            "brier": brier(values, actual),
            "n": len(actual)
        }

    return model_metrics, base_metrics, len(actual)


# =========================================================
# META AI
# Menggunakan skill historis dengan shrinkage.
# Baseline tidak dicampurkan ke model ensemble.
# =========================================================

def meta_ensemble(
    seq,
    current_models,
    model_metrics,
    base_metrics,
    test_n
):
    neutral = base_metrics.get(
        "Neutral", {}
    ).get("brier", 0.25)

    weights = {}

    if test_n >= 8 and neutral is not None:
        for name, metrics in model_metrics.items():
            score = metrics.get("brier")

            if score is None:
                continue

            skill = neutral - score

            if skill > 0:
                weights[name] = (
                    skill * test_n / (test_n + 20.0)
                )

    if weights:
        total = sum(weights.values())

        p = sum(
            current_models[name] * weight
            for name, weight in weights.items()
        ) / total

        active = sorted(
            weights,
            key=weights.get,
            reverse=True
        )

        return clamp(p), active, weights

    # Tidak ada bukti keunggulan: kembali netral.
    return 0.5, [], {}


# =========================================================
# DICE / RNG ANALYSIS
# Deskriptif, bukan klaim membaca RNG internal.
# =========================================================

def dice_report(dice):
    digits = [
        int(ch)
        for ch in dice
    ]

    counts = Counter(digits)

    total = sum(digits)

    even = sum(
        1 for x in digits
        if x % 2 == 0
    )

    odd = len(digits) - even

    return {
        "digits": digits,
        "sum": total,
        "even": even,
        "odd": odd,
        "unique": len(counts),
        "counts": counts,
        "pairs": [
            dice[i:i + 2]
            for i in range(len(dice) - 1)
        ]
    }


# =========================================================
# FINAL PREDICTION
# =========================================================

def format_prediction(games, dice):
    seq = [
        g["outcome"]
        for g in games
    ]

    models = model_predictions(seq)

    model_metrics, base_metrics, test_n = (
        walk_forward(seq)
    )

    p_b, active, weights = meta_ensemble(
        seq,
        models,
        model_metrics,
        base_metrics,
        test_n
    )

    # Satu pilihan final.
    if p_b > 0.5:
        pick = "BESAR (B)"

    elif p_b < 0.5:
        pick = "KECIL (K)"

    else:
        # Tie-break paksa, bukan sinyal statistik.
        pick = (
            "BESAR (B)"
            if seq[-1] == "K"
            else "KECIL (K)"
        )

    dice_data = dice_report(dice)

    pct = p_b * 100.0

    confidence = "RENDAH"

    if (
        active
        and abs(p_b - 0.5) >= 0.08
        and test_n >= 12
    ):
        confidence = "SEDANG (tetap tidak pasti)"

    lines = [
        "🎯 {}".format(VERSION),
        "Data: {} game ({}–{})".format(
            len(games),
            games[0]["id"],
            games[-1]["id"]
        ),
        "",
        "PILIHAN FINAL: {}".format(pick),
        "Skor model P(B): {:.1f}% | P(K): {:.1f}%".format(
            pct,
            100.0 - pct
        ),
        "Tingkat sinyal: {}".format(confidence),
        "",
        "🧠 AI MODEL & EVALUASI"
    ]

    if active:
        lines.append(
            "Model yang lolos evaluasi historis: "
            + ", ".join(active[:4])
        )

    else:
        lines.append(
            "Belum ada model yang terbukti mengalahkan "
            "baseline netral pada data uji."
        )

        lines.append(
            "Pilihan final di atas adalah pilihan paksa, "
            "bukan keunggulan prediksi."
        )

    lines.append(
        "Walk-forward: {} target uji; "
        "tanpa memakai hasil target saat melatih.".format(
            test_n
        )
    )

    lines.extend([
        "",
        "📊 AI BENCHMARK BASELINE "
        "(Brier lebih kecil lebih baik)"
    ])

    for name in (
        "Neutral",
        "Last-result",
        "Flip-last",
        "Majority"
    ):
        metric = base_metrics.get(
            name, {}
        ).get("brier")

        value = (
            "belum cukup data"
            if metric is None
            else "{:.3f}".format(metric)
        )

        lines.append(
            "• {}: {}".format(name, value)
        )

    lines.extend([
        "",
        "🎲 ANALISIS DADU / RNG (deskriptif saja)",
        "Angka: {} | jumlah digit: {} | genap: {} | ganjil: {}".format(
            " ".join(map(str, dice_data["digits"])),
            dice_data["sum"],
            dice_data["even"],
            dice_data["odd"]
        ),
        "Pasangan digit: {} | digit unik: {}".format(
            ", ".join(dice_data["pairs"])
            if dice_data["pairs"]
            else "tidak ada",
            dice_data["unique"]
        ),
        "Dadu tidak dimasukkan ke prediksi B/K karena "
        "belum ada data pasangan DICE per game dan "
        "urutan waktunya belum terverifikasi.",
        "Bot tidak dapat membaca atau membalik RNG internal Telegram.",
        "",
        "Catatan: 20 hasil sangat sedikit; pola acak bisa "
        "tampak seperti tren. Jangan anggap skor sebagai "
        "peluang menang yang terjamin."
    ])

    return "\n".join(lines)


# =========================================================
# DICE INPUT
# =========================================================

def extract_dice(text):
    raw = (text or "").strip()

    match = DICE_RE.search(raw)

    if match:
        return match.group(1)

    if re.fullmatch(r"\s*\d{2,3}\s*", raw):
        return re.sub(r"\s+", "", raw)

    return None


# =========================================================
# MESSAGE HANDLER
# =========================================================

def handle_message(message):
    chat = message.get("chat", {})
    chat_id = chat.get("id")
    message_id = message.get("message_id")
    text = message.get("text", "")

    if chat_id is None or not text:
        return

    # START
    if text.strip().startswith("/start"):
        send_text(
            chat_id,
            "🤖 {} aktif.\n\n"
            "Kirim 20 baris history dengan format:\n"
            "GAME 675 : K 2-0 7.46\n"
            "GAME 676 : B 2-1 100.00\n\n"
            "Setelah itu bot akan meminta angka dadu "
            "2/3 digit. Balas langsung pesan permintaan tersebut.".format(
                VERSION
            ),
            reply_to=message_id
        )
        return

    # Check whether user replied to the dice prompt.
    reply = message.get("reply_to_message") or {}

    state = decode_state(
        reply.get("text", "")
    )

    if state:
        dice = extract_dice(text)

        if not dice:
            send_text(
                chat_id,
                "Format angka dadu belum valid. "
                "Kirim tepat 2 atau 3 digit, misalnya "
                "26 atau 523, dengan membalas pesan ini.\n\n"
                + encode_state(state),
                reply_to=message_id,
                force_reply=True
            )
            return

        send_text(
            chat_id,
            format_prediction(state, dice),
            reply_to=message_id
        )
        return

    # Otherwise, parse a new history message.
    games = parse_history(text)

    if len(games) < 5:
        send_text(
            chat_id,
            "History belum terbaca. Pastikan tiap baris "
            "memakai format GAME nomor : B/K ...\n\n"
            "Contoh:\n"
            "GAME 675 : K 2-0 7.46\n\n"
            "Kirim minimal 5 baris; paling baik "
            "20 baris terbaru.",
            reply_to=message_id
        )
        return

    prompt = (
        "📥 History {} game diterima.\n\n"
        "Sekarang balas pesan INI dengan angka dadu "
        "terakhir 2 atau 3 digit (contoh: 26 atau 523).\n"
        "Jangan kirim history lagi.\n\n{}"
    ).format(
        len(games),
        encode_state(games)
    )

    send_text(
        chat_id,
        prompt,
        reply_to=message_id,
        force_reply=True
    )


# =========================================================
# VERCEL WEBHOOK
# File: api/index.py
# Handler wajib bernama lowercase: handler
# =========================================================

class handler(BaseHTTPRequestHandler):

    def _send(self, status, body):
        data = json.dumps(body).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )

        self.send_header(
            "Content-Length",
            str(len(data))
        )

        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(
            200,
            {
                "status": "Bot webhook aktif",
                "version": VERSION
            }
        )

    def do_POST(self):
        if WEBHOOK_SECRET:
            supplied = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token",
                ""
            )

            if supplied != WEBHOOK_SECRET:
                self._send(
                    403,
                    {
                        "ok": False,
                        "error": "forbidden"
                    }
                )
                return

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > 1000000:
                self._send(
                    400,
                    {
                        "ok": False,
                        "error": "invalid body"
                    }
                )
                return

            update = json.loads(
                self.rfile.read(length).decode("utf-8")
            )

            message = (
                update.get("message")
                or update.get("edited_message")
            )

            if message:
                handle_message(message)

            self._send(
                200,
                {"ok": True}
            )

        except Exception as exc:
            print(
                "Dadugo error:",
                repr(exc)
            )

            # Hindari Telegram mengulang webhook terus-menerus.
            self._send(
                200,
                {
                    "ok": False,
                    "error": "internal"
                }
            )

    def log_message(self, fmt, *args):
        return
