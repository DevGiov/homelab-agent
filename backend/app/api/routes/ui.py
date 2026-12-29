"""I limiti degli schermi su cui si disegnano i blocchi di `show_ui`: il client li legge, non li copia."""
from fastapi import APIRouter, Depends

from app.api.deps import verify_api_key
from app.ui import surfaces

router = APIRouter(tags=["ui"])


@router.get("/v1/ui/surfaces", dependencies=[Depends(verify_api_key)])
def surfaces_endpoint():
    return surfaces.describe()
