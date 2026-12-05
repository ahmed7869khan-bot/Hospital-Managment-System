"""Voice command endpoint: the browser sends the recognised sentence; the HMS answers with the page to open."""
from flask import Blueprint, g, jsonify, request

from ..models import Setting
from ..security import audit, roles_required

bp = Blueprint("voice", __name__, url_prefix="/voice")


@bp.route("/command", methods=["POST"])
@roles_required("reception", "doctor", "nurse", "lab", "pharmacy", "billing", "management")
def command():
    from ..extensions import db
    from ..voice_cmd import interpret
    if Setting.get("voice_enabled") != "1":
        return jsonify(url=None, say="Voice is switched off. The admin can switch it on in Settings."), 400
    text = request.form.get("text", "").strip()[:300]
    out = interpret(text, g.user)
    audit("voice command", "voice", detail=(out.get("url") or "no match")[:200])
    db.session.commit()
    return jsonify(out)
