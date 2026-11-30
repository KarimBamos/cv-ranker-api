from fastapi import Header, HTTPException, status

from app.scoring_engine import verify_admin_secret_code


async def require_admin_code(x_admin_code: str | None = Header(default=None, alias="X-Admin-Code")) -> str:
    if not x_admin_code or not verify_admin_secret_code(x_admin_code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Code secret administrateur invalide ou manquant (en-tête X-Admin-Code requis).",
        )
    return x_admin_code