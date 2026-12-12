"""/api/passkeys: list, register and delete admin WebAuthn passkeys."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from wt.api.deps import Ctx, LabelStr, ResourceId, require_recent_auth
from wt.auth.admin import load_admin
from wt.auth.passkeys import (
    PasskeyError,
    PasskeyExistsError,
    PasskeyLimitError,
    begin_registration,
    delete_passkey,
    finish_registration,
    list_passkeys,
    rp_id_from_host,
    webauthn_origin,
)

router = APIRouter(prefix="/passkeys", tags=["passkeys"])

TransportName = Annotated[str, StringConstraints(min_length=1, max_length=32)]
RequirementLevel = Literal["discouraged", "preferred", "required"]


class PasskeyDescriptorOut(BaseModel):
    id: str
    type: Literal["public-key"]
    transports: list[str] = Field(default_factory=list)


class PasskeyRpOut(BaseModel):
    id: str
    name: str


class PasskeyUserOut(BaseModel):
    id: str
    name: str
    displayName: str


class PasskeyPubKeyParamOut(BaseModel):
    type: Literal["public-key"]
    alg: int


class PasskeyAuthenticatorSelectionOut(BaseModel):
    residentKey: RequirementLevel
    requireResidentKey: bool
    userVerification: RequirementLevel


class PasskeyRegisterOptionsOut(BaseModel):
    rp: PasskeyRpOut
    user: PasskeyUserOut
    challenge: str
    pubKeyCredParams: list[PasskeyPubKeyParamOut]
    timeout: int
    excludeCredentials: list[PasskeyDescriptorOut]
    authenticatorSelection: PasskeyAuthenticatorSelectionOut
    attestation: str


class PasskeyLoginOptionsOut(BaseModel):
    challenge: str
    timeout: int
    rpId: str
    allowCredentials: list[PasskeyDescriptorOut]
    userVerification: RequirementLevel


class _CredentialIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=1024)
    rawId: str = Field(min_length=1, max_length=1024)
    type: Literal["public-key"]
    authenticatorAttachment: str | None = Field(default=None, max_length=32)


class RegistrationResponseIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clientDataJSON: str = Field(min_length=1, max_length=8192)
    attestationObject: str = Field(min_length=1, max_length=16384)
    transports: list[TransportName] | None = Field(default=None, max_length=16)


class RegistrationCredentialIn(_CredentialIn):
    response: RegistrationResponseIn


class AuthenticationResponseIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clientDataJSON: str = Field(min_length=1, max_length=8192)
    authenticatorData: str = Field(min_length=1, max_length=4096)
    signature: str = Field(min_length=1, max_length=2048)
    userHandle: str | None = Field(default=None, max_length=256)


class AuthenticationCredentialIn(_CredentialIn):
    response: AuthenticationResponseIn


class PasskeyRegisterFinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: LabelStr
    credential: RegistrationCredentialIn


class PasskeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    credential_id: str
    label: str
    rp_id: str
    backed_up: bool
    created: datetime
    last_used: datetime | None


class PasskeyStateOut(BaseModel):
    rp_id: str | None
    user_id: str
    passkeys: list[PasskeyOut]


@router.get("")
def get_passkey_state(request: Request, ctx: Ctx) -> PasskeyStateOut:
    admin = load_admin(ctx.engine)
    if admin is None:
        raise HTTPException(409, "Set up the admin first")
    items = list_passkeys(ctx.engine)
    return PasskeyStateOut(
        rp_id=rp_id_from_host(request.headers.get("host")),
        user_id=admin.passkey_user_id,
        passkeys=[PasskeyOut.model_validate(item) for item in items],
    )


@router.post("/begin", dependencies=[Depends(require_recent_auth)])
def register_passkey_begin(request: Request, ctx: Ctx) -> PasskeyRegisterOptionsOut:
    admin = load_admin(ctx.engine)
    if admin is None:
        raise HTTPException(409, "Set up the admin first")
    try:
        rp_id, expected_origin = webauthn_origin(
            request.headers.get("origin"), request.headers.get("host")
        )
        options = begin_registration(
            ctx.engine,
            ctx.passkey_challenges,
            admin.passkey_user_id,
            rp_id,
            expected_origin,
        )
    except PasskeyLimitError as error:
        raise HTTPException(409, str(error)) from None
    except PasskeyError as error:
        raise HTTPException(400, str(error)) from None
    return PasskeyRegisterOptionsOut.model_validate(options)


@router.post("/finish", status_code=201, dependencies=[Depends(require_recent_auth)])
def register_passkey_finish(body: PasskeyRegisterFinishIn, ctx: Ctx) -> PasskeyOut:
    try:
        item = finish_registration(
            ctx.engine,
            ctx.passkey_challenges,
            body.credential.model_dump(exclude_none=True),
            body.label,
        )
    except (PasskeyLimitError, PasskeyExistsError) as error:
        raise HTTPException(409, str(error)) from None
    except PasskeyError as error:
        raise HTTPException(400, str(error)) from None
    return PasskeyOut.model_validate(item)


@router.delete(
    "/{passkey_id}", status_code=204, dependencies=[Depends(require_recent_auth)]
)
def remove_passkey(passkey_id: ResourceId, ctx: Ctx) -> None:
    if not delete_passkey(ctx.engine, passkey_id):
        raise HTTPException(404, "Passkey not found")
