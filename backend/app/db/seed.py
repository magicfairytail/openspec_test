"""开发/联调用五角色与三级组织、默认评审模板幂等种子数据初始化脚本。

用法:
    cd backend
    python -m app.db.seed
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import UserRole
from app.core.security import encrypt_email, encrypt_sensitive, hash_password, hmac_index
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.org_user import College, ExpertProfile, School, SysUser
from app.models.review import ReviewRubric

DEFAULT_DEV_PASSWORD = "ScThesis@2026"
TEMP_PASSWORD_TTL_HOURS = 72


def seed_database(db: Session) -> dict[str, int]:
    """幂等写入示例高校、二级学院、5 类角色账号与默认评审模板。"""
    created = {"schools": 0, "colleges": 0, "users": 0}

    def _get_or_create_school(
        code: str,
        name: str,
        city: str,
        city_code: str,
        count: int,
        completed: bool,
    ) -> School:
        obj = db.scalar(select(School).where(School.school_code == code))
        if obj is None:
            obj = School(
                school_code=code,
                school_name=name,
                province="四川省",
                city_address=city,
                city_code=city_code,
                student_count=count,
                profile_completed=completed,
            )
            db.add(obj)
            db.flush()
            created["schools"] += 1
        return obj

    scu = _get_or_create_school("SC10610", "四川示例大学", "成都市武侯区", "510100", 38000, True)
    cdut = _get_or_create_school("SC10616", "成都理工示例大学", "成都市成华区", "510100", 26000, False)

    def _get_or_create_college(school: School, code: str, name: str) -> College:
        obj = db.scalar(
            select(College).where(College.school_id == school.id, College.college_code == code)
        )
        if obj is None:
            obj = College(school_id=school.id, college_code=code, college_name=name)
            db.add(obj)
            db.flush()
            created["colleges"] += 1
        return obj

    cs_college = _get_or_create_college(scu, "CS01", "计算机学院")
    ee_college = _get_or_create_college(scu, "EE01", "电子信息学院")

    accounts = [
        ("admin", "13800000001", "admin@sceea.demo.cn", UserRole.INSTITUTE_ADMIN, None, None, "省评估院管理员", False),
        ("jwc_scu", "13800000002", "jwc@scu.demo.cn", UserRole.ACADEMIC_AFFAIRS, scu.id, None, "四川示例大学教务处", False),
        ("jwc_new", "13800000006", "jwc_new@cdut.demo.cn", UserRole.ACADEMIC_AFFAIRS, cdut.id, None, "新入驻高校教务处", True),
        ("cs_scu", "13800000003", "cs@scu.demo.cn", UserRole.COLLEGE, scu.id, cs_college.id, "计算机学院教学秘书", False),
        ("ee_scu", "13800000008", "ee@scu.demo.cn", UserRole.COLLEGE, scu.id, ee_college.id, "电子信息学院教学秘书", False),
        ("leader_01", "13800000004", "leader01@expert.demo.cn", UserRole.EXPERT_LEADER, None, None, "王教授（组长）", False),
        ("expert_01", "13800000005", "expert01@expert.demo.cn", UserRole.EXPERT, None, None, "张教授（评审专家）", False),
        ("expert_new", "13800000007", "expert_new@expert.demo.cn", UserRole.EXPERT, None, None, "李教授（首次登录）", True),
    ]

    for username, phone, email, role, school_id, college_id, real_name, is_first_login in accounts:
        user = db.scalar(select(SysUser).where(SysUser.username == username))
        if user is None:
            email_enc, email_hash = encrypt_email(email)
            user = SysUser(
                username=username,
                phone_enc=encrypt_sensitive(phone),
                phone_hash=hmac_index(phone),
                email_enc=email_enc,
                email_hash=email_hash,
                password_hash=hash_password(DEFAULT_DEV_PASSWORD),
                role=role.value,
                school_id=school_id,
                college_id=college_id,
                real_name=real_name,
                is_first_login=is_first_login,
                must_change_password=is_first_login,
                initial_password_expires_at=(
                    utcnow() + timedelta(hours=TEMP_PASSWORD_TTL_HOURS) if is_first_login else None
                ),
                token_version=0,
                status=1,
            )
            db.add(user)
            db.flush()
            created["users"] += 1

            if role in (UserRole.EXPERT, UserRole.EXPERT_LEADER):
                profile = ExpertProfile(
                    user_id=user.id,
                    real_name=real_name,
                    organization="成都理工示例大学" if not is_first_login else "",
                    school_id=cdut.id,
                    title="教授" if not is_first_login else "",
                    major_field="计算机科学与技术",
                    profile_completed=not is_first_login,
                )
                db.add(profile)

    # 默认评审模板：通用百分制（100 分，及格 60）与临床医学/护理学（9/8/7/5 特殊分制，及格 7）
    default_rubrics = [
        {
            "rubric_name": "通用本科类评审指标模板（百分制）",
            "discipline_category": "通用本科类",
            "max_score": Decimal("100.00"),
            "pass_score": Decimal("60.00"),
            "grade_thresholds_json": '{"A": 90, "B": 75, "C": 60, "D": 0}',
            "is_default": True,
        },
        {
            "rubric_name": "临床医学与护理学评审指标模板（9/8/7/5 分制）",
            "discipline_category": "医学",
            "max_score": Decimal("10.00"),
            "pass_score": Decimal("7.00"),
            "grade_thresholds_json": '{"A": 9, "B": 8, "C": 7, "D": 0}',
            "is_default": False,
        },
    ]
    for rubric_spec in default_rubrics:
        existing_rubric = db.scalar(
            select(ReviewRubric).where(ReviewRubric.rubric_name == rubric_spec["rubric_name"])
        )
        if existing_rubric is None:
            db.add(
                ReviewRubric(
                    rubric_name=rubric_spec["rubric_name"],
                    discipline_category=rubric_spec["discipline_category"],
                    max_score=rubric_spec["max_score"],
                    special_grade_rule_json="{}",
                    pass_score=rubric_spec["pass_score"],
                    grade_thresholds_json=rubric_spec["grade_thresholds_json"],
                    version=1,
                    is_default=rubric_spec["is_default"],
                    status=1,
                )
            )

    db.commit()
    return created


if __name__ == "__main__":
    with SessionLocal() as session:
        summary = seed_database(session)
        print(f"Seed complete: {summary} (default dev password: {DEFAULT_DEV_PASSWORD})")
