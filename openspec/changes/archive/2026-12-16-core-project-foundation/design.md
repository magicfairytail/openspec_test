# Design

## Context

See `proposal.md` - Why. 本系统采用 Vue 3 + FastAPI + MySQL 8.0，需支持 **评估院 / 学校教务处 / 学校二级学院 / 专家评审** 四条全栈业务线严格按 OpenSpec SDD 流程并行开发。当前仓库为纯绿地项目（仅含原始需求文档与 `openspec/config.yaml`），尚无任何业务代码与数据库表结构。

## Goals / Non-Goals

**Goals:**
- 建立前后端可一键启动、可独立运行单测与类型检查的工程骨架（`backend/`、`frontend/`、`deploy/`）
- 冻结全项目共享的 REST API 响应信封、分页契约、错误码体系与全局领域状态机枚举
- 通过单次初始 Alembic 迁移脚本冻结 MySQL 8.0 全量 16 张核心业务表基线，让 Wave 1 四条并行轨道默认零 DDL 冲突
- 建立后端模块隔离目录（`app/modules/{auth,institute,academic_affairs,college,expert}`）与前端模块隔离目录（`src/router/modules/*`、`src/views/*`、`src/api/*`）
- 提供本地文件系统存储实现及 `StorageBackend` 抽象接口（含扩展名白名单、体积上限、路径穿越防护与 ZIP 打包流式下载）

**Non-Goals:**
- 不在本次变更中实现登录/登出/JWT 校验/RBAC 拦截逻辑（交由 Wave 0-2 `auth-rbac-and-account-center` 实现）
- 不实现任何具体业务 CRUD 或页面业务逻辑（交由 Wave 1 四条并行轨道实现）
- 不接入真实外部对象存储（MinIO/OSS）或短信网关（仅预留抽象接口与 `.env.example` 配置位）

## Decisions

### 1. 后端框架与目录隔离策略
- **决策**：采用 **FastAPI + SQLAlchemy 2.0 (ORM + DeclarativeBase) + Alembic + Pydantic v2 + PyMySQL**，并在 `backend/app/modules/` 下按 5 个子域拆分目录（`auth`、`institute`、`academic_affairs`、`college`、`expert`）。
- **理由**：FastAPI 原生结合 Pydantic v2 与 OpenAPI Schema，极其契合 OpenSpec 契约驱动开发；按垂直业务域分目录使 4 条全栈线只需编辑各自 `modules/<domain>/`，`app/main.py` 在 Wave 0 一次性挂载 5 个模块路由入口后基本只读。
- **替代方案**：按水平层分大目录（`api/`、`services/` 混放所有业务）——多人并行提交时频繁冲突且边界不清，已否决。

### 2. 统一 REST API 契约与错误码规范

#### 基础接口契约（Wave 0-1 落地）

| Method | Path | 权限标注 | Request | Response (`data`) | 错误码 |
|---|---|---|---|---|---|
| `GET` | `/api/v1/health` | 公开（无鉴权） | 无 | `{ "status": "healthy", "database": "up", "version": "0.1.0" }` | `50300`（数据库不可达） |
| `GET` | `/api/v1/meta/enums` | 公开或登录只读 | 无 | 返回冻结的角色、论文状态、评审类型、分配方式、等级等标准枚举映射 | 无 |

#### 统一响应与分页 Schema

```json
// 成功响应信封
{
  "code": 0,
  "message": "ok",
  "data": {}
}

// 统一分页 data 结构（Query 参数: page >= 1 默认 1, page_size 1..100 默认 20）
{
  "items": [],
  "total": 0,
  "page": 1,
  "page_size": 20
}
```

#### 全局业务错误码表（跨轨道冻结）

