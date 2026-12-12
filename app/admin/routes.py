from datetime import datetime
from functools import wraps

from flask import (
    Blueprint, abort, flash, redirect, render_template, request, url_for
)

from flask_login import login_required, current_user

from app.bylaws import DEFAULT_BYLAWS_TEXT
from app.models import BylawsRevision, Invite, Member, PasswordReset, _naive_utcnow
from app.extensions import db
from app.admin.forms import BylawsForm, CreateInviteForm, RevokeInviteForm, GenerateResetForm


bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@bp.route("/invites", methods=["GET", "POST"])
@login_required
@admin_required
def invites():
    form = CreateInviteForm()

    if form.validate_on_submit():
        expires_at = None
        if form.expires_at.data:
            # Naive UTC, per the _naive_utcnow() convention in app/models.py.
            expires_at = datetime.combine(form.expires_at.data, datetime.max.time())
        Invite.create(expires_at=expires_at)
        flash("Invite created.", "success")
        return redirect(url_for("admin.invites"))

    # Grey out past days in the date picker. Only a browser hint -- CreateInviteForm's
    # validate_expires_at is the real check -- so it uses the same "today in UTC" rule. Set
    # per request (not as a static render_kw on the form class) since "today" changes.
    form.expires_at.render_kw = {"min": _naive_utcnow().date().isoformat()}

    all_invites = Invite.query.order_by(Invite.created_at.desc()).all()
    all_invites.sort(key=lambda i: i.status_label != "Pending")
    return render_template(
        "admin/invites.html",
        form=form,
        revoke_form=RevokeInviteForm(),
        invites=all_invites,
    )


@bp.route("/invites/<int:invite_id>/revoke", methods=["POST"])
@login_required
@admin_required
def revoke_invite(invite_id):
    if not RevokeInviteForm().validate_on_submit():
        abort(400)
    invite = db.get_or_404(Invite, invite_id)
    if invite.used_at is not None:
        flash("Can't revoke an invite that's already been used.", "error")
        return redirect(url_for("admin.invites"))
    db.session.delete(invite)
    db.session.commit()
    return redirect(url_for("admin.invites"))


@bp.route("/members")
@login_required
@admin_required
def members():
    all_members = Member.query.order_by(Member.display_name).all()
    pending_resets = {}
    for r in PasswordReset.query.filter_by(used_at=None).order_by(PasswordReset.created_at.desc()).all():
        if not r.is_expired:
            pending_resets.setdefault(r.member_id, r)
    return render_template(
        "admin/members.html",
        members=all_members,
        reset_form=GenerateResetForm(),
        pending_resets=pending_resets,
    )


@bp.route("/members/<int:member_id>/reset", methods=["POST"])
@login_required
@admin_required
def generate_reset(member_id):
    if not GenerateResetForm().validate_on_submit():
        abort(400)
    member = db.get_or_404(Member, member_id)
    PasswordReset.query.filter_by(member_id=member.id, used_at=None).delete()
    PasswordReset.create(member)
    flash(f"Reset link generated for {member.display_name}.", "success")
    return redirect(url_for("admin.members"))


@bp.route("/bylaws", methods=["GET", "POST"])
@login_required
@admin_required
def bylaws():
    current = BylawsRevision.latest()
    current_text = current.text if current else DEFAULT_BYLAWS_TEXT
    form = BylawsForm()

    if form.validate_on_submit():
        text = _normalise(form.text.data)
        if current and text == current.text:
            flash("No changes to save.", "success")
        else:
            db.session.add(BylawsRevision(text=text, created_by_id=current_user.id))
            db.session.commit()
            flash("Bylaws updated.", "success")
        return redirect(url_for("bylaws"))

    if request.method == "GET":
        # ?revision=<id> loads an older version into the editor (nothing is saved until Save).
        loaded = None
        if request.args.get("revision", type=int):
            loaded = db.get_or_404(BylawsRevision, request.args.get("revision", type=int))
        form.text.data = loaded.text if loaded else current_text
    else:
        loaded = None

    revisions = BylawsRevision.query.order_by(BylawsRevision.created_at.desc(), BylawsRevision.id.desc()).limit(20).all()
    return render_template("admin/bylaws.html", form=form, revisions=revisions, current=current, loaded=loaded)


def _normalise(text):
    # Normalise Windows line endings from the textarea so "unchanged" compares honestly.
    return text.replace("\r\n", "\n").strip() + "\n"
