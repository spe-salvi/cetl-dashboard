"""
Demo-mode info for the frontend.

- ``GET /api/demo`` — whether demo mode is on, which tools can't run in it
  (and why), and the sample files a visitor can upload.
- ``GET /api/demo/samples/{name}`` — download one sample file, generated
  from the demo's fake university (404 outside demo mode).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from elearning_shared import demo

router = APIRouter(prefix="/api/demo", tags=["demo"])


@router.get("")
async def demo_info() -> dict:
    """Demo status for the banner and the tool pages."""
    if not demo.is_demo():
        return {"demo": False, "unavailable": {}, "samples": []}
    from elearning_shared.demo.samples import SAMPLES
    return {
        "demo": True,
        "unavailable": demo.UNAVAILABLE,
        "samples": [{"name": name, "description": desc, "url": f"/api/demo/samples/{name}"}
                    for name, (desc, _, _) in SAMPLES.items()],
    }


@router.get("/samples/{name}")
async def sample_file(name: str) -> Response:
    """One generated sample upload file."""
    if not demo.is_demo():
        raise HTTPException(status_code=404, detail="Not in demo mode.")
    from elearning_shared.demo.samples import SAMPLES
    if name not in SAMPLES:
        raise HTTPException(status_code=404, detail=f"No sample file named {name!r}.")
    _, media_type, build = SAMPLES[name]
    return Response(build(demo.get_fake_canvas().world), media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
