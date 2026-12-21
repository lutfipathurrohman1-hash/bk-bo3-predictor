import os
import re
import json
import zlib
import base64
import math
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
WEBHOOK_SECRET = os.environ.get('WEBHOOK_SECRET', '').strip()
VERSION = 'V700000+++++'
MARKER = 'DADUGO_V700000_STATE:'
MAX_STATE_CHARS = 12000

GAME_RE = re.compile(r'^\s*GAME\s*(\d+)\s*[:：]\s*([BK])\b', re.I | re.M)
DICE_RE = re.compile(r'^\s*([1-6]{2,3})\s*$', re.M)


def api_call(method, payload):
    if not BOT_TOKEN:
        return None
    url = 'https://api.telegram.org/bot' + BOT_TOKEN + '/' + method
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception:
        return None


def send_text(chat_id, text, reply_to=None, force_reply=False):
    payload = {'chat_id': chat_id, 'text': text}
    if reply_to:
        payload['reply_to_message_id'] = reply_to
    if force_reply:
        payload['reply_markup'] = {
            'force_reply': True,
            'selective': True,
            'input_field_placeholder': 'Balas dengan angka dadu 2 atau 3 digit'
        }
    return api_call('sendMessage', payload)


def parse_history(text):
    found = {}
    for match in GAME_RE.finditer(text or ''):
        game_id = int(match.group(1))
        result = match.group(2).upper()
        found[game_id] = result
    games = [{'id': k, 'result': found[k]} for k in sorted(found)]
    return games[-20:]


def encode_state(games):
    raw = json.dumps(games, separators=(',', ':')).encode('utf-8')
    token = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode('ascii').rstrip('=')
    return MARKER + token


def decode_state(text):
    if not text or MARKER not in text:
        return None
    token = text.split(MARKER, 1)[1].split()[0].strip()
    try:
        token += '=' * (-len(token) % 4)
        raw = zlib.decompress(base64.urlsafe_b64decode(token.encode('ascii')))
        games = json.loads(raw.decode('utf-8'))
        if not isinstance(games, list) or not 5 <= len(games) <= 20:
            return None
        clean = []
        for g in games:
            if not isinstance(g, dict) or g.get('result') not in ('B', 'K'):
                return None
            clean.append({'id': int(g['id']), 'result': g['result']})
        return clean
    except Exception:
        return None


def clamp(x, lo=0.05, hi=0.95):
    return max(lo, min(hi, x))


def smoothed_rate(items, prior=0.5, strength=4.0):
    if not items:
        return prior
    b = sum(1 for x in items if x == 'B')
    return (b + prior * strength) / (len(items) + strength)


def markov_probability(seq, order):
    if len(seq) <= order:
        return None
    context = tuple(seq[-order:])
    outcomes = []
    for i in range(order, len(seq)):
        if tuple(seq[i-order:i]) == context:
            outcomes.append(seq[i])
    if not outcomes:
        return None
    return smoothed_rate(outcomes, prior=smoothed_rate(seq[:-1], strength=8), strength=5 + order * 2)


def dna_probability(seq, n):
    if len(seq) <= n:
        return None
    context = tuple(seq[-n:])
    outcomes = []
    for i in range(n, len(seq)):
        if tuple(seq[i-n:i]) == context:
            outcomes.append(seq[i])
    if len(outcomes) < 2:
        return None
    return smoothed_rate(outcomes, prior=smoothed_rate(seq[:-1], strength=10), strength=7 + n * 2)


def transition_probability(seq):
    if len(seq) < 3:
        return None
    last = seq[-1]
    outcomes = [seq[i+1] for i in range(len(seq)-1) if seq[i] == last]
    if len(outcomes) < 2:
        return None
    return smoothed_rate(outcomes, prior=smoothed_rate(seq[:-1], strength=8), strength=6)


def streak_probability(seq):
    if len(seq) < 3:
        return None
    last = seq[-1]
    run = 1
    for x in reversed(seq[:-1]):
        if x == last:
            run += 1
        else:
            break
    # Shrink strongly: streak length alone is not reliable evidence.
    recent = seq[-min(10, len(seq)):]
    base = smoothed_rate(recent, strength=8)
    signed = 1 if last == 'B' else -1
    strength = min(0.035 * max(0, run - 1), 0.09)
    return clamp(base + signed * strength)


def alternation_probability(seq):
    if len(seq) < 4:
        return None
    transitions = sum(1 for a, b in zip(seq[-8:-1], seq[-7:]) if a != b)
    total = min(7, len(seq)-1)
    rate = transitions / total if total else 0
    base = smoothed_rate(seq[:-1], strength=8)
    # Only a tiny adjustment; alternation is not assumed to persist.
    if rate >= 0.75:
        return clamp(0.5 * base + 0.5 * (1 - base))
    if rate <= 0.25:
        return clamp(0.75 * base + 0.25 * (1 - base))
    return base


