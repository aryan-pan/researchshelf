"""Export a paper's PDF with the group's highlights embedded as standard
PDF annotations — so the shared discussion travels into Acrobat, Zotero,
or a tablet reader. Comments ride along in each highlight's popup note."""

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Highlight, Rectangle
from pypdf.generic import ArrayObject, FloatObject, NameObject, TextStringObject
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Annotation, AnnotationArea, AnnotationComment, Paper

COLOR_HEX = {"yellow": "facc15", "green": "4ade80", "blue": "60a5fa", "pink": "f472b6"}


def annotated_pdf(db: Session, paper: Paper, pdf_path: Path) -> bytes:
    annotations = db.scalars(
        select(Annotation)
        .where(Annotation.paper_id == paper.id)
        .order_by(Annotation.page, Annotation.id)
    ).all()

    areas = set(db.scalars(
        select(AnnotationArea.annotation_id).where(
            AnnotationArea.annotation_id.in_([a.id for a in annotations])
        )
    )) if annotations else set()

    reader = PdfReader(pdf_path)
    writer = PdfWriter()
    writer.append(reader)

    for annotation in annotations:
        page_index = annotation.page - 1
        if not 0 <= page_index < len(writer.pages):
            continue
        box = writer.pages[page_index].mediabox
        width, height = float(box.width), float(box.height)

        # Stored rects are top-left-origin fractions; PDF space is
        # bottom-up points. Quad order: TL, TR, BL, BR per rect.
        quads: list[float] = []
        x0 = y0 = x1 = y1 = None
        for rect in annotation.rects:
            left = float(box.left) + rect[0] * width
            right = float(box.left) + rect[2] * width
            top = float(box.bottom) + (1 - rect[1]) * height
            bottom = float(box.bottom) + (1 - rect[3]) * height
            quads += [left, top, right, top, left, bottom, right, bottom]
            x0 = left if x0 is None else min(x0, left)
            y0 = bottom if y0 is None else min(y0, bottom)
            x1 = right if x1 is None else max(x1, right)
            y1 = top if y1 is None else max(y1, top)
        if not quads:
            continue

        comments = db.scalars(
            select(AnnotationComment)
            .where(AnnotationComment.annotation_id == annotation.id)
            .order_by(AnnotationComment.created_at)
        ).all()
        note_lines = [f"{c.user.name}: {c.content}" for c in comments]
        contents = "\n".join(note_lines)

        color = COLOR_HEX.get(annotation.color, "facc15")
        if annotation.id in areas:
            highlight = Rectangle(rect=(x0, y0, x1, y1), border_color=color)
        else:
            highlight = Highlight(
                rect=(x0, y0, x1, y1),
                quad_points=ArrayObject(FloatObject(v) for v in quads),
                highlight_color=color,
                printing=True,
            )
        highlight[NameObject("/T")] = TextStringObject(annotation.user.name)
        if contents:
            highlight[NameObject("/Contents")] = TextStringObject(contents)
        writer.add_annotation(page_number=page_index, annotation=highlight)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
