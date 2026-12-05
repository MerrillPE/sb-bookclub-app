from flask_wtf import FlaskForm
from wtforms import StringField, DateField, DateTimeLocalField, SelectField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, InputRequired, Length, Optional

from app.models import BookStatus


# Catch picked_by field left empty to keep coerce from failing
def _coerce_picked_by(value):
    if value in (None, "", "None"):
        return None
    return int(value)

class BookForm(FlaskForm):
    title = StringField("Title", validators=[DataRequired()])
    author = StringField("Author", validators=[DataRequired()])
    cover_url = StringField("Cover URL")
    isbn = StringField("ISBN", validators=[Optional()])
    status = SelectField(
        "Status",
        choices=[(s.name, s.value.replace("_", " ").title()) for s in BookStatus],
        validators=[DataRequired()]
    )
    picked_by = SelectField("Picked By", coerce=_coerce_picked_by, validators=[Optional()])
    reading_start_date = DateField("Start Date", validators=[Optional()])
    reading_end_date = DateField("End Date", validators=[Optional()])
    submit = SubmitField("Save Book")

class RatingForm(FlaskForm):
    score = SelectField(
        "Score",
        choices=[(str(x / 2), str(x / 2)) for x in range(2, 11)], # Populate list of 1-5 ratings with .5 increments
        coerce=float,
        validators=[DataRequired()],
        )
    comment = TextAreaField("Comment", validators=[Length(max=500)], render_kw={"rows": 3, "maxlength": 500})
    submit = SubmitField("Submit Review")

class DeleteForm(FlaskForm):
    """No fields needed -- exists purely to give the delete button a CSRF token."""
    submit = SubmitField("Delete")


class MeetingForm(FlaskForm):
    # Rendered as <input type="datetime-local">; the value is a naive wall-clock time in the
    # club's timezone, stored as-is (see Meeting in app/models.py).
    starts_at = DateTimeLocalField("Date & time", format="%Y-%m-%dT%H:%M", validators=[InputRequired()])
    location = StringField("Where", validators=[Optional(), Length(max=200)], render_kw={"maxlength": 200})
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=500)], render_kw={"rows": 2, "maxlength": 500})
    submit = SubmitField("Add meeting")


class QuoteForm(FlaskForm):
    text = TextAreaField("Passage", validators=[DataRequired(), Length(max=500)], render_kw={"rows": 3, "maxlength": 500})
    page = StringField("Page", validators=[Optional(), Length(max=20)], render_kw={"maxlength": 20})
    submit = SubmitField("Save quote")