def recent_probability(seq, window):
    part = seq[-min(window, len(seq)):]
    if not part:
        return None
    return smoothed_rate(part, prior=0.5, strength=max(3, len(part) * 0.35))


def model_predictions(seq):
    return {
        'Recent-5 AI': recent_probability(seq, 5),
        'Recent-8 AI': recent_probability(seq, 8),
        'Recent-12 AI': recent_probability(seq, 12),
        'Markov-1 AI': markov_probability(seq, 1),
        'Markov-2 AI': markov_probability(seq, 2),
        'Markov-3 AI': markov_probability(seq, 3),
        'DNA-2 AI': dna_probability(seq, 2),
        'DNA-3 AI': dna_probability(seq, 3),
        'Transition AI': transition_probability(seq),
        'Streak AI': streak_probability(seq),
        'Alternation AI': alternation_probability(seq),
    }


def brier(predictions, actuals):
    if not predictions:
        return None
    return sum((p - (1.0 if y == 'B' else 0.0)) ** 2 for p, y in zip(predictions, actuals)) / len(predictions)


def walk_forward_scores(seq):
    names = list(model_predictions(seq).keys())
    scores = {name: [] for name in names}
    actuals = []
    # At each step, only use results strictly before the target index.
    start = max(8, min(12, len(seq) - 4))
    for target in range(start, len(seq)):
        train = seq[:target]
        preds = model_predictions(train)
        actuals.append(seq[target])
        for name in names:
            p = preds.get(name)
            if p is not None and math.isfinite(p):
                scores[name].append((target, p, seq[target]))
    return scores, actuals


def model_weights(seq):
    scores, _ = walk_forward_scores(seq)
    weights = {}
    for name, rows in scores.items():
        # Very small samples cannot establish an edge; keep a modest equal prior.
        if len(rows) < 5:
            weights[name] = 0.0
            continue
        loss = sum((p - (1.0 if y == 'B' else 0.0)) ** 2 for _, p, y in rows) / len(rows)
        # Skill relative to neutral Brier 0.25, with shrinkage for tiny samples.
        raw_skill = max(0.0, 0.25 - loss)
        reliability = len(rows) / (len(rows) + 12.0)
        weights[name] = raw_skill * reliability
    total = sum(weights.values())
    if total <= 1e-9:
        return {k: 0.0 for k in weights}
    return {k: v / total for k, v in weights.items()}



def baseline_report(seq):
    rows = {'Last-result baseline': [], 'Majority baseline': [], 'Neutral baseline': []}
    start = max(8, min(12, len(seq) - 4))
    for target in range(start, len(seq)):
        train = seq[:target]
        actual = 1.0 if seq[target] == 'B' else 0.0
        last_p = 1.0 if train[-1] == 'B' else 0.0
        majority_p = 1.0 if train.count('B') > train.count('K') else 0.0
        for name, p in (('Last-result baseline', last_p), ('Majority baseline', majority_p), ('Neutral baseline', 0.5)):
            rows[name].append((p - actual) ** 2)
    return {name: (sum(vals) / len(vals) if vals else None) for name, vals in rows.items()}


def final_prediction(games):
    seq = [g['result'] for g in games]
    preds = model_predictions(seq)
    weights = model_weights(seq)
    active = [(name, p, weights.get(name, 0.0)) for name, p in preds.items() if p is not None and weights.get(name, 0.0) > 0]
    if active:
        p_b = sum(p * w for _, p, w in active) / sum(w for _, _, w in active)
    else:
        # Neutral fallback with a slight shrink toward the full-history rate.
        p_b = smoothed_rate(seq, prior=0.5, strength=12)
    # Avoid exaggerated confidence from a tiny sample.
    p_b = 0.5 + (p_b - 0.5) * 0.72
    if p_b > 0.5000001:
        pick = 'B'
    elif p_b < 0.4999999:
        pick = 'K'
    else:
        # Tie fallback is only a deterministic display choice, not an edge claim.
        b_count = sum(1 for x in seq if x == 'B')
        k_count = len(seq) - b_count
        pick = 'B' if b_count > k_count else 'K'
    confidence = abs(p_b - 0.5) * 200
    return pick, p_b, confidence, preds, weights


