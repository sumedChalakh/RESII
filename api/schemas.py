from pydantic import BaseModel, EmailStr
from typing import Optional, List, Dict, Any

class UserSession(BaseModel):
    id: str
    email: str
    name: Optional[str] = None
    role: str = "user"
    avatar_url: Optional[str] = None
    created_at: str
    entitlements: List[str] = ["free", "ats_check", "resume_edit", "job_search"]
    email_verified_at: Optional[str] = None
    ai_consent_at: Optional[str] = None
    ai_consent_version: Optional[str] = None

class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    provider: Optional[str] = "email"

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None

class AuthResponse(BaseModel):
    status: str
    user: UserSession
    message: Optional[str] = None

class EnabledProvidersResponse(BaseModel):
    providers: List[str] = ["email", "google", "demo"]
    registration_open: bool = True
