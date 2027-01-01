import os
import re
import calendar
from io import BytesIO
from datetime import date

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    send_file
)

from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import text
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer,
    PageBreak,
    CondPageBreak
)
from dotenv import load_dotenv

# --------------------------------------------------
# LOAD ENVIRONMENT VARIABLES
# --------------------------------------------------

load_dotenv()

# --------------------------------------------------
# FLASK APP
# --------------------------------------------------

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv(
    "SECRET_KEY",
    "change-this-secret-key"
)

# --------------------------------------------------
# DATABASE CONFIGURATION
# --------------------------------------------------
# PostgreSQL is running locally on port 4000.
#
# Recommended: put these values in .env:
# DB_USER=postgres
# DB_PASSWORD=your_postgres_password
# DB_HOST=localhost
# DB_PORT=4000
# DB_NAME=coach_attendance
#
# DATABASE_URL may also be supplied directly in .env.
# If DATABASE_URL is present, it takes priority.

database_url = os.getenv("DATABASE_URL")

if not database_url:
    db_user = os.getenv("DB_USER", "postgres")
    db_password = os.getenv("DB_PASSWORD")
    db_host = os.getenv("DB_HOST", "localhost")
    db_port = os.getenv("DB_PORT", "4000")
    db_name = os.getenv("DB_NAME", "coach_attendance")

    if not db_password:
        raise RuntimeError(
            "PostgreSQL password is missing. Add DB_PASSWORD to your .env file."
        )

    # URL-encode the password so special characters such as @, #, %, :, /, etc.
    # do not break the PostgreSQL connection URL.
    from urllib.parse import quote_plus

    database_url = (
        f"postgresql+psycopg://{db_user}:{quote_plus(db_password)}"
        f"@{db_host}:{db_port}/{db_name}"
    )

# Fix old postgres:// URLs if required
if database_url.startswith("postgres://"):
    database_url = database_url.replace(
        "postgres://",
        "postgresql://",
        1
    )

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)


# ==================================================
# DATABASE MODELS
# ==================================================

class User(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    username = db.Column(
        db.String(100),
        unique=True,
        nullable=False
    )

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )


