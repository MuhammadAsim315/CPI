"""Single source of truth for *document-level* access decisions.

The same rule is expressed three ways so it can never drift:

* ``can_access_document``  - Python check for a loaded Document (detail endpoints)
* ``sql_permission_clause`` - SQLAlchemy WHERE clause (policy-library listing, UC-04)
* ``qdrant_permission_filter`` - Qdrant filter applied INSIDE the vector query
  (Module iii, FR-14 / SR-01: restricted chunks are never retrieved)

Rule (fail-closed): a user may access a document iff
    same company  AND  document active and indexed
    AND  user.clearance >= document.classification
    AND  user.role_id IN document.allowed_roles
    AND  (document is company-wide OR document.department_id == user.department_id)
HR/Admin users may access every document of their own company.

Module (i) may later refine this with per-company AccessRule rows
(role/department/min_clearance); it should do so by extending these functions.
"""

from __future__ import annotations

from qdrant_client import models
from sqlalchemy import ColumnElement, and_, exists, false, or_, select

from app.core.security import Principal
from app.models.document import Document, DocumentRole, DocumentStatus


def can_access_document(principal: Principal, document: Document) -> bool:
    if document.company_id != principal.company_id:
        return False
    if principal.is_admin:
        return True
    if document.status != DocumentStatus.ACTIVE.value or document.current_version is None:
        return False
    if principal.role_id is None or principal.role_id not in document.allowed_role_ids:
        return False
    if document.classification > principal.clearance:
        return False
    return document.department_id is None or document.department_id == principal.department_id


def sql_permission_clause(principal: Principal) -> ColumnElement[bool]:
    tenant = Document.company_id == principal.company_id
    if principal.is_admin:
        return tenant
    if principal.role_id is None:
        return false()
    role_ok = exists(
        select(DocumentRole.document_id).where(
            DocumentRole.document_id == Document.document_id, DocumentRole.role_id == principal.role_id
        )
    )
    dept_ok = (
        or_(Document.department_id.is_(None), Document.department_id == principal.department_id)
        if principal.department_id is not None
        else Document.department_id.is_(None)
    )
    return and_(
        tenant,
        Document.status == DocumentStatus.ACTIVE.value,
        Document.current_version.is_not(None),
        Document.classification <= principal.clearance,
        role_ok,
        dept_ok,
    )


def qdrant_permission_filter(principal: Principal) -> models.Filter:
    must: list[models.Condition] = [
        models.FieldCondition(key="company_id", match=models.MatchValue(value=str(principal.company_id))),
        models.FieldCondition(key="is_active", match=models.MatchValue(value=True)),
    ]
    if principal.is_admin:
        return models.Filter(must=must)
    if principal.role_id is None:
        # Fail closed: a user without a role matches nothing.
        must.append(models.FieldCondition(key="allowed_roles", match=models.MatchAny(any=[-1])))
        return models.Filter(must=must)
    dept_conditions: list[models.Condition] = [
        models.FieldCondition(key="company_wide", match=models.MatchValue(value=True))
    ]
    if principal.department_id is not None:
        dept_conditions.append(
            models.FieldCondition(key="department_id", match=models.MatchValue(value=principal.department_id))
        )
    must += [
        models.FieldCondition(key="classification", range=models.Range(lte=principal.clearance)),
        models.FieldCondition(key="allowed_roles", match=models.MatchAny(any=[principal.role_id])),
        models.Filter(should=dept_conditions),
    ]
    return models.Filter(must=must)
