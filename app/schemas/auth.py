from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field

from app.schemas.preference import PreferenceOut, ShortText

Email = Annotated[EmailStr, AfterValidator(str.lower)]
Otp = Annotated[str, Field(pattern=r"^\d{6}$")]
Password = Annotated[str, Field(min_length=10, max_length=128)]


class RegisterRequest(BaseModel):
    name: ShortText
    email: Email
    password: Password
    consent: Literal[True] = Field(description="Consent to store profile data")


class EmailRequest(BaseModel):
    email: Email


class LoginRequest(BaseModel):
    email: Email
    password: str = Field(max_length=128)
    otp: Otp | None = None


class PasswordResetRequest(BaseModel):
    email: Email
    otp: Otp
    new_password: Password


class PhoneRequest(BaseModel):
    phone: str = Field(max_length=25, description="With country code, e.g. +919876543210")


class PhoneVerifyRequest(PhoneRequest):
    otp: Otp


class DeleteAccountRequest(BaseModel):
    password: str = Field(max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


class OtpRequiredResponse(BaseModel):
    otp_required: Literal[True] = True


class MessageResponse(BaseModel):
    message: str


class UserOut(BaseModel):
    name: str
    email: str
    phone: str | None
    preferences: PreferenceOut