| HTTP 状态码 | 业务 `code` | 含义与触发场景 |
|---|---|---|
| `200` | `0` | 成功 |
| `400` | `40000` | 通用业务请求错误 |
| `400` | `40002` | 文件上传类型非法、文件名不安全或体积超限 |
| `401` | `40100` | 未认证或 JWT Token 过期/无效 |
| `403` | `40300` | 角色权限不足或跨组织（跨校/跨学院/未分配专家）越权拒绝 |
| `403` | `40301` | 首次登录未完成强制初始化（学校信息未填或专家档案/密码未更新） |
| `404` | `40400` | 资源不存在（或因组织隔离不可见） |
| `409` | `40900` | 唯一约束冲突（重复账号、重复论文编号等） |
| `409` | `40901` | 状态机非法流转或幂等操作冲突（如重复反馈高校） |
| `422` | `42200` | 请求参数/Schema 校验失败（`data` 返回字段明细数组） |
| `500` | `50000` | 服务器内部未知错误（屏蔽堆栈，记录 trace_id） |
| `503` | `50300` | 依赖服务不可用（如数据库连接失败） |

### 3. 全局领域枚举与论文生命周期 ASCII 状态机

冻结于 `backend/app/core/enums.py` 与 `frontend/src/types/enums.ts`：

- `UserRole`: `institute_admin`（评估院管理员）、`academic_affairs`（学校教务处）、`college`（学校二级学院）、`expert_leader`（专家组组长）、`expert`（普通评审专家）
- `ReviewType`: `initial`（初审）、`recheck`（复审）
- `DispatchMode`: `auto`（自动推送）、`manual`（手动推送）
- `ThesisStatus`: `DRAFT`, `PENDING_SCHOOL`, `RETURNED`, `SUBMITTED`, `SAMPLED`, `REVIEWING`, `REVIEWED_PENDING`, `PASSED`, `FAILED`, `RECHECK_APPLIED`, `RECTIFYING`, `RECTIFIED`
- `ReviewGrade`: `A`（优秀）、`B`（良好）、`C`（一般/合格）、`D`（不合格/存在问题）

```text
+-------+  [学院提交]   +----------------+  [教务处通过上报]  +-----------+
| DRAFT | ------------> | PENDING_SCHOOL | -----------------> | SUBMITTED |
+-------+               +--------+-------+                    +-----+-----+
    ^                            |                                  |
    | [学院修改]                 | [教务处退回]                     | [评估院抽检]
    |                            v                                  v
    |                       +----------+                      +-----------+
    +-----------------------| RETURNED |                      |  SAMPLED  |
                            +----------+                      +-----+-----+
                                                                    | [组长推送]
                                                                    v
                                                              +-----------+
                                                              | REVIEWING |<------+
                                                              +-----+-----+       |
                                                                    | [全员提交]  |
                                                                    v             |
                                                            +------------------+  |
                                                            | REVIEWED_PENDING |  |
                                                            +--------+---------+  |
                                                                     | [组长反馈] |
                                              +----------------------+------------+
                                              v                                   v
                                         +--------+                          +--------+
                                         | PASSED |                          | FAILED |
                                         +--------+                          +---+----+
                                                                                 |
                                                       +-------------------------+-----------------+
                                                       | [教务处发起复审]                          | [教务处下发整改]
                                                       v                                           v
                                              +-----------------+                           +------------+
                                              | RECHECK_APPLIED |                           | RECTIFYING |
                                              +--------+--------+                           +------+-----+
                                                       | [评估院批准复审: review_type=recheck]     | [学院提交整改]
                                                       +-----> 回到 SAMPLED (重推专家)             v
                                                                                            +-----------+
                                                                                            | RECTIFIED |
                                                                                            +-----------+
```

- **状态流转守卫**：在 `backend/app/core/state_machine.py` 提供纯函数 `assert_thesis_transition(current_status, target_status, actor_role)`，非法流转统一抛出 `ConflictError(code=40901)`。

### 4. MySQL 8.0 基线表结构与 Alembic 迁移策略

- **迁移策略**：本 Change 新增 **1 份初始基线迁移脚本** `backend/alembic/versions/0001_initial_schema.py`（`revision = "0001_initial_schema"`, `down_revision = None`）。Wave 1 期间四条并行线共享该冻结基线；若确需追加表字段，必须走跨轨道 Proposal 评审并串行排队生成迁移。
- **公共约定**：所有表均使用 `ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci`；主键统一 `BIGINT UNSIGNED AUTO_INCREMENT`；均含 `created_at` / `updated_at`（`DATETIME(6)`）。

#### 16 张核心表结构与索引清单

