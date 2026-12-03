# -*- coding: utf-8 -*-
from html import escape
from math import atan2, cos, sin
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


BASE = Path(r"C:\Users\thait\.codex\visualizations\2026\09\04\01a06b0a-2744-7030-baf3-ea5249272ecf")
PNG = BASE / "edututor-collection-tables.png"
DRAWIO = BASE / "edututor-collection-tables.drawio"
W, H = 2600, 1760
IMG = Image.new("RGB", (W, H), "white")
D = ImageDraw.Draw(IMG)
FONT = r"C:\Windows\Fonts\segoeui.ttf"
FONT_BOLD = r"C:\Windows\Fonts\segoeuib.ttf"

INK = "#172B4D"
MUTED = "#52627A"
GRID = "#D8E1ED"
STROKE = "#71839A"
BLUE = "#2563EB"
TEAL = "#0F766E"
PURPLE = "#6D48C7"
ORANGE = "#B45309"
PALE = "#F3F6FA"

def font(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


def txt(x, y, s, size=17, color=INK, bold=False, anchor=None):
    D.text((x, y), s, font=font(size, bold), fill=color, anchor=anchor)


def table(x, y, w, name, rows, accent=BLUE):
    header_h, col_h, row_h = 46, 34, 34
    h = header_h + col_h + row_h * len(rows)
    D.rounded_rectangle((x + 5, y + 6, x + w + 5, y + h + 6), radius=8, fill="#E7ECF2")
    D.rounded_rectangle((x, y, x + w, y + h), radius=8, fill="white", outline=STROKE, width=2)
    D.rounded_rectangle((x, y, x + w, y + header_h), radius=8, fill=accent)
    D.rectangle((x, y + header_h - 10, x + w, y + header_h), fill=accent)
    title_size = 22
    while D.textbbox((0, 0), name, font=font(title_size, True))[2] > w - 24 and title_size > 16:
        title_size -= 1
    txt(x + 16, y + 9, name, title_size, "white", True)
    cy = y + header_h
    D.rectangle((x, cy, x + w, cy + col_h), fill=PALE)
    f = font(15, True)
    col1 = int(w * 0.35)
    col2 = int(w * 0.27)
    col3 = w - col1 - col2
    col_edges = [x, x + col1, x + col1 + col2, x + w]
    for xx in col_edges[1:-1]:
        D.line((xx, cy, xx, cy + col_h + row_h * len(rows)), fill=GRID, width=1)
    D.line((x, cy + col_h, x + w, cy + col_h), fill=GRID, width=1)
    D.text((x + 9, cy + 7), "Trường", font=f, fill=INK)
    D.text((x + col1 + 9, cy + 7), "Kiểu", font=f, fill=INK)
    D.text((x + col1 + col2 + 9, cy + 7), "Ràng buộc", font=f, fill=INK)
    cy += col_h
    for field, dtype, rule in rows:
        D.line((x, cy + row_h, x + w, cy + row_h), fill=GRID, width=1)
        D.text((x + 9, cy + 7), field, font=font(15), fill=INK)
        D.text((x + col1 + 9, cy + 7), dtype, font=font(15), fill=INK)
        D.text((x + col1 + col2 + 9, cy + 7), rule, font=font(14), fill=INK)
        cy += row_h
    return (x, y, x + w, y + h)


def arrow(points, color=STROKE, dashed=False, width=3, head=13):
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dx, dy = x2 - x1, y2 - y1
        length = (dx * dx + dy * dy) ** 0.5
        if not length:
            continue
        ux, uy = dx / length, dy / length
        if dashed:
            pos = 0
            while pos < length - head:
                end = min(pos + 12, length - head)
                D.line((x1 + ux * pos, y1 + uy * pos, x1 + ux * end, y1 + uy * end), fill=color, width=width)
                pos += 21
        else:
            D.line((x1, y1, x2, y2), fill=color, width=width)
    (x1, y1), (x2, y2) = points[-2], points[-1]
    a = atan2(y2 - y1, x2 - x1)
    p1 = (x2 - head * cos(a) + head * 0.55 * sin(a), y2 - head * sin(a) - head * 0.55 * cos(a))
    p2 = (x2 - head * cos(a) - head * 0.55 * sin(a), y2 - head * sin(a) + head * 0.55 * cos(a))
    D.polygon([(x2, y2), p1, p2], fill=color)


def rel(x, y, label, color):
    f = font(15, True)
    bb = D.textbbox((0, 0), label, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    D.rounded_rectangle((x, y, x + tw + 16, y + th + 10), radius=9, fill="white", outline=GRID, width=1)
    D.text((x + 8, y + 4), label, font=f, fill=color)


txt(70, 38, "SƠ ĐỒ LIÊN KẾT VÀ CẤU TRÚC BẢNG DỮ LIỆU", 36, INK, True)
txt(72, 88, "EduTutor · Mô tả collection MongoDB theo dạng bảng · PK: mã định danh · REF: tham chiếu document", 19, MUTED)

# Draw connectors first, then table boxes.
arrow([(270, 400), (365, 650)], BLUE)
arrow([(730, 365), (590, 650)], BLUE)
arrow([(1230, 490), (760, 650)], BLUE)
arrow([(470, 1040), (720, 1190)], TEAL, dashed=True)
arrow([(1230, 490), (1015, 650)], PURPLE)
arrow([(1230, 490), (1430, 650)], PURPLE)
arrow([(1940, 365), (1990, 365)], ORANGE)
arrow([(1730, 365), (1810, 650)], ORANGE)
arrow([(2200, 400), (2220, 650)], ORANGE)
rel(285, 520, "1:N", BLUE)
rel(630, 510, "1:N", BLUE)
rel(870, 530, "1:N", BLUE)
rel(735, 1090, "1:N · request tùy chọn", TEAL)
rel(970, 555, "1:N", PURPLE)
rel(1290, 555, "1:N", PURPLE)
rel(1945, 322, "1:N", ORANGE)
rel(1742, 500, "1:N", ORANGE)
rel(2205, 505, "0..1:N", ORANGE)

# Parent collections
table(60, 150, 420, "students", [
    ("id", "Long", "PK"),
    ("name", "String", "Bắt buộc"),
    ("email", "Email", "Duy nhất"),
    ("phone", "String", "Tùy chọn"),
    ("parent", "Reference", "Tùy chọn"),
], BLUE)
table(520, 150, 420, "subjects", [
    ("id", "Long", "PK"),
    ("slug", "String", "Duy nhất"),
    ("name", "String", "Bắt buộc"),
    ("status", "Integer", "0 hoặc 1"),
], BLUE)
table(980, 150, 500, "tutors", [
    ("id", "Long", "PK"),
    ("slug", "String", "Duy nhất"),
    ("name", "String", "Bắt buộc"),
    ("email", "Email", "Duy nhất"),
    ("phone", "String", "Tùy chọn"),
    ("experience_years", "Integer", ">= 0"),
    ("teaching_mode", "String", "Online/offline/cả hai"),
    ("status", "String", "Active/inactive"),
], BLUE)
table(1520, 150, 420, "provinces", [
    ("id", "Long", "PK"),
    ("slug", "String", "Duy nhất"),
    ("name", "String", "Bắt buộc"),
], ORANGE)
table(1990, 150, 420, "wards", [
    ("id", "Long", "PK"),
    ("slug", "String", "Duy nhất"),
    ("name", "String", "Bắt buộc"),
    ("province", "Reference", "Bắt buộc"),
], ORANGE)

# Request and tutor-support collections
table(170, 650, 580, "learning_requests", [
    ("id", "Long", "PK"),
    ("student", "Reference", "Bắt buộc"),
    ("tutor", "Reference", "Bắt buộc"),
    ("subject", "Reference", "Bắt buộc"),
    ("proposed_date", "Date", "Tùy chọn"),
    ("proposed_slots", "List[Dict]", "Tùy chọn"),
    ("recurrence_end_date", "Date", "Tùy chọn"),
    ("mode", "String", "Online/trực tiếp"),
    ("location/url", "String", "Theo hình thức"),
    ("status", "String", "Pending/accepted/declined/cancelled"),
], TEAL)
table(790, 650, 450, "tutor_availability", [
    ("id", "Long", "PK"),
    ("tutor", "Reference", "Bắt buộc"),
    ("weekday", "Integer", "0 đến 6"),
    ("period", "String", "Morning/afternoon/evening"),
    ("is_available", "Boolean", "Mặc định true"),
], PURPLE)
table(1280, 650, 470, "tutor_subjects", [
    ("id", "Long", "PK"),
    ("tutor", "Reference", "Bắt buộc"),
    ("subject", "Reference", "Bắt buộc"),
    ("level", "String", "Tùy chọn"),
    ("price_per_hour", "Integer", ">= 0"),
], PURPLE)
table(1790, 650, 470, "tutor_teaching_areas", [
    ("id", "Long", "PK"),
    ("tutor", "Reference", "Bắt buộc"),
    ("province", "Reference", "Bắt buộc"),
    ("ward", "Reference", "Tùy chọn"),
], TEAL)

# Lessons
table(500, 1190, 650, "lessons", [
    ("id", "Long", "PK"),
    ("student", "Reference", "Bắt buộc"),
    ("tutor", "Reference", "Bắt buộc"),
    ("subject", "Reference", "Bắt buộc"),
    ("request", "Reference", "Tùy chọn"),
    ("session_date", "Date", "Bắt buộc"),
    ("start_time/end_time", "String", "Bắt buộc"),
    ("mode", "String", "Online/trực tiếp"),
    ("location/url", "String", "Theo hình thức"),
    ("status", "String", "Scheduled/completed/cancelled/no_show"),
], TEAL)

txt(70, 1635, "learning_requests và lessons cùng tham chiếu student, tutor, subject. lessons.request là tùy chọn.", 17, MUTED)
txt(70, 1665, "tutor_subjects là collection trung gian biểu diễn quan hệ N:N giữa tutors và subjects.", 17, MUTED)
txt(70, 1695, "Bảng chỉ là cách trình bày cấu trúc collection; Reference được kiểm tra ở tầng nghiệp vụ, không phải khóa ngoại SQL.", 17, MUTED)

IMG.save(PNG, format="PNG", optimize=True)

# Editable diagrams.net model. Each entity is an HTML table block.
entities = [
    ("students", "students", [("id", "Long", "PK"), ("name", "String", "Required"), ("email", "Email", "Unique"), ("phone", "String", "Optional"), ("parent", "Reference", "Optional")], 60, 150, 420, BLUE),
    ("subjects", "subjects", [("id", "Long", "PK"), ("slug", "String", "Unique"), ("name", "String", "Required"), ("status", "Integer", "0 or 1")], 520, 150, 420, BLUE),
    ("tutors", "tutors", [("id", "Long", "PK"), ("slug", "String", "Unique"), ("name", "String", "Required"), ("email", "Email", "Unique"), ("phone", "String", "Optional"), ("experience_years", "Integer", ">= 0"), ("teaching_mode", "String", "Online/offline/both"), ("status", "String", "Active/inactive")], 980, 150, 500, BLUE),
    ("provinces", "provinces", [("id", "Long", "PK"), ("slug", "String", "Unique"), ("name", "String", "Required")], 1520, 150, 420, ORANGE),
    ("wards", "wards", [("id", "Long", "PK"), ("slug", "String", "Unique"), ("name", "String", "Required"), ("province", "Reference", "Required")], 1990, 150, 420, ORANGE),
    ("learning_requests", "learning_requests", [("id", "Long", "PK"), ("student", "Reference", "Required"), ("tutor", "Reference", "Required"), ("subject", "Reference", "Required"), ("proposed_date", "Date", "Optional"), ("proposed_slots", "List[Dict]", "Optional"), ("recurrence_end_date", "Date", "Optional"), ("mode", "String", "Online/in-person"), ("location/url", "String", "By mode"), ("status", "String", "Pending/accepted/declined/cancelled")], 170, 650, 580, TEAL),
    ("tutor_availability", "tutor_availability", [("id", "Long", "PK"), ("tutor", "Reference", "Required"), ("weekday", "Integer", "0 to 6"), ("period", "String", "Morning/afternoon/evening"), ("is_available", "Boolean", "Default true")], 790, 650, 450, PURPLE),
    ("tutor_subjects", "tutor_subjects", [("id", "Long", "PK"), ("tutor", "Reference", "Required"), ("subject", "Reference", "Required"), ("level", "String", "Optional"), ("price_per_hour", "Integer", ">= 0")], 1280, 650, 470, PURPLE),
    ("tutor_teaching_areas", "tutor_teaching_areas", [("id", "Long", "PK"), ("tutor", "Reference", "Required"), ("province", "Reference", "Required"), ("ward", "Reference", "Optional")], 1790, 650, 470, TEAL),
    ("lessons", "lessons", [("id", "Long", "PK"), ("student", "Reference", "Required"), ("tutor", "Reference", "Required"), ("subject", "Reference", "Required"), ("request", "Reference", "Optional"), ("session_date", "Date", "Required"), ("start_time/end_time", "String", "Required"), ("mode", "String", "Online/in-person"), ("location/url", "String", "By mode"), ("status", "String", "Scheduled/completed/cancelled/no_show")], 500, 1190, 650, TEAL),
]

def table_html(name, rows):
    body = "".join(
        f"<tr><td>{escape(field)}</td><td>{escape(dtype)}</td><td>{escape(rule)}</td></tr>"
        for field, dtype, rule in rows
    )
    return (
        "<table style='width:100%;border-collapse:collapse;font-family:Arial,sans-serif;font-size:13px;color:#172B4D'>"
        f"<tr><th colspan='3' style='font-size:17px;background:#F3F6FA;padding:7px;text-align:left'>{escape(name)}</th></tr>"
        "<tr><th style='padding:5px;border:1px solid #D8E1ED'>Field</th><th style='padding:5px;border:1px solid #D8E1ED'>Type</th><th style='padding:5px;border:1px solid #D8E1ED'>Constraint</th></tr>"
        + "".join(f"<tr>{''.join(f'<td style=\"padding:5px;border:1px solid #D8E1ED\">{escape(value)}</td>' for value in row)}</tr>" for row in rows)
        + "</table>"
    )

cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
for ident, name, rows, x, y, w, accent in entities:
    h = 80 + 30 * len(rows)
    value = table_html(name, rows)
    style = f"shape=rectangle;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacing=2;fillColor=#FFFFFF;strokeColor={accent};fontColor=#172B4D;strokeWidth=1.5;"
    cells.append(f'<mxCell id="{ident}" value="{value}" style="{style}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')

edges = [
    ("e_student_request", "1:N", "students", "learning_requests", "#2563EB"),
    ("e_subject_request", "1:N", "subjects", "learning_requests", "#2563EB"),
    ("e_tutor_request", "1:N", "tutors", "learning_requests", "#2563EB"),
    ("e_request_lessons", "1:N; request optional", "learning_requests", "lessons", "#0F766E"),
    ("e_tutor_availability", "1:N", "tutors", "tutor_availability", "#6D48C7"),
    ("e_tutor_subjects", "1:N", "tutors", "tutor_subjects", "#6D48C7"),
    ("e_subject_tutor_subjects", "1:N", "subjects", "tutor_subjects", "#6D48C7"),
    ("e_province_wards", "1:N", "provinces", "wards", "#B45309"),
    ("e_province_areas", "1:N", "provinces", "tutor_teaching_areas", "#B45309"),
    ("e_ward_areas", "0..1:N", "wards", "tutor_teaching_areas", "#B45309"),
    ("e_tutor_areas", "1:N", "tutors", "tutor_teaching_areas", "#0F766E"),
    ("e_student_lessons", "1:N", "students", "lessons", "#0F766E"),
    ("e_tutor_lessons", "1:N", "tutors", "lessons", "#0F766E"),
    ("e_subject_lessons", "1:N", "subjects", "lessons", "#0F766E"),
]
for ident, value, source, target, color in edges:
    style = f"edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;strokeColor={color};strokeWidth=2;endArrow=block;endFill=1;fontColor=#172B4D;labelBackgroundColor=#FFFFFF;"
    cells.append(f'<mxCell id="{ident}" value="{escape(value)}" style="{style}" edge="1" parent="1" source="{source}" target="{target}"><mxGeometry relative="1" as="geometry"/></mxCell>')

notes = '<mxCell id="notes" value="PK: mã định danh · REF: tham chiếu document · Các bảng dưới đây mô tả collection MongoDB; không phải bảng SQL." style="text;html=1;strokeColor=none;fillColor=none;align=left;verticalAlign=middle;fontSize=16;fontColor=#52627A;" vertex="1" parent="1"><mxGeometry x="60" y="1635" width="2200" height="40" as="geometry"/></mxCell>'
cells.append(notes)
model = (
    '<mxfile host="app.diagrams.net" modified="2026-10-26T00:00:00.000Z" agent="EduTutor" version="24.7.17">'
    '<diagram id="edututor-table-erd" name="ERD và cấu trúc collection">'
    '<mxGraphModel dx="2600" dy="1760" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="2600" pageHeight="1760" math="0" shadow="0">'
    '<root>' + ''.join(cells) + '</root></mxGraphModel></diagram></mxfile>'
)
DRAWIO.write_text(model, encoding="utf-8")
print(PNG)
print(DRAWIO)
