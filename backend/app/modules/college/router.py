"""学校二级学院端 `/api/v1/college` REST 路由。"""

# FastAPI 依赖声明使用函数默认参数；B008 是框架要求，不适用于普通函数调用规则。
# ruff: noqa: B008

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_roles
from app.core.enums import UserRole
from app.db.session import get_db
from app.modules.college import service
from app.modules.college.schemas import ThesisCreateRequest, ThesisUpdateRequest
from app.schemas.common import ok

router = APIRouter(prefix="/college", tags=["college"])
require_college = require_roles(UserRole.COLLEGE)


@router.post("/theses")
def create_thesis(
    payload: ThesisCreateRequest,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.create_thesis(db, current_user, payload))


@router.put("/theses/{thesis_id}")
def update_thesis(
    thesis_id: int,
    payload: ThesisUpdateRequest,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.update_thesis(db, current_user, thesis_id, payload))


@router.delete("/theses/{thesis_id}")
def delete_thesis(
    thesis_id: int,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.soft_delete_thesis(db, current_user, thesis_id))


@router.post("/theses/{thesis_id}/files")
async def upload_thesis_file(
    thesis_id: int,
    file: UploadFile = File(...),
    file_role: str = Form(...),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    return ok(
        service.upload_thesis_file(
            db,
            current_user,
            thesis_id,
            file_role=file_role,
            filename=file.filename or "",
            content=content,
            content_type=file.content_type,
        )
    )


@router.delete("/theses/{thesis_id}/files/{file_id}")
def delete_thesis_file(
    thesis_id: int,
    file_id: int,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.delete_thesis_file(db, current_user, thesis_id, file_id))


@router.post("/theses/{thesis_id}/submit")
def submit_thesis(
    thesis_id: int,
    request: Request,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.submit_thesis_for_school(
            db,
            current_user,
            thesis_id,
            request=request,
        )
    )


@router.post("/theses/import-csv")
async def import_theses_csv(
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    return ok(
        service.import_theses_csv(
            db,
            current_user,
            filename=file.filename or "",
            content=content,
        )
    )


@router.get("/results/summary")
def get_result_summary(
    graduation_year: int | None = Query(default=None, ge=1900, le=2100),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.get_result_summary(
            db,
            current_user,
            graduation_year=graduation_year,
        )
    )


@router.get("/results")
def list_results(
    graduation_year: int | None = Query(default=None, ge=1900, le=2100),
    keyword: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_results(
            db,
            current_user,
            graduation_year=graduation_year,
            keyword=keyword,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/results/{thesis_id}")
def get_result_detail(
    thesis_id: int,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(service.get_result_detail(db, current_user, thesis_id))


@router.get("/results/{thesis_id}/export-pdf")
def export_result_pdf(
    thesis_id: int,
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> Response:
    pdf_bytes, thesis_code = service.export_result_pdf(db, current_user, thesis_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{thesis_code}_report.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/rectifications")
def list_rectifications(
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    return ok(
        service.list_rectifications(
            db,
            current_user,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.post("/rectifications/{rectification_id}/respond")
async def respond_rectification(
    rectification_id: int,
    request: Request,
    response_note: str = Form(...),
    rectification_thesis: UploadFile = File(...),
    rectification_attachments: list[UploadFile] | None = File(default=None),
    current_user: CurrentUser = Depends(require_college),
    db: Session = Depends(get_db),
) -> dict:
    primary = service.IncomingFile(
        filename=rectification_thesis.filename or "",
        content=await rectification_thesis.read(),
        content_type=rectification_thesis.content_type,
    )
    attachments: list[service.IncomingFile] = []
    for upload in rectification_attachments or []:
        attachments.append(
            service.IncomingFile(
                filename=upload.filename or "",
                content=await upload.read(),
                content_type=upload.content_type,
            )
        )
    return ok(
        service.respond_rectification(
            db,
            current_user,
            rectification_id,
            response_note=response_note,
            rectification_thesis=primary,
            rectification_attachments=attachments,
            request=request,
        )
    )