class Student(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    name = db.Column(
        db.String(150),
        nullable=False
    )

    batch = db.Column(
        db.String(100),
        nullable=False
    )

    phone = db.Column(
        db.String(20)
    )

    active = db.Column(
        db.Boolean,
        default=True
    )


class Attendance(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("student.id"),
        nullable=False
    )

    attendance_date = db.Column(
        db.Date,
        nullable=False
    )

    status = db.Column(
        db.String(20),
        nullable=False
    )

    # 1 = Session 1, 2 = Session 2
    session_no = db.Column(
        db.Integer,
        nullable=False,
        default=1,
        server_default="1"
    )

    student = db.relationship(
        "Student",
        backref="attendance_records"
    )


class CoachAttendance(db.Model):

    id = db.Column(
        db.Integer,
        primary_key=True
    )

    attendance_date = db.Column(
        db.Date,
        unique=True,
        nullable=False
    )

    status = db.Column(
        db.String(20),
        nullable=False
    )


# ==================================================
# LOGIN HELPER
# ==================================================

def login_required():

    return "user_id" in session


# ==================================================
# HOME
# ==================================================

@app.route("/")
def index():

    if not login_required():
        return redirect(url_for("login"))

    return redirect(url_for("dashboard"))


# ==================================================
# LOGIN
# ==================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form.get("username")
        password = request.form.get("password")

        user = User.query.filter_by(
            username=username
        ).first()

        if user and check_password_hash(
            user.password_hash,
            password
        ):

            session["user_id"] = user.id
            session["username"] = user.username

            return redirect(
                url_for("dashboard")
            )

        flash(
            "Invalid username or password.",
            "danger"
        )

    return render_template("login.html")


# ==================================================
# LOGOUT
# ==================================================

@app.route("/logout")
def logout():

    session.clear()

    return redirect(
        url_for("login")
    )


# ==================================================
# FIRST-TIME ACCOUNT SETUP
# ==================================================

@app.route("/setup", methods=["GET", "POST"])
def setup():

    existing_user = User.query.first()

    if existing_user:

        flash(
            "Account already exists. Please login.",
            "warning"
        )

        return redirect(
            url_for("login")
        )

    if request.method == "POST":

        username = request.form.get("username")
        password = request.form.get("password")

        if not username or not password:

            flash(
                "Username and password are required.",
                "danger"
            )

            return redirect(
                url_for("setup")
            )

        password_hash = generate_password_hash(
            password
        )

        user = User(
            username=username,
            password_hash=password_hash
        )

        db.session.add(user)
        db.session.commit()

        flash(
            "Account created successfully. Please login.",
            "success"
        )

        return redirect(
            url_for("login")
        )

    return render_template("setup.html")


# ==================================================
# DASHBOARD
# ==================================================

@app.route("/dashboard")
def dashboard():

    if not login_required():
        return redirect(url_for("login"))

    today = date.today()

    total_students = Student.query.filter_by(
        active=True
    ).count()

    # Students are counted once even though attendance is taken twice a day.
    # A student present in at least one session counts as present.
    present_ids = {
        r[0] for r in db.session.query(Attendance.student_id).filter_by(
            attendance_date=today,
            status="Present"
        ).all()
    }

    absent_ids = {
        r[0] for r in db.session.query(Attendance.student_id).filter_by(
            attendance_date=today,
            status="Absent"
        ).all()
    } - present_ids

    present_today = len(present_ids)
    absent_today = len(absent_ids)

    return render_template(
        "dashboard.html",
        total_students=total_students,
        present_today=present_today,
        absent_today=absent_today,
        today=today
    )


# ==================================================
# STUDENTS
# ==================================================

@app.route("/students", methods=["GET", "POST"])
def students():

    if not login_required():
        return redirect(url_for("login"))

    if request.method == "POST":

        name = request.form.get("name")
        batch = request.form.get("batch")
        phone = request.form.get("phone")

        if not name or not batch:

            flash(
                "Student name and batch are required.",
                "danger"
            )

            return redirect(
                url_for("students")
            )

        student = Student(
            name=name,
            batch=batch,
            phone=phone,
            active=True
        )

        db.session.add(student)
        db.session.commit()

        flash(
            "Student added successfully.",
            "success"
        )

        return redirect(
            url_for("students")
        )

    students_list = Student.query.order_by(
        Student.name
    ).all()

    return render_template(
        "students.html",
        students=students_list
    )


# ==================================================
# ACTIVATE / DEACTIVATE STUDENT
# ==================================================

@app.route("/students/<int:student_id>/toggle")
def toggle_student(student_id):

    if not login_required():
        return redirect(url_for("login"))

    student = Student.query.get_or_404(
        student_id
    )

    student.active = not student.active

    db.session.commit()

    return redirect(
        url_for("students")
    )


# ==================================================
# DELETE STUDENT
# ==================================================

@app.route("/students/<int:student_id>/delete", methods=["POST"])
def delete_student(student_id):

    if not login_required():
        return redirect(url_for("login"))

    student = Student.query.get_or_404(
        student_id
    )

    student_name = student.name

    # Remove the student's attendance records first
    Attendance.query.filter_by(
        student_id=student.id
    ).delete()

    db.session.delete(student)

    db.session.commit()

    flash(
        f"Student '{student_name}' deleted.",
        "success"
    )

    return redirect(
        url_for("students")
    )


# ==================================================
# MARK ATTENDANCE
# ==================================================

@app.route("/attendance", methods=["GET", "POST"])
def attendance():

    if not login_required():
        return redirect(url_for("login"))

    selected_date = request.args.get(
        "date",
        date.today().isoformat()
    )

    selected_batch = request.args.get(
        "batch",
        ""
    )

    attendance_date = date.fromisoformat(
        selected_date
    )

    selected_session = 2 if request.args.get("session") == "2" else 1

    batches = db.session.query(
        Student.batch
    ).filter(
        Student.active == True
    ).distinct().all()

    batches = [
        batch[0]
        for batch in batches
    ]

    students_query = Student.query.filter_by(
        active=True
    )

    if selected_batch:

        students_query = students_query.filter_by(
            batch=selected_batch
        )

    students_list = students_query.order_by(
        Student.name
    ).all()

    if request.method == "POST":

        attendance_date = date.fromisoformat(
            request.form.get("attendance_date")
        )

        batch = request.form.get("batch")

        selected_session = 2 if request.form.get("session") == "2" else 1

        for student in students_list:

            status = request.form.get(
                f"status_{student.id}"
            )

            if not status:
                continue

            existing = Attendance.query.filter_by(
                student_id=student.id,
                attendance_date=attendance_date,
                session_no=selected_session
            ).first()

            if existing:

                existing.status = status

            else:

                record = Attendance(
                    student_id=student.id,
                    attendance_date=attendance_date,
                    status=status,
                    session_no=selected_session
                )

                db.session.add(record)

        db.session.commit()

        flash(
            "Attendance saved successfully.",
            "success"
        )

        return redirect(
            url_for(
                "attendance",
                date=attendance_date.isoformat(),
                batch=batch,
                session=selected_session
            )
        )

    attendance_data = {}

    for student in students_list:

        record = Attendance.query.filter_by(
            student_id=student.id,
            attendance_date=attendance_date,
            session_no=selected_session
        ).first()

        if record:
            attendance_data[student.id] = record.status

    return render_template(
        "attendance.html",
        students=students_list,
        batches=batches,
        selected_date=attendance_date,
        selected_batch=selected_batch,
        selected_session=selected_session,
        attendance_data=attendance_data
    )


# ==================================================
# PERSONAL ATTENDANCE
# ==================================================

@app.route(
    "/my-attendance",
    methods=["GET", "POST"]
)
def my_attendance():

    if not login_required():
        return redirect(url_for("login"))

    if request.method == "POST":

        attendance_date = date.fromisoformat(
            request.form.get("attendance_date")
        )

        status = request.form.get(
            "status"
        )

        existing = CoachAttendance.query.filter_by(
            attendance_date=attendance_date
        ).first()

        if existing:

            existing.status = status

        else:

            record = CoachAttendance(
                attendance_date=attendance_date,
                status=status
            )

            db.session.add(record)

        db.session.commit()

        flash(
            "Your attendance has been saved.",
            "success"
        )

        return redirect(
            url_for("my_attendance")
        )

    history = CoachAttendance.query.order_by(
        CoachAttendance.attendance_date.desc()
    ).all()

    return render_template(
        "my_attendance.html",
        history=history,
        today=date.today()
    )


# ==================================================
# EXPORT ATTENDANCE TO EXCEL
# ==================================================

@app.route("/export")
def export_excel():

    if not login_required():
        return redirect(url_for("login"))

    month = request.args.get(
        "month"
    )

    if not month:

        month = date.today().strftime(
            "%Y-%m"
        )

    year, month_number = map(
        int,
        month.split("-")
    )

    first_day = date(year, month_number, 1)
    days_in_month = calendar.monthrange(year, month_number)[1]
    last_day = date(year, month_number, days_in_month)

    records = Attendance.query.filter(
        Attendance.attendance_date >= first_day,
        Attendance.attendance_date <= last_day
    ).all()

    # (student_id, day) -> "Present" / "Absent"
    # Present in any session counts as Present for that day.
    marks = {}

    for record in records:

        key = (record.student_id, record.attendance_date.day)

        if record.status == "Present":
            marks[key] = "Present"
        else:
            marks.setdefault(key, "Absent")

    students_with_records = {
        record.student_id for record in records
    }

    # Active students, plus anyone inactive who still has records this month
    students_list = Student.query.filter(
        (Student.active == True)
        | (Student.id.in_(students_with_records))
    ).order_by(
        Student.batch,
        Student.name
    ).all()

    # ----------------------------------------------
    # CREATE EXCEL REGISTER
    # ----------------------------------------------

    workbook = Workbook()

    sheet = workbook.active
    sheet.title = "Register"

    FONT = "Arial"

    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    header_fill = PatternFill("solid", fgColor="111827")
    sunday_fill = PatternFill("solid", fgColor="E5E7EB")
    present_fill = PatternFill("solid", fgColor="DCFCE7")
    absent_fill = PatternFill("solid", fgColor="FEE2E2")

    header_font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
    normal_font = Font(name=FONT, size=10)
    present_font = Font(name=FONT, bold=True, color="166534", size=10)
    absent_font = Font(name=FONT, bold=True, color="991B1B", size=10)

    FIRST_DAY_COL = 4                                  # column D
    total_col = FIRST_DAY_COL + days_in_month          # Present total
    last_col = total_col + 1                           # Absent total

    header_row = 3
    first_data_row = 4
    last_data_row = first_data_row + len(students_list) - 1

    # Title
    sheet.cell(row=1, column=1).value = (
        f"Attendance Register - {first_day.strftime('%B %Y')}"
    )
    sheet.cell(row=1, column=1).font = Font(name=FONT, bold=True, size=14)
    sheet.merge_cells(
        start_row=1, start_column=1, end_row=1, end_column=last_col
    )
    sheet.cell(row=1, column=1).alignment = Alignment(horizontal="left")

    # Header row
    headers = {1: "No.", 2: "Student Name", 3: "Batch"}

    for day in range(1, days_in_month + 1):

        day_date = date(year, month_number, day)

        headers[FIRST_DAY_COL + day - 1] = (
            f"{day:02d}\n{day_date.strftime('%a')}"
        )

    headers[total_col] = "Present"
    headers[last_col] = "Absent"

    for col in range(1, last_col + 1):

        cell = sheet.cell(row=header_row, column=col)
        cell.value = headers[col]
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cell.border = border

    sheet.row_dimensions[header_row].height = 32

    # Student rows
    for index, student in enumerate(students_list):

        row = first_data_row + index

        sheet.cell(row=row, column=1).value = index + 1
        sheet.cell(row=row, column=2).value = student.name
        sheet.cell(row=row, column=3).value = student.batch

        for day in range(1, days_in_month + 1):

            day_date = date(year, month_number, day)

            col = FIRST_DAY_COL + day - 1
            cell = sheet.cell(row=row, column=col)

            status = marks.get((student.id, day))

            if status == "Present":
                cell.value = "P"
                cell.fill = present_fill
                cell.font = present_font

            elif status == "Absent":
                cell.value = "A"
                cell.fill = absent_fill
                cell.font = absent_font

            else:
                cell.font = normal_font

                if day_date.weekday() == 6:           # Sunday
                    cell.fill = sunday_fill

        # Totals (formulas, so they update if you edit the sheet)
        first_letter = get_column_letter(FIRST_DAY_COL)
        last_letter = get_column_letter(total_col - 1)

        sheet.cell(row=row, column=total_col).value = (
            f'=COUNTIF({first_letter}{row}:{last_letter}{row},"P")'
        )
        sheet.cell(row=row, column=last_col).value = (
            f'=COUNTIF({first_letter}{row}:{last_letter}{row},"A")'
        )

        for col in range(1, last_col + 1):

            cell = sheet.cell(row=row, column=col)
            cell.border = border

            if col in (1, 2, 3, total_col, last_col):
                cell.font = normal_font

            if col != 2 and col != 3:
                cell.alignment = Alignment(horizontal="center")

    # Daily present count row
    if students_list:

        totals_row = last_data_row + 1

        sheet.cell(row=totals_row, column=2).value = "Present count"
        sheet.cell(row=totals_row, column=2).font = Font(
            name=FONT, bold=True, size=10
        )

        for col in range(FIRST_DAY_COL, total_col):

            letter = get_column_letter(col)

            cell = sheet.cell(row=totals_row, column=col)
            cell.value = (
                f'=COUNTIF({letter}{first_data_row}:{letter}{last_data_row},"P")'
            )
            cell.font = Font(name=FONT, bold=True, size=10)
            cell.alignment = Alignment(horizontal="center")

        for col in range(1, last_col + 1):
            sheet.cell(row=totals_row, column=col).border = border

        legend_row = totals_row + 2

    else:

        legend_row = first_data_row + 1

    sheet.cell(row=legend_row, column=2).value = (
        "P = Present,  A = Absent,  grey = Sunday,  blank = not marked"
    )
    sheet.cell(row=legend_row, column=2).font = Font(
        name=FONT, italic=True, size=9
    )

    # Widths, frozen panes, print setup
    sheet.column_dimensions["A"].width = 5
    sheet.column_dimensions["B"].width = 26
    sheet.column_dimensions["C"].width = 16

    for col in range(FIRST_DAY_COL, total_col):
        sheet.column_dimensions[get_column_letter(col)].width = 5

    sheet.column_dimensions[get_column_letter(total_col)].width = 9
    sheet.column_dimensions[get_column_letter(last_col)].width = 9

    sheet.freeze_panes = sheet.cell(row=first_data_row, column=FIRST_DAY_COL)

    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    # ----------------------------------------------
    # SAVE EXCEL IN MEMORY
    # ----------------------------------------------

    output = BytesIO()

    workbook.save(output)

    output.seek(0)

    filename = (
        f"attendance_{year}_{month_number:02d}.xlsx"
    )

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype=(
            "application/vnd.openxmlformats-officedocument"
            ".spreadsheetml.sheet"
        )
    )


