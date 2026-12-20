
import os
import re
import json
import base64
import zlib
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

MARKER = "DADUGO_DATA:"

GAME_RE = re.compile(
    r"^\s*GAME\s*(\d+)\s*:\s*([BK])\s+(\d+)\s*-\s*(\d+)(?:\s+.*)?$",
    re.I
)


def tg(method, data):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        result = json.loads(r.read().decode())
    if not result.get("ok"):
        raise RuntimeError("Telegram API error")
    return result.get("result")


def send(chat, message, reply=None, force=False):
    data = {"chat_id": chat, "text": message}
    if reply:
        data["reply_to_message_id"] = reply
    if force:
        data["reply_markup"] = {
            "force_reply": True,
            "selective": True,
            "input_field_placeholder": "Kirim angka dadu, contoh 253"
        }
    return tg("sendMessage", data)


def parse_history(text):
    games = []
    ids = set()
    errors = []

    for line in text.splitlines():
        if not re.match(r"^\s*GAME\b", line, re.I):
            continue

        m = GAME_RE.fullmatch(line)
        if not m:
            errors.append(line.strip())
            continue

        gid = int(m.group(1))
        result = m.group(2).upper()

        if gid in ids:
            return None, f"GAME {gid} terduplikasi."

        ids.add(gid)
        games.append({"id": gid, "result": result})

    if errors:
        return None, "Format baris salah:\n" + "\n".join(errors[:5])

    if len(games) < 20:
        return None, f"Terbaca {len(games)} GAME, perlu 20 GAME."

    games.sort(key=lambda x: x["id"])
    return games[-20:], None


def encode(games):
    raw = json.dumps(games, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode()


def decode(text):
    if not text or MARKER not in text:
        return None

    token = text.split(MARKER, 1)[1].split()[0]

    try:
        raw = base64.urlsafe_b64decode(token.encode())
        games = json.loads(zlib.decompress(raw))

        if len(games) != 20:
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


def analyze(games, dice):
    seq = [g["result"] for g in games]
    n = len(seq)

    b = seq.count("B")
    k = seq.count("K")

    # Frekuensi keseluruhan
    p1 = (b + 1) / (n + 2)

    # Delapan hasil terbaru
    recent = seq[-8:]
    p2 = (recent.count("B") + 1) / (len(recent) + 2)

    # Transisi setelah hasil terakhir
    transitions = [
        seq[i + 1] for i in range(n - 1)
        if seq[i] == seq[-1]
    ]

    if len(transitions) >= 3:
        p3 = (transitions.count("B") + 1) / (len(transitions) + 2)
        w3 = 0.25
    else:
        p3, w3 = 0.5, 0

    # Markov orde 2
    pairs = [
        seq[i + 2] for i in range(n - 2)
        if seq[i:i + 2] == seq[-2:]
    ]

    if len(pairs) >= 2:
        p4 = (pairs.count("B") + 1) / (len(pairs) + 2)
        w4 = 0.15
    else:
        p4, w4 = 0.5, 0

    weights = 0.25 + 0.35 + w3 + w4
    pb = (0.25 * p1 + 0.35 * p2 + w3 * p3 + w4 * p4) / weights
    pk = 1 - pb

    streak = 1
    for i in range(n - 2, -1, -1):
        if seq[i] == seq[-1]:
            streak += 1
        else:
            break

    patterns = Counter()
    for size in range(2, 7):
        for i in range(n - size + 1):
            patterns["".join(seq[i:i + size])] += 1

    repeated = sorted(
        [(p, c) for p, c in patterns.items() if c >= 2],
        key=lambda x: (-x[1], x[0])
    )[:5]

    digits = [int(x) for x in dice]
    digit_counts = Counter(digits)

    pred = "B" if pb >= 0.5 else "K"

    lines = [
        "🎲 DADUGO DUAL ENGINE V3000",
        "",
        "✅ DATA VALID",
        f"History: {len(games)}/20",
        f"GAME {games[0]['id']} - {games[-1]['id']}",
        f"B: {b} | K: {k}",
        "",
        "🎲 DATA ANGKA DADU",
        f"Angka: {dice}",
        f"Jumlah digit: {len(digits)}",
        "Frekuensi: " + " | ".join(
            f"{i}:{digit_counts.get(i, 0)}"
            for i in range(1, 7)
        ),
        "",
        "🧬 ANALISIS HISTORY",
        f"Urutan 8 terbaru: {''.join(recent)}",
        f"Hasil terakhir: {seq[-1]}",
        f"Streak: {streak}",
        "",
        "🔁 POLA BERULANG"
    ]

    if repeated:
        lines += [f"{p} = {c} kali" for p, c in repeated]
    else:
        lines.append("Belum ditemukan pengulangan kuat.")

    lines += [
        "",
        "🧠 MODEL STATISTIK",
        f"Transisi tersedia: {len(transitions)}",
        f"Markov orde 2 tersedia: {len(pairs)}",
        f"Skor B: {pb * 100:.1f}%",
        f"Skor K: {pk * 100:.1f}%",
        "",
        "🔮 PREDIKSI",
        f"{pred} - {'BESAR' if pred == 'B' else 'KECIL'}",
        "",
        "Catatan: skor bukan jaminan menang. "
        "Angka dadu dicatat terpisah dan tidak dijumlahkan."
    ]

    return "\n".join(lines)


def handle(update):
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return

    chat = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if not text:
        return

    if text.startswith("/start"):
        send(
            chat,
            "🎲 DADUGO DUAL ENGINE V3000 AKTIF\n\n"
            "Kirim 20 history GAME dalam satu pesan."
        )
        return

    if text.startswith("/cancel"):
        send(chat, "Proses dibatalkan. Kirim history baru jika ingin mulai lagi.")
        return

    # Periksa apakah pesan ini membalas permintaan angka bot.
    reply = msg.get("reply_to_message")
    if reply:
        games = decode(reply.get("text", ""))

        if games:
            if not re.fullmatch(r"[1-6]{2,3}", text):
                send(
                    chat,
                    "❌ Angka tidak valid.\n"
                    "Kirim 2 atau 3 digit, setiap digit 1 sampai 6.\n"
                    "Contoh: 26 atau 253.",
                    msg["message_id"]
                )
                return

            send(chat, analyze(games, text))
            return

    # Jika bukan balasan angka, coba baca sebagai history.
    games, error = parse_history(text)

    if error:
        send(chat, "❌ HISTORY BELUM VALID\n\n" + error)
        return

    prompt = (
        "✅ HISTORY BERHASIL DIBACA 20/20\n"
        f"GAME {games[0]['id']} - GAME {games[-1]['id']}\n"
        f"B: {sum(g['result'] == 'B' for g in games)} | "
        f"K: {sum(g['result'] == 'K' for g in games)}\n\n"
        "👇 BALAS PESAN INI DENGAN ANGKA DADU TERAKHIR.\n"
        "Contoh: 26 atau 253\n\n"
        "Belum ada prediksi. Prediksi keluar setelah angka diterima.\n\n"
        + MARKER + encode(games)
    )

    send(chat, prompt, force=True)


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
            secret = self.headers.get(
                "X-Telegram-Bot-Api-Secret-Token", ""
            )
            if secret != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 100000:
                raise ValueError("Invalid request size")

            update = json.loads(self.rfile.read(length).decode())
            handle(update)

        except Exception:
            pass

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')
        
