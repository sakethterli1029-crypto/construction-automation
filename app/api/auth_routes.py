"""Sign-in relay to Supabase Auth, and who-am-I."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import ApiContext, get_context, office_actor
from app.api.serialize import ok
from app.integrations.gotrue import AuthRejected
from app.services.actors import Actor

router = APIRouter()


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class RefreshBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(min_length=1, max_length=4096)


@router.post("/auth/login")
def login(body: LoginBody, ctx: ApiContext = Depends(get_context)):
    try:
        return ok(ctx.auth.password_login(body.email, body.password))
    except AuthRejected:
        raise HTTPException(401, "invalid email or password")


@router.post("/auth/refresh")
def refresh(body: RefreshBody, ctx: ApiContext = Depends(get_context)):
    try:
        return ok(ctx.auth.refresh(body.refresh_token))
    except AuthRejected:
        raise HTTPException(401, "session expired")


@router.get("/api/me")
def me(actor: Actor = Depends(office_actor)):
    return ok({"user_id": actor.user_id, "full_name": actor.full_name, "role": actor.role,
               "approval_limit_inr": actor.approval_limit_inr, "project_ids": list(actor.project_ids)})