def dice_report(dice):
    digits = [int(ch) for ch in dice]
    counts = Counter(digits)
    parity = '-'.join('G' if x % 2 == 0 else 'A' for x in digits)
    pairs = [dice[i:i+2] for i in range(len(dice)-1)]
    pair_text = ', '.join(pairs) if pairs else '-'
    start_end = dice[0] + dice[-1] if len(dice) > 1 else dice
    repeated = [str(k) for k, v in counts.items() if v > 1]
    freq = ', '.join(f'{k}:{counts.get(k, 0)}' for k in range(1, 7))
    return {
        'start': dice[0], 'end': dice[-1], 'pairs': pair_text,
        'start_end': start_end, 'sum': sum(digits), 'parity': parity,
        'repeat': ', '.join(repeated) if repeated else 'tidak ada', 'freq': freq
    }


def process_message(message):
    chat = message.get('chat') or {}
    chat_id = chat.get('id')
    text_in = (message.get('text') or '').strip()
    if not chat_id or not text_in:
        return
    if text_in.startswith('/start') or text_in.startswith('/help'):
        send_text(chat_id,
            'DADUGO ' + VERSION + '\n\nKirim 20 history terbaru dengan format GAME 123 : B/K ...\n' +
            'Bot akan meminta angka dadu terakhir. Balas langsung pesan permintaan itu dengan 2 atau 3 digit angka dadu (1-6).')
        return

    reply = message.get('reply_to_message') or {}
    state = decode_state(reply.get('text', ''))
    if state:
        dice_match = DICE_RE.fullmatch(text_in)
        if not dice_match:
            send_text(chat_id, 'Format angka dadu belum valid. Kirim 2 atau 3 digit, setiap digit 1 sampai 6, dengan membalas pesan permintaan angka dadu.')
            return
        dice = dice_match.group(1)
        pick, p_b, confidence, preds, weights = final_prediction(state)
        dr = dice_report(dice)
        label = 'BESAR' if pick == 'B' else 'KECIL'
        confidence_label = 'sangat rendah' if confidence < 3 else ('rendah' if confidence < 7 else 'terbatas')
        active_models = sorted([(name, w) for name, w in weights.items() if w > 0], key=lambda x: x[1], reverse=True)[:3]
        model_line = ', '.join(f'{name} {weight*100:.0f}%' for name, weight in active_models) if active_models else 'Belum ada model yang terbukti unggul pada sampel ini'
        base = baseline_report([g['result'] for g in state])
        base_line = ' | '.join(f'{name}: {score:.3f}' for name, score in base.items() if score is not None)
        lines = [
            'DADUGO ' + VERSION,
            f'GAME TERAKHIR: {state[-1]["id"]} = {state[-1]["result"]}',
            f'DADU DITERIMA: {dice}',
            f'Pola dadu: awal {dr["start"]}, akhir {dr["end"]}, pasangan {dr["pairs"]}, awal-akhir {dr["start_end"]}',
            f'Jumlah: {dr["sum"]} | ganjil/genap: {dr["parity"]} | angka berulang: {dr["repeat"]}',
            f'Frekuensi digit: {dr["freq"]}',
            '',
            f'PILIHAN FINAL: {label}',
            f'Estimasi model B: {p_b*100:.1f}% | K: {(1-p_b)*100:.1f}%',
            f'Kekuatan sinyal: {confidence_label}',
            f'Model teratas: {model_line}',
            f'Baseline Brier (lebih kecil lebih baik): {base_line}',
            '',
            'Catatan: pola dadu hanya dibaca sebagai diagnostik RNG, tidak dipakai untuk mengklaim prediksi B/K karena tidak ada data pasangan dadu-hasil historis. Prediksi B/K berasal dari history.'
        ]
        send_text(chat_id, '\n'.join(lines))
        return

    games = parse_history(text_in)
    if len(games) < 5:
        send_text(chat_id, 'History belum terbaca. Pastikan ada minimal 5 baris seperti: GAME 675 : K 2-0 7.46\nHuruf B/K harus tertulis di setiap baris.')
        return
    state_text = encode_state(games)
    prompt = ('History diterima: ' + str(len(games)) + ' game. Game terakhir: ' + str(games[-1]['id']) + ' = ' + games[-1]['result'] +
              '\nSekarang balas pesan ini dengan angka dadu terakhir (2 atau 3 digit, angka 1-6).\n\n' + state_text)
    send_text(chat_id, prompt, force_reply=True)


class handler(BaseHTTPRequestHandler):
    def _respond(self, code, body):
        data = json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._respond(200, {'status': 'Bot webhook aktif', 'version': VERSION})

    def do_POST(self):
        if WEBHOOK_SECRET:
            supplied = self.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
            if supplied != WEBHOOK_SECRET:
                self._respond(403, {'ok': False})
                return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            update = json.loads(self.rfile.read(length).decode('utf-8'))
            message = update.get('message') or update.get('edited_message') or {}
            process_message(message)
            self._respond(200, {'ok': True, 'version': VERSION})
        except Exception:
            self._respond(200, {'ok': True, 'version': VERSION})

    def log_message(self, fmt, *args):
        return