# ==================================================
# EXPORT STUDENTS LIST TO PDF (grouped by batch)
# ==================================================

def natural_key(value):

    # "Batch 2" comes before "Batch 10"
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", value or "")
    ]


def build_students_pdf(students_list):

    page_size = A4
    margin = 40

    students_sorted = sorted(
        students_list,
        key=lambda s: (natural_key(s.batch), (s.name or "").lower())
    )

    batches = {}

    for student in students_sorted:
        batches.setdefault(student.batch, []).append(student)

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ListTitle",
        parent=styles["Title"],
        fontSize=18,
        spaceAfter=2
    )

    date_style = ParagraphStyle(
        "ListDate",
        parent=styles["Normal"],
        alignment=1,
        fontSize=9,
        textColor=colors.HexColor("#6B7280"),
        spaceAfter=14
    )

    batch_style = ParagraphStyle(
        "ListBatch",
        parent=styles["Heading2"],
        fontSize=13,
        spaceBefore=12,
        spaceAfter=6
    )

    dark = colors.HexColor("#111827")
    light = colors.HexColor("#F3F4F6")

    story = [
        Paragraph("Students List", title_style),
        Paragraph(
            f"Generated on {date.today().strftime('%d %B %Y')}",
            date_style
        )
    ]

    if not batches:
        story.append(Paragraph("No students found.", styles["Normal"]))

    for batch_name, batch_students in batches.items():

        # Start a new page if there is no room for the heading plus a few rows
        story.append(CondPageBreak(110))

        story.append(
            Paragraph(
                f"{escape(batch_name or '-')} "
                f"&nbsp;-&nbsp; {len(batch_students)} students",
                batch_style
            )
        )

        data = [["No.", "Student Name"]]

        for number, student in enumerate(batch_students, start=1):

            data.append([
                str(number),
                student.name
            ])

        table = Table(
            data,
            colWidths=[50, 465],
            repeatRows=1
        )

        table.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 10),
            ("BACKGROUND", (0, 0), (-1, 0), dark),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, light]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D1D5DB")),
            ("ALIGN", (0, 0), (0, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (1, 0), (-1, -1), 8),
        ]))

        story.append(table)

    def footer(canvas, doc):

        canvas.saveState()
        canvas.setFont("Helvetica", 8)

        canvas.drawRightString(
            page_size[0] - margin,
            22,
            f"Page {doc.page}"
        )

        canvas.restoreState()

    output = BytesIO()

    doc = SimpleDocTemplate(
        output,
        pagesize=page_size,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=40,
        bottomMargin=40,
        title="Students List"
    )

    doc.build(story, onFirstPage=footer, onLaterPages=footer)

    output.seek(0)

    return output


@app.route("/export-students-pdf")
def export_students_pdf():

    if not login_required():
        return redirect(url_for("login"))

    # Active students only
    students_list = Student.query.filter_by(
        active=True
    ).all()

    pdf = build_students_pdf(students_list)

    return send_file(
        pdf,
        as_attachment=True,
        download_name="students_list.pdf",
        mimetype="application/pdf"
    )


# ==================================================
# CREATE DATABASE TABLES
# ==================================================

with app.app_context():

    db.create_all()

    # Existing databases: add the new session column once.
    # Old records become Session 1.
    if db.engine.dialect.name == "postgresql":

        db.session.execute(text(
            "ALTER TABLE attendance "
            "ADD COLUMN IF NOT EXISTS session_no INTEGER NOT NULL DEFAULT 1"
        ))

        db.session.commit()


# ==================================================
# RUN APPLICATION
# ==================================================

if __name__ == "__main__":

    app.run(
        debug=True
    )