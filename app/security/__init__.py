"""Security utilities — watermarking, provenance, and kill switch."""

from app.security.watermark import embed_watermark, verify_watermark, WatermarkError
from app.security.kill_switch import check_kill_switch, KillSwitchActive

__all__ = [
    "embed_watermark", "verify_watermark", "WatermarkError",
    "check_kill_switch", "KillSwitchActive",
]
