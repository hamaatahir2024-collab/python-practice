import json
import os

from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, Response, jsonify, render_template, request

import checker

app = Flask(__name__)


@app.get("/")
def index():
    return render_template("index.html", presets=checker.BIN_PRESETS)


@app.post("/api/check")
def api_check():
    payload = request.get_json(force=True, silent=True) or {}
    key = (payload.get("api_key") or os.getenv("STRIPE_SECRET_KEY") or "").strip()
    if not key:
        return jsonify(error="Stripe secret key is required"), 400

    mode = payload.get("mode", "setup")
    if mode not in ("setup", "pm"):
        mode = "setup"
    workers = max(1, min(int(payload.get("workers", 5)), 20))

    combos = (payload.get("combos") or "").strip()
    try:
        if combos:
            cards = checker.parse_combos(combos)
        else:
            bin_prefix = (payload.get("bin") or "").strip()
            if not bin_prefix:
                return jsonify(error="BIN prefix is required"), 400
            cards = checker.generate_cards(
                bin_prefix,
                max(1, min(int(payload.get("count", 10)), 500)),
                payload.get("expiry_mode", "random"),
                payload.get("fixed_expiry"),
            )
    except ValueError as exc:
        return jsonify(error=str(exc)), 400

    cards = cards[:500]

    def stream():
        yield f"data: {json.dumps({'type': 'start', 'total': len(cards)})}\n\n"
        live = 0
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(checker.check_card, c, key, mode) for c in cards]
            for future in as_completed(futures):
                try:
                    res = future.result()
                except Exception as exc:  # noqa: BLE001
                    res = {"status": "UNKNOWN", "message": str(exc), "latency_ms": 0}
                done += 1
                if res.get("status") in checker.LIVE_STATUSES:
                    live += 1
                yield f"data: {json.dumps({'type': 'result', 'result': res, 'done': done, 'live': live})}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'total': len(cards), 'live': live})}\n\n"

    return Response(
        stream(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, threaded=True)