| 表名 | 核心字段摘要 | 唯一约束 / 关键索引 / 外键 |
|---|---|---|
| `schools` | `id`, `school_code`, `school_name`, `province`, `city_address`, `student_count`, `profile_completed`, `status` | `UK(school_code)`, `IDX(province, city_address)` |
| `colleges` | `id`, `school_id`, `college_code`, `college_name`, `contact_name`, `contact_phone`, `status` | `FK(school_id -> schools.id)`, `UK(school_id, college_code)` |
| `sys_users` | `id`, `username`, `phone_enc`, `phone_hash`, `email`, `password_hash`, `role`, `school_id`, `college_id`, `real_name`, `is_first_login`, `status`, `failed_login_count`, `locked_until`, `last_login_at` | `UK(username)`, `UK(phone_hash)`, `UK(email)`, `IDX(role, school_id, college_id)`, `FK(school_id)`, `FK(college_id)` |
| `expert_profiles` | `id`, `user_id`, `real_name`, `organization`, `school_id`, `title`, `major_field`, `bank_card_enc`, `bank_name`, `id_card_enc`, `id_card_hash`, `profile_completed` | `UK(user_id -> sys_users.id)`, `IDX(major_field)`, `IDX(school_id)` |
| `verification_codes` | `id`, `user_id`, `channel` (`sms`/`email`), `target`, `purpose` (`bind_phone`/`bind_email`/`reset_pwd`), `code_hash`, `expires_at`, `used_at` | `IDX(target, purpose, expires_at)` |
| `theses` | `id`, `thesis_code`, `school_id`, `college_id`, `uploader_user_id`, `title`, `department`, `major`, `class_name`, `student_name`, `student_no`, `abstract`, `plagiarism_rate`, `status`, `review_type`, `sampling_batch_id`, `avg_score`, `final_grade`, `school_review_comment`, `feedback_pushed`, `feedback_version`, `submitted_at` | `UK(thesis_code)`, `IDX(school_id, college_id, status)`, `IDX(major, status)`, `IDX(sampling_batch_id)`, `FK(school_id)`, `FK(college_id)` |
| `thesis_files` | `id`, `thesis_id`, `file_role` (`main_thesis`/`attachment`/`rectification`), `original_name`, `object_key`, `mime_type`, `file_size`, `sha256`, `uploaded_by` | `UK(object_key)`, `IDX(thesis_id, file_role)`, `FK(thesis_id -> theses.id)` |
| `sampling_rules` | `id`, `rule_name`, `sample_ratio`, `region_filter`, `school_filter`, `major_filter`, `is_active`, `updated_by` | `IDX(is_active)` |
| `sampling_batches` | `id`, `batch_code`, `rule_id`, `sample_ratio`, `filter_snapshot_json`, `total_candidates`, `sampled_count`, `created_by` | `UK(batch_code)`, `FK(rule_id -> sampling_rules.id)` |
| `review_rubrics` | `id`, `rubric_name`, `discipline_category`, `max_score`, `special_grade_rule_json`, `is_default`, `status`, `created_by` | `IDX(discipline_category, status)` |
| `review_rubric_items` | `id`, `rubric_id`, `level1_name`, `level1_weight`, `level2_name`, `level2_description`, `max_score`, `sort_order` | `FK(rubric_id -> review_rubrics.id)`, `IDX(rubric_id, sort_order)` |
| `review_assignments` | `id`, `thesis_id`, `expert_user_id`, `assigned_by`, `dispatch_mode`, `review_type`, `round_no`, `status` (`pending`/`draft`/`submitted`), `assigned_at` | `UK(thesis_id, expert_user_id, round_no)`, `IDX(expert_user_id, status)`, `FK(thesis_id)`, `FK(expert_user_id)` |
| `review_records` | `id`, `assignment_id`, `rubric_id`, `veto_political`, `veto_academic`, `veto_reason`, `total_score`, `grade`, `comment`, `is_draft`, `submitted_at` | `UK(assignment_id -> review_assignments.id)`, `FK(rubric_id)` |
| `review_item_scores` | `id`, `record_id`, `rubric_item_id`, `score`, `remark` | `UK(record_id, rubric_item_id)`, `FK(record_id)`, `FK(rubric_item_id)` |
| `school_feedbacks` | `id`, `thesis_id`, `leader_user_id`, `round_no`, `summary_comment`, `avg_score_snapshot`, `grade_snapshot`, `status_snapshot`, `pushed_at` | `IDX(thesis_id, round_no)`, `FK(thesis_id)`, `FK(leader_user_id)` |
| `recheck_requests` | `id`, `thesis_id`, `school_id`, `applicant_user_id`, `reason`, `status` (`pending`/`approved`/`rejected`), `reviewer_user_id`, `decision_comment`, `decided_at` | `IDX(thesis_id, status)`, `IDX(school_id, status)`, `FK(thesis_id)` |
| `rectification_records` | `id`, `thesis_id`, `school_id`, `college_id`, `issued_by`, `issue_note`, `status` (`pending`/`submitted`/`closed`), `response_note`, `submitted_by`, `submitted_at` | `IDX(college_id, status)`, `FK(thesis_id)` |
| `audit_logs` | `id`, `actor_user_id`, `actor_role`, `action`, `resource_type`, `resource_id`, `ip_address`, `request_path`, `detail_json` | `IDX(actor_user_id, created_at)`, `IDX(resource_type, resource_id)` |

