"""共享中文 PDF 评议报告生成引擎（ReportLab 内置 STSong-Light CID 字体，跨平台零字体依赖）。"""

from __future__ import annotations

import io
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

CHINESE_FONT_NAME = "STSong-Light"
_FONT_REGISTERED = False


def _ensure_chinese_font() -> None:
    global _FONT_REGISTERED
    if _FONT_REGISTERED:
        return
    pdfmetrics.registerFont(UnicodeCIDFont(CHINESE_FONT_NAME))
    _FONT_REGISTERED = True


@dataclass
class EvaluationPdfPayload:
    """统一评议报告数据对象（仅包含脱敏匿名专家字段，严禁传入专家实名/账号/单位）。"""

    thesis_code: str
    title: str
    school_name: str = ""
    college_name: str = ""
    major: str = ""
    student_name: str = ""
    student_no: str = ""
    supervisor: str = ""
    graduation_year: int | None = None
    thesis_type: str = "毕业论文"
    discipline_category: str = ""
    round_no: int = 1
    avg_score: Decimal | float | str | None = None
    grade: str = ""
    grade_label: str = ""
    is_passed: bool | None = None
    summary_comment: str = ""
    expert_opinions: list[dict[str, Any]] = field(default_factory=list)
    report_title: str = "本科毕业论文抽检评议报告"


