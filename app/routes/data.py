"""Datensicherung: herunterladen, prüfen, wiederherstellen (Einstellungen → Daten)."""
import json
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import backup

router = APIRouter(prefix="/api")


@router.get("/backup")
def download_backup():
    """Alle Daten als JSON-Datei (ohne Zugangsdaten)."""
    body = json.dumps(backup.export(), ensure_ascii=False, separators=(",", ":"))
    name = f"trainingsapp-sicherung-{date.today().isoformat()}.json"
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/backup/info")
def backup_info():
    return backup.info()


async def _parse(request: Request) -> dict:
    try:
        return backup.parse(await request.body())
    except backup.BackupError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/backup/check")
async def check_backup(request: Request):
    """Datei prüfen, ohne etwas zu ändern → Inhalt der Sicherung und der aktuellen Daten für die Rückfrage."""
    data = await _parse(request)
    return {"backup": backup.summary(data), "current": backup.current_summary()}


@router.post("/backup/restore")
async def restore_backup(request: Request):
    """Sicherung einspielen: ersetzt die Daten dieses Computers (vorher wird eine Kopie angelegt)."""
    data = await _parse(request)
    try:
        return backup.restore(data)
    except backup.BackupError as e:
        raise HTTPException(400, str(e)) from None
