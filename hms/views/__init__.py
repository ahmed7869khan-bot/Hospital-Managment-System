"""Screens, one module per department."""
from flask import abort

from ..extensions import db


def get_or_404(model, ident):
    obj = db.session.get(model, ident)
    if obj is None:
        abort(404)
    return obj
