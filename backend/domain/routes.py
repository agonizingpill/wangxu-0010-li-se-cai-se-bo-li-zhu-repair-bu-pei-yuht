"""Mount the repair intake, stock, estimates and witnessed handoff."""
from fastapi import APIRouter

from domain import coupons, intake, matches, reservations, stock, supplements, witnesses

router = APIRouter()
for module in (intake, stock, coupons, supplements, matches, reservations, witnesses):
    router.include_router(module.router)