> 说明：共 18 张表（在原 16 张核心表基础上独立拆分 `thesis_files` 支持主文档+多附件+整改材料打包下载，并独立拆分 `verification_codes` 支持手机短信/邮箱绑定与找回密码验证码审计）。

### 5. 文件存储抽象与安全防护
- **决策**：定义 `StorageBackend` 协议（`save`, `open_stream`, `delete`, `build_zip_stream`），Wave 0 提供 `LocalFileStorage` 实现，存储路径为 `<STORAGE_ROOT>/<YYYY>/<MM>/<uuid4>.<ext>`。
- **安全约束**：严格校验扩展名白名单（`.pdf`, `.doc`, `.docx`, `.zip`）、MIME 类型、单文件 `<= 50MB`（可配置），绝不信任客户端 `filename` 拼路径；ZIP 打包在内存中/流式临时文件完成后自动清理。

### 6. 前端架构与模块化路由外壳
- **决策**：Vue 3 (`<script setup lang="ts">`) + Vite + Pinia + Vue Router 4 + Element Plus + ECharts 5。
- **模块化路由**：`frontend/src/router/index.ts` 仅聚合 `modules/{institute,academicAffairs,college,expert}.ts`；`LayoutShell.vue` 读取当前角色与路由 `meta` 自动渲染左侧固定菜单，样式基准对齐原型图蓝白清爽政务风格（顶部深蓝系统栏 + 左侧固定蓝底菜单 + 中间卡片主体）。

## Risks / Trade-offs

- **[Risk] Wave 0 一次性冻结 18 张表，Wave 1 某条业务线可能发现漏字段** → **Mitigation**：Wave 0 必须经过四条轨道联合 Spec/Design Review；表内为扩展性预留必要字段（如 `filter_snapshot_json`、`special_grade_rule_json`、`detail_json`）；如确需加列，走独立小型变更并由架构师串行合并 Alembic migration。
- **[Risk] 本地磁盘存储不适合多实例水平扩展** → **Mitigation**：所有业务代码严禁直接 `open()` 磁盘路径，必须经由 `StorageBackend` 接口访问，Wave 2 可平滑切换至 MinIO/OSS 实现而不改动业务代码。
- **[Risk] Windows / Linux 开发环境路径分隔符与编码差异** → **Mitigation**：统一使用 `pathlib.Path`、`utf-8` 编码与 Docker Compose 托管标准 MySQL 8.0 容器，统一开发环境一致性。

## Migration Plan

1. 通过 `deploy/docker-compose.yml` 启动本地 MySQL 8.0（默认创建 `thesis_spotcheck` 库，`utf8mb4_unicode_ci`）。
2. 在 `backend/` 执行 `alembic upgrade head` 应用 `0001_initial_schema`，验证 18 张表创建完整；执行 `alembic downgrade base && alembic upgrade head` 验证可逆性。
3. 回滚策略：Wave 0 属于空库初始化阶段，可直接执行 `alembic downgrade base` 清空基线表重建。