def _value(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _fmt_bool(value: Any) -> str:
    if value is None:
        return "-"
    return "是" if bool(value) else "否"


def _fmt_score(value: Any) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{Decimal(str(value)):.2f}"
    except Exception:
        return str(value)


def _as_paragraph(text: Any, style: ParagraphStyle) -> Paragraph:
    return Paragraph(xml_escape(str(text or "")), style)


def _validate_opinion(opinion: dict[str, Any]) -> dict[str, Any]:
    """仅输出唯一统一脱敏字段集，任何额外字段（如真实姓名/单位）都不会进入 PDF。"""
    allowed = (
        "expert_alias",
        "total_score",
        "grade",
        "grade_label",
        "is_passed",
        "veto_triggered",
        "veto_reason",
        "comment",
    )
    return {key: opinion.get(key) for key in allowed}


def generate_evaluation_pdf(payload: EvaluationPdfPayload | Mapping[str, Any]) -> bytes:
    """生成以 %PDF- 开头的合法中文 PDF 报告字节流。"""
    _ensure_chinese_font()
    thesis_code = _value(payload, "thesis_code", "") or ""
    title = _value(payload, "title", "") or ""
    report_title = _value(payload, "report_title", "本科毕业论文抽检评议报告") or "本科毕业论文抽检评议报告"

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=str(report_title),
        author="",
        creator="",
        producer="",
    )

    base_styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ChineseTitle",
        parent=base_styles["Title"],
        fontName=CHINESE_FONT_NAME,
        fontSize=18,
        leading=24,
        alignment=1,
        spaceAfter=8,
    )
    heading_style = ParagraphStyle(
        "ChineseHeading",
        parent=base_styles["Heading2"],
        fontName=CHINESE_FONT_NAME,
        fontSize=13,
        leading=18,
        spaceBefore=10,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "ChineseBody",
        parent=base_styles["BodyText"],
        fontName=CHINESE_FONT_NAME,
        fontSize=10.5,
        leading=16,
    )
    cell_style = ParagraphStyle(
        "ChineseCell",
        parent=body_style,
        fontSize=9.5,
        leading=13,
    )

    story: list[Any] = [_as_paragraph(report_title, title_style)]

    # 一、论文信息
    story.append(_as_paragraph("一、论文基本信息", heading_style))
    info_rows = [
        ("论文编号", thesis_code, "评审轮次", str(_value(payload, "round_no", 1) or 1)),
        ("论文题目", title, "毕业届别", _value(payload, "graduation_year", "") or "-"),
        ("学科门类", _value(payload, "discipline_category", "") or "-", "论文类型", _value(payload, "thesis_type", "") or "-"),
        ("所在高校", _value(payload, "school_name", "") or "-", "二级学院", _value(payload, "college_name", "") or "-"),
        ("专业", _value(payload, "major", "") or "-", "指导教师", _value(payload, "supervisor", "") or "-"),
        ("学生姓名", _value(payload, "student_name", "") or "-", "学号", _value(payload, "student_no", "") or "-"),
    ]
    info_table = Table(
        [
            [
                _as_paragraph(label_a, cell_style),
                _as_paragraph(value_a, cell_style),
                _as_paragraph(label_b, cell_style),
                _as_paragraph(value_b, cell_style),
            ]
            for label_a, value_a, label_b, value_b in info_rows
        ],
        colWidths=[24 * mm, 62 * mm, 24 * mm, 62 * mm],
    )
    info_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef2ff")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#eef2ff")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("FONTNAME", (0, 0), (-1, -1), CHINESE_FONT_NAME),
            ]
        )
    )
    story.append(info_table)

    # 二、汇总成绩
    story.append(_as_paragraph("二、汇总成绩", heading_style))
    avg_score = _value(payload, "avg_score", None)
    grade = _value(payload, "grade", "") or "-"
    grade_label = _value(payload, "grade_label", "") or ""
    is_passed = _value(payload, "is_passed", None)
    summary_table = Table(
        [
            [
                _as_paragraph("平均分", cell_style),
                _as_paragraph(_fmt_score(avg_score), cell_style),
                _as_paragraph("等级", cell_style),
                _as_paragraph(f"{grade}（{grade_label}）" if grade_label else str(grade), cell_style),
                _as_paragraph("是否合格", cell_style),
                _as_paragraph(_fmt_bool(is_passed), cell_style),
            ]
        ],
        colWidths=[20 * mm, 26 * mm, 18 * mm, 34 * mm, 24 * mm, 24 * mm],
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
                ("FONTNAME", (0, 0), (-1, -1), CHINESE_FONT_NAME),
            ]
        )
    )
    story.append(summary_table)

    # 三、组长反馈总结
    story.append(_as_paragraph("三、组长反馈总结", heading_style))
    story.append(_as_paragraph(_value(payload, "summary_comment", "") or "（无）", body_style))

    # 四、匿名专家明细
    story.append(_as_paragraph("四、匿名专家评议明细", heading_style))
    opinions = _value(payload, "expert_opinions", []) or []
    if not opinions:
        story.append(_as_paragraph("（无专家明细）", body_style))
    else:
        header = [
            _as_paragraph("专家", cell_style),
            _as_paragraph("总分", cell_style),
            _as_paragraph("等级", cell_style),
            _as_paragraph("合格", cell_style),
            _as_paragraph("一票否决", cell_style),
            _as_paragraph("评语", cell_style),
        ]
        rows = [header]
        for raw_opinion in opinions:
            op = _validate_opinion(raw_opinion)
            alias = op.get("expert_alias") or "专家"
            grade_text = op.get("grade") or "-"
            if op.get("grade_label"):
                grade_text = f"{grade_text}（{op['grade_label']}）"
            veto_text = "是" if op.get("veto_triggered") else "否"
            if op.get("veto_triggered") and op.get("veto_reason"):
                veto_text = f"是：{op['veto_reason']}"
            rows.append(
                [
                    _as_paragraph(alias, cell_style),
                    _as_paragraph(_fmt_score(op.get("total_score")), cell_style),
                    _as_paragraph(grade_text, cell_style),
                    _as_paragraph(_fmt_bool(op.get("is_passed")), cell_style),
                    _as_paragraph(veto_text, cell_style),
                    _as_paragraph(op.get("comment") or "", cell_style),
                ]
            )
        detail_table = Table(rows, colWidths=[20 * mm, 18 * mm, 30 * mm, 14 * mm, 30 * mm, 60 * mm], repeatRows=1)
        detail_table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("FONTNAME", (0, 0), (-1, -1), CHINESE_FONT_NAME),
                ]
            )
        )
        story.append(detail_table)

    story.append(Spacer(1, 6 * mm))
    story.append(_as_paragraph("说明：本报告专家明细已统一脱敏，仅展示匿名专家编号、分数、等级与评语。", body_style))

    doc.build(story)
    return buffer.getvalue()
