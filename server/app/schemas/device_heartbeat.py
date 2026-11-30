"""Request and response schemas for the device heartbeat endpoint (spec Section 12)."""

from pydantic import BaseModel, ConfigDict, Field


class DeviceHeartbeatRequest(BaseModel):
    """Periodic status reported by a Cashier or Vending unit.

    Unknown fields are ignored so older and newer firmware can share one endpoint.
    """

    model_config = ConfigDict(extra="ignore")

    fw_version: str = Field(min_length=1, max_length=32)
    hw_mac: str | None = Field(default=None, pattern=r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
    mode: str | None = Field(default=None, pattern=r"^(manual|scanner|vending)$")
    uptime: int = Field(ge=0)
    rssi: int | None = Field(default=None, ge=-127, le=0)
    free_heap: int = Field(ge=0)
    queue_len: int = Field(default=0, ge=0)
    reconnect_count: int = Field(default=0, ge=0)
    catalog_version: int | None = Field(default=None, ge=0)
    images_ok: int | None = Field(default=None, ge=0)
    images_total: int | None = Field(default=None, ge=0)
    image_error: str | None = Field(default=None, max_length=200)
    fs_free_kb: int | None = Field(default=None, ge=0)


class DeviceHeartbeatResponse(BaseModel):
    """Acknowledgement plus the server's catalog version so Vending knows when to sync."""

    ok: bool = True
    server_time_utc: str
    catalog_version: int | None = None
    sync_required: bool = False
